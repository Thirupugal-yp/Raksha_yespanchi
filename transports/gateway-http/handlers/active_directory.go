package handlers

import (
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"sort"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/go-ldap/ldap/v3"
	"github.com/valyala/fasthttp"
)

const WorkspaceSettingActiveDirectory = "active_directory"

// Allowed values for ActiveDirectoryConfig.TeamSource.
const (
	adTeamSourceAuto       = "auto"       // department first, then the first matching group
	adTeamSourceDepartment = "department" // only the department attribute
	adTeamSourceGroup      = "group"      // only a memberOf group (optionally filtered by prefix)
)

// ADRoleMapping maps one Active Directory group (CN) to a workspace role. The first mapping in the
// list that matches a user wins. Nothing is mapped to admin unless the administrator adds it here.
type ADRoleMapping struct {
	Group string `json:"group"`
	Role  string `json:"role"`
}

// ADSyncReport lists what the last sync did, capped per list so the stored setting stays small.
type ADSyncReport struct {
	Created      []string `json:"created,omitempty"`
	Updated      []string `json:"updated,omitempty"`
	Deactivated  []string `json:"deactivated,omitempty"`
	Skipped      []string `json:"skipped,omitempty"`
	TeamsCreated []string `json:"teams_created,omitempty"`
	Errors       []string `json:"errors,omitempty"`
}

const adReportCap = 50

func (r *ADSyncReport) add(list *[]string, entry string) {
	if len(*list) < adReportCap {
		*list = append(*list, entry)
	}
}

// ActiveDirectoryConfig stores settings to connect to an on-premises Microsoft Active Directory (AD DS) server via LDAP/LDAPS.
type ActiveDirectoryConfig struct {
	Enabled         bool   `json:"enabled"`
	ServerURL       string `json:"server_url"`        // e.g. ldap://192.168.1.100:389 or ldaps://ad.company.local:636
	Domain          string `json:"domain"`            // e.g. company.local
	BaseDN          string `json:"base_dn"`           // e.g. DC=company,DC=local or OU=Employees,DC=company,DC=local
	BindDN          string `json:"bind_dn"`           // e.g. CN=Administrator,CN=Users,DC=company,DC=local or admin@company.local
	BindPassword    string `json:"bind_password"`     // Service account password
	UseTLS          bool   `json:"use_tls"`           // Upgrade plain connection to StartTLS
	InsecureSkipTLS bool   `json:"insecure_skip_tls"` // Trust self-signed certificates from internal AD
	UserFilter      string `json:"user_filter"`       // e.g. (&(objectCategory=person)(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))
	UsernameAttr    string `json:"username_attr"`     // default: sAMAccountName
	EmailAttr       string `json:"email_attr"`        // default: mail
	DisplayNameAttr string `json:"display_name_attr"` // default: displayName
	DefaultRole     string `json:"default_role"`      // default: user

	// Role mapping (AD group CN -> workspace role). Empty means everyone gets DefaultRole.
	RoleMappings []ADRoleMapping `json:"role_mappings,omitempty"`

	// Team placement. A user can belong to only one team, so exactly one source is used.
	TeamSource      string `json:"team_source,omitempty"`       // auto | department | group
	TeamGroupPrefix string `json:"team_group_prefix,omitempty"` // only groups whose name starts with this prefix become teams
	DefaultTeamID   string `json:"default_team_id,omitempty"`   // team for users without an AD team (falls back to the SCIM default team)

	// Defaults applied to teams and users that the sync creates.
	DefaultVirtualKeyID    string  `json:"default_virtual_key_id,omitempty"`
	DefaultBusinessUnitID  string  `json:"default_business_unit_id,omitempty"`
	DefaultCustomerID      string  `json:"default_customer_id,omitempty"`
	DefaultBudget          float64 `json:"default_budget,omitempty"`
	DefaultRateLimit       int     `json:"default_rate_limit,omitempty"`
	DefaultAllowedSections string  `json:"default_allowed_sections,omitempty"`

	// Lifecycle.
	DeactivateRemoved   bool `json:"deactivate_removed,omitempty"`    // disable users that left AD or were disabled in AD
	SyncIntervalMinutes int  `json:"sync_interval_minutes,omitempty"` // 0 = manual only

	// Sign-in with the domain password.
	AuthViaAD                 bool `json:"auth_via_ad,omitempty"`                   // verify AD users' password by LDAP bind
	DisableLocalPasswordForAD bool `json:"disable_local_password_for_ad,omitempty"` // when true, the emailed temporary password stops working for AD users

	LastSyncAt           string        `json:"last_sync_at,omitempty"`
	LastSyncStatus       string        `json:"last_sync_status,omitempty"`
	LastSyncMessage      string        `json:"last_sync_message,omitempty"`
	LastSyncCount        int           `json:"last_sync_count,omitempty"`
	DiscoveredUsersCount int           `json:"discovered_users_count,omitempty"`
	LastSyncTrigger      string        `json:"last_sync_trigger,omitempty"` // manual | scheduled
	LastSyncReport       *ADSyncReport `json:"last_sync_report,omitempty"`
}

const adPasswordRedacted = "********"

const adMinSyncIntervalMinutes = 5

func (cfg *ActiveDirectoryConfig) applyDefaults() {
	if cfg.ServerURL == "" {
		cfg.ServerURL = "ldap://127.0.0.1:389"
	}
	if cfg.UserFilter == "" {
		cfg.UserFilter = "(&(objectCategory=person)(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))"
	}
	if cfg.UsernameAttr == "" {
		cfg.UsernameAttr = "sAMAccountName"
	}
	if cfg.EmailAttr == "" {
		cfg.EmailAttr = "mail"
	}
	if cfg.DisplayNameAttr == "" {
		cfg.DisplayNameAttr = "displayName"
	}
	if cfg.DefaultRole == "" {
		cfg.DefaultRole = "user"
	}
	switch strings.ToLower(strings.TrimSpace(cfg.TeamSource)) {
	case adTeamSourceDepartment:
		cfg.TeamSource = adTeamSourceDepartment
	case adTeamSourceGroup:
		cfg.TeamSource = adTeamSourceGroup
	default:
		cfg.TeamSource = adTeamSourceAuto
	}
	cfg.TeamGroupPrefix = strings.TrimSpace(cfg.TeamGroupPrefix)
	cfg.DefaultTeamID = strings.TrimSpace(cfg.DefaultTeamID)
	cfg.DefaultVirtualKeyID = strings.TrimSpace(cfg.DefaultVirtualKeyID)
	cfg.DefaultBusinessUnitID = strings.TrimSpace(cfg.DefaultBusinessUnitID)
	cfg.DefaultCustomerID = strings.TrimSpace(cfg.DefaultCustomerID)
	cfg.DefaultAllowedSections = strings.TrimSpace(cfg.DefaultAllowedSections)
	if cfg.DefaultBudget < 0 {
		cfg.DefaultBudget = 0
	}
	if cfg.DefaultRateLimit < 0 {
		cfg.DefaultRateLimit = 0
	}
	if cfg.SyncIntervalMinutes < 0 {
		cfg.SyncIntervalMinutes = 0
	}
	if cfg.SyncIntervalMinutes > 0 && cfg.SyncIntervalMinutes < adMinSyncIntervalMinutes {
		cfg.SyncIntervalMinutes = adMinSyncIntervalMinutes
	}
	mappings := make([]ADRoleMapping, 0, len(cfg.RoleMappings))
	for _, m := range cfg.RoleMappings {
		group, role := strings.TrimSpace(m.Group), strings.TrimSpace(m.Role)
		if group != "" && role != "" {
			mappings = append(mappings, ADRoleMapping{Group: group, Role: role})
		}
	}
	cfg.RoleMappings = mappings
}

// adLDAPConn is the part of *ldap.Conn that the directory features use. It exists so tests can
// replace the network connection.
type adLDAPConn interface {
	Search(*ldap.SearchRequest) (*ldap.SearchResult, error)
	SearchWithPaging(*ldap.SearchRequest, uint32) (*ldap.SearchResult, error)
	Bind(username, password string) error
	Close() error
}

// adConnect opens an authenticated connection to the directory. Tests replace it.
var adConnect = func(cfg *ActiveDirectoryConfig) (adLDAPConn, error) {
	conn, err := connectLDAP(cfg)
	if err != nil {
		return nil, err
	}
	return conn, nil
}

// connectLDAP establishes a connection and binds to Microsoft Active Directory.
func connectLDAP(cfg *ActiveDirectoryConfig) (*ldap.Conn, error) {
	serverURL := strings.TrimSpace(cfg.ServerURL)
	if serverURL == "" {
		return nil, fmt.Errorf("Active Directory server URL is required (e.g. ldap://192.168.1.50:389)")
	}

	tlsConfig := &tls.Config{
		InsecureSkipVerify: cfg.InsecureSkipTLS,
	}

	var conn *ldap.Conn
	var err error

	dialer := &net.Dialer{Timeout: 10 * time.Second}
	isLDAPS := strings.HasPrefix(strings.ToLower(serverURL), "ldaps://")
	if isLDAPS {
		addr := strings.TrimPrefix(serverURL, "ldaps://")
		if !strings.Contains(addr, ":") {
			addr += ":636"
		}
		rawConn, dialErr := tls.DialWithDialer(dialer, "tcp", addr, tlsConfig)
		if dialErr != nil {
			return nil, fmt.Errorf("failed to connect to Active Directory LDAPS server (%s): %w", serverURL, dialErr)
		}
		conn = ldap.NewConn(rawConn, true)
		conn.Start()
	} else {
		addr := strings.TrimPrefix(serverURL, "ldap://")
		if !strings.Contains(addr, ":") {
			addr += ":389"
		}
		conn, err = ldap.DialURL(serverURL, ldap.DialWithDialer(dialer))
		if err != nil {
			conn, err = ldap.Dial("tcp", addr)
		}
		if err == nil && cfg.UseTLS {
			if startTLSErr := conn.StartTLS(tlsConfig); startTLSErr != nil {
				conn.Close()
				return nil, fmt.Errorf("StartTLS handshake failed: %w", startTLSErr)
			}
		}
	}

	if err != nil {
		return nil, fmt.Errorf("failed to connect to Active Directory server (%s): %w", serverURL, err)
	}

	// Authenticate using BindDN & Password
	bindDN := strings.TrimSpace(cfg.BindDN)
	if bindDN != "" {
		if bindErr := conn.Bind(bindDN, cfg.BindPassword); bindErr != nil {
			conn.Close()
			return nil, fmt.Errorf("Active Directory authentication (Bind) failed for '%s': %w", bindDN, bindErr)
		}
	} else {
		// Unauthenticated bind attempt
		if bindErr := conn.UnauthenticatedBind(""); bindErr != nil {
			conn.Close()
			return nil, fmt.Errorf("anonymous bind failed (service account credentials required): %w", bindErr)
		}
	}

	return conn, nil
}

// adUserAttributes are the attributes read for every directory user.
func adUserAttributes(cfg *ActiveDirectoryConfig) []string {
	return []string{cfg.UsernameAttr, cfg.EmailAttr, cfg.DisplayNameAttr, "userPrincipalName", "cn", "department", "memberOf"}
}

const adPageSize = 500

// adSearchAllUsers reads every matching user with a paged search. A plain search with a size limit
// fails as soon as the directory holds more users than the server's page limit (1000 on Active
// Directory), so the sync must page. Any error aborts: a partial list must never drive deactivation.
func adSearchAllUsers(conn adLDAPConn, cfg *ActiveDirectoryConfig) ([]*ldap.Entry, error) {
	req := ldap.NewSearchRequest(
		strings.TrimSpace(cfg.BaseDN),
		ldap.ScopeWholeSubtree, ldap.NeverDerefAliases, 0, 60, false,
		cfg.UserFilter,
		adUserAttributes(cfg),
		nil,
	)
	sr, err := conn.SearchWithPaging(req, adPageSize)
	if err != nil {
		return nil, err
	}
	if sr == nil {
		return nil, nil
	}
	return sr.Entries, nil
}

// adSearchSample reads at most limit users for Test Connection. A server answers "size limit
// exceeded" (code 4) when more users match than were asked for. That is a success here: the
// entries read so far are the sample.
func adSearchSample(conn adLDAPConn, cfg *ActiveDirectoryConfig, limit int) ([]*ldap.Entry, error) {
	req := ldap.NewSearchRequest(
		strings.TrimSpace(cfg.BaseDN),
		ldap.ScopeWholeSubtree, ldap.NeverDerefAliases, limit, 10, false,
		cfg.UserFilter,
		adUserAttributes(cfg),
		nil,
	)
	sr, err := conn.Search(req)
	if err != nil && !ldap.IsErrorWithCode(err, ldap.LDAPResultSizeLimitExceeded) {
		return nil, err
	}
	if sr == nil {
		return nil, nil
	}
	return sr.Entries, nil
}

// getActiveDirectoryConfig handles GET /api/scim/ad/config
func (h *WorkspaceHandler) getActiveDirectoryConfig(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}

	row, err := store.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory)
	if isStoreNotFound(err) || row == nil || row.Data == "" {
		cfg := ActiveDirectoryConfig{Enabled: false}
		cfg.applyDefaults()
		SendJSON(ctx, cfg)
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load Active Directory configuration")
		return
	}

	var cfg ActiveDirectoryConfig
	if err := json.Unmarshal([]byte(row.Data), &cfg); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to parse Active Directory configuration")
		return
	}
	cfg.applyDefaults()

	if cfg.BindPassword != "" {
		cfg.BindPassword = adPasswordRedacted
	}

	SendJSON(ctx, cfg)
}

// updateActiveDirectoryConfig handles PUT /api/scim/ad/config
func (h *WorkspaceHandler) updateActiveDirectoryConfig(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}

	if h.callerRole(ctx) != "admin" {
		SendError(ctx, fasthttp.StatusForbidden, "only administrators can configure Active Directory")
		return
	}

	var incoming ActiveDirectoryConfig
	if err := json.Unmarshal(ctx.PostBody(), &incoming); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid Active Directory configuration payload")
		return
	}
	incoming.applyDefaults()

	// The sync status fields belong to the server. A client that saves its (possibly stale) copy of
	// the settings must not overwrite them, and a running sync must not be undone by a save.
	if row, err := store.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory); err == nil && row != nil && row.Data != "" {
		var prev ActiveDirectoryConfig
		if json.Unmarshal([]byte(row.Data), &prev) == nil {
			// Restore preserved password if placeholder was sent
			if incoming.BindPassword == adPasswordRedacted || incoming.BindPassword == "" {
				incoming.BindPassword = prev.BindPassword
			}
			incoming.LastSyncAt = prev.LastSyncAt
			incoming.LastSyncStatus = prev.LastSyncStatus
			incoming.LastSyncMessage = prev.LastSyncMessage
			incoming.LastSyncCount = prev.LastSyncCount
			incoming.DiscoveredUsersCount = prev.DiscoveredUsersCount
			incoming.LastSyncTrigger = prev.LastSyncTrigger
			incoming.LastSyncReport = prev.LastSyncReport
		}
	}

	raw, err := json.Marshal(incoming)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to serialize Active Directory configuration")
		return
	}

	if err := store.UpsertWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory, string(raw)); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to save Active Directory configuration")
		return
	}

	if incoming.BindPassword != "" {
		incoming.BindPassword = adPasswordRedacted
	}

	SendJSON(ctx, incoming)
}

// testActiveDirectoryConnection handles POST /api/scim/ad/test
func (h *WorkspaceHandler) testActiveDirectoryConnection(ctx *fasthttp.RequestCtx) {
	var cfg ActiveDirectoryConfig
	if err := json.Unmarshal(ctx.PostBody(), &cfg); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid request payload")
		return
	}
	cfg.applyDefaults()

	// If password is redacted, read stored password
	if cfg.BindPassword == adPasswordRedacted || cfg.BindPassword == "" {
		store := h.requireStore(ctx)
		if store != nil {
			if row, err := store.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory); err == nil && row != nil && row.Data != "" {
				var prev ActiveDirectoryConfig
				if json.Unmarshal([]byte(row.Data), &prev) == nil {
					cfg.BindPassword = prev.BindPassword
				}
			}
		}
	}

	conn, err := adConnect(&cfg)
	if err != nil {
		SendJSON(ctx, map[string]any{
			"success": false,
			"message": err.Error(),
		})
		return
	}
	defer conn.Close()

	baseDN := strings.TrimSpace(cfg.BaseDN)
	if baseDN == "" {
		SendJSON(ctx, map[string]any{
			"success": true,
			"message": "Connected and authenticated successfully to Active Directory! Note: Please set Base DN (e.g. DC=company,DC=local) to query users.",
		})
		return
	}

	// Read a small sample. Reaching the sample limit is not an error.
	entries, err := adSearchSample(conn, &cfg, 5)
	if err != nil {
		SendJSON(ctx, map[string]any{
			"success": false,
			"message": fmt.Sprintf("Authentication succeeded, but Base DN user search failed: %v", err),
		})
		return
	}

	sampleUsers := make([]string, 0, len(entries))
	for _, entry := range entries {
		name := entry.GetAttributeValue(cfg.UsernameAttr)
		if name == "" {
			name = entry.GetAttributeValue("userPrincipalName")
		}
		if name == "" {
			name = entry.GetAttributeValue("cn")
		}
		if name != "" {
			email := entry.GetAttributeValue(cfg.EmailAttr)
			if email != "" {
				name += " (" + email + ")"
			}
			if team := adPickTeam(&cfg, entry); team != "" {
				name += " [Team: " + team + "]"
			}
			sampleUsers = append(sampleUsers, name)
		}
	}

	SendJSON(ctx, map[string]any{
		"success":          true,
		"message":          fmt.Sprintf("Active Directory connection & search succeeded! Found %d sample users in Base DN.", len(entries)),
		"discovered_count": len(entries),
		"sample_users":     sampleUsers,
	})
}

// isSystemADGroup identifies standard Windows built-in or administrative groups that should not become user teams.
func isSystemADGroup(name string) bool {
	systemGroups := map[string]bool{
		"domain users":                            true,
		"domain guests":                           true,
		"domain computers":                        true,
		"domain controllers":                      true,
		"domain admins":                           true,
		"enterprise admins":                       true,
		"schema admins":                           true,
		"administrators":                          true,
		"users":                                   true,
		"guests":                                  true,
		"account operators":                       true,
		"server operators":                        true,
		"print operators":                         true,
		"backup operators":                        true,
		"replicator":                              true,
		"remote desktop users":                    true,
		"network configuration operators":         true,
		"performance monitor users":               true,
		"performance log users":                   true,
		"distributed com users":                   true,
		"iis_iusrs":                               true,
		"cryptographic operators":                 true,
		"event log readers":                       true,
		"cert publishers":                         true,
		"ras and ias servers":                     true,
		"allowed rodc password replication group": true,
		"denied rodc password replication group":  true,
		"read-only domain controllers":            true,
		"enterprise read-only domain controllers": true,
		"dnsadmins":                               true,
		"dnsupdateproxy":                          true,
		"group policy creator owners":             true,
		"pre-windows 2000 compatible access":      true,
		"windows authorization access group":      true,
	}
	return systemGroups[strings.ToLower(strings.TrimSpace(name))]
}

// extractADTeams extracts potential team/group names from an LDAP entry's department and memberOf attributes.
func extractADTeams(entry *ldap.Entry) []string {
	var teams []string
	seen := make(map[string]bool)

	// 1. Department attribute (e.g. "Engineering", "Marketing", "Sales")
	dept := strings.TrimSpace(entry.GetAttributeValue("department"))
	if dept != "" && !seen[strings.ToLower(dept)] {
		teams = append(teams, dept)
		seen[strings.ToLower(dept)] = true
	}

	// 2. memberOf attributes (group DNs, e.g. CN=Engineering,OU=Groups,DC=company,DC=local)
	for _, groupName := range adMemberOfGroups(entry) {
		if isSystemADGroup(groupName) {
			continue
		}
		lower := strings.ToLower(groupName)
		if !seen[lower] {
			teams = append(teams, groupName)
			seen[lower] = true
		}
	}

	return teams
}

// adMemberOfGroups returns the CN of every group in the entry's memberOf attribute, in directory order.
func adMemberOfGroups(entry *ldap.Entry) []string {
	var groups []string
	for _, rawDN := range entry.GetAttributeValues("memberOf") {
		rawDN = strings.TrimSpace(rawDN)
		if rawDN == "" {
			continue
		}
		firstPart := strings.TrimSpace(strings.Split(rawDN, ",")[0])
		if strings.HasPrefix(strings.ToLower(firstPart), "cn=") {
			if groupName := strings.TrimSpace(firstPart[3:]); groupName != "" {
				groups = append(groups, groupName)
			}
		}
	}
	return groups
}

// adPickTeam chooses the ONE team a user belongs to. The team store lets a user join only one team,
// so creating a team for every department and group only leaves empty teams behind. The choice is
// deterministic: groups are sorted, never taken in directory order.
func adPickTeam(cfg *ActiveDirectoryConfig, entry *ldap.Entry) string {
	dept := strings.TrimSpace(entry.GetAttributeValue("department"))
	if cfg.TeamSource == adTeamSourceDepartment {
		return dept
	}

	var groups []string
	prefix := strings.ToLower(cfg.TeamGroupPrefix)
	for _, g := range adMemberOfGroups(entry) {
		if isSystemADGroup(g) {
			continue
		}
		if prefix != "" && !strings.HasPrefix(strings.ToLower(g), prefix) {
			continue
		}
		groups = append(groups, g)
	}
	sort.Slice(groups, func(i, j int) bool {
		li, lj := strings.ToLower(groups[i]), strings.ToLower(groups[j])
		if li != lj {
			return li < lj
		}
		return groups[i] < groups[j]
	})

	if cfg.TeamSource == adTeamSourceGroup {
		if len(groups) > 0 {
			return groups[0]
		}
		return ""
	}
	if dept != "" {
		return dept
	}
	if len(groups) > 0 {
		return groups[0]
	}
	return ""
}

// adMappedRole returns the role of the first role mapping whose group the user belongs to.
func adMappedRole(cfg *ActiveDirectoryConfig, entry *ldap.Entry) (string, bool) {
	if len(cfg.RoleMappings) == 0 {
		return "", false
	}
	member := make(map[string]bool)
	for _, g := range adMemberOfGroups(entry) {
		member[strings.ToLower(g)] = true
	}
	for _, m := range cfg.RoleMappings {
		if member[strings.ToLower(strings.TrimSpace(m.Group))] {
			return m.Role, true
		}
	}
	return "", false
}

// adEntryIdentity derives the username and email of a directory entry.
func adEntryIdentity(cfg *ActiveDirectoryConfig, entry *ldap.Entry) (username, email string) {
	username = strings.TrimSpace(entry.GetAttributeValue(cfg.UsernameAttr))
	if username == "" {
		if upn := entry.GetAttributeValue("userPrincipalName"); upn != "" {
			username = strings.Split(upn, "@")[0]
		}
	}
	if username == "" {
		username = strings.TrimSpace(entry.GetAttributeValue("cn"))
	}
	username = strings.ToLower(strings.TrimSpace(username))
	if username == "" {
		return "", ""
	}

	email = strings.TrimSpace(strings.ToLower(entry.GetAttributeValue(cfg.EmailAttr)))
	if email == "" {
		upn := strings.TrimSpace(entry.GetAttributeValue("userPrincipalName"))
		if strings.Contains(upn, "@") {
			email = strings.ToLower(upn)
		}
	}
	if email == "" && cfg.Domain != "" {
		email = username + "@" + strings.TrimPrefix(cfg.Domain, "@")
	}
	return username, email
}

// adIsADManaged reports whether a user was provisioned from (or linked to) Active Directory.
func adIsADManaged(u *tables.TableUser) bool {
	return u != nil && strings.HasPrefix(strings.ToLower(u.ExternalID), "ad:")
}

// adIsADTeam reports whether the sync created the team.
func adIsADTeam(team *tables.TableTeam) bool {
	return team != nil && team.SourceID != nil && strings.HasPrefix(strings.ToLower(*team.SourceID), "ad:")
}

// syncActiveDirectoryUsers handles POST /api/scim/ad/sync
func (h *WorkspaceHandler) syncActiveDirectoryUsers(ctx *fasthttp.RequestCtx) {
	if h.requireStore(ctx) == nil {
		return
	}

	if h.callerRole(ctx) != "admin" {
		SendError(ctx, fasthttp.StatusForbidden, "only administrators can perform Active Directory sync")
		return
	}

	counts, err := h.runADSync(ctx, "manual")
	if err != nil {
		var syncErr *adSyncError
		if errors.As(err, &syncErr) {
			SendError(ctx, syncErr.status, syncErr.msg)
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	_, statusMsg := counts.summary()

	SendJSON(ctx, map[string]any{
		"success":             true,
		"message":             statusMsg,
		"discovered_count":    counts.discovered,
		"created_count":       counts.created,
		"existing_count":      counts.existing,
		"updated_count":       counts.updated,
		"deactivated_count":   counts.deactivated,
		"skipped_count":       counts.skipped,
		"teams_created_count": counts.teamsCreated,
		"quota_reached":       counts.quotaReached,
		"setup_failed_count":  counts.setupFailed,
	})
}

// adSyncError carries the HTTP status a failed sync maps to.
type adSyncError struct {
	status int
	msg    string
}

func (e *adSyncError) Error() string { return e.msg }

// runADSync runs one full synchronisation. It is shared by the manual button and the scheduler.
func (h *WorkspaceHandler) runADSync(ctx *fasthttp.RequestCtx, trigger string) (*adSyncCounts, error) {
	ws := h.scimWorkspaceStore()
	if ws == nil || h.store == nil || h.store.ConfigStore == nil {
		return nil, &adSyncError{fasthttp.StatusServiceUnavailable, "workspace store is not available"}
	}

	if !adSyncRunning.CompareAndSwap(false, true) {
		return nil, &adSyncError{fasthttp.StatusConflict, "an Active Directory sync is already running. Try again when it finishes."}
	}
	defer adSyncRunning.Store(false)

	row, err := ws.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory)
	if err != nil || row == nil || row.Data == "" {
		return nil, &adSyncError{fasthttp.StatusBadRequest, "Active Directory is not configured yet. Please configure server details first."}
	}

	var cfg ActiveDirectoryConfig
	if err := json.Unmarshal([]byte(row.Data), &cfg); err != nil {
		return nil, &adSyncError{fasthttp.StatusInternalServerError, "failed to parse Active Directory configuration"}
	}
	cfg.applyDefaults()

	if !cfg.Enabled {
		return nil, &adSyncError{fasthttp.StatusBadRequest, "Active Directory sync is currently disabled. Please enable it in settings."}
	}
	if strings.TrimSpace(cfg.BaseDN) == "" {
		return nil, &adSyncError{fasthttp.StatusBadRequest, "Base DN is required for Active Directory user sync (e.g. DC=company,DC=local)"}
	}

	conn, err := adConnect(&cfg)
	if err != nil {
		h.recordADSyncResult(ctx, "failed", err.Error(), trigger, nil)
		return nil, &adSyncError{fasthttp.StatusBadRequest, err.Error()}
	}
	defer conn.Close()

	entries, err := adSearchAllUsers(conn, &cfg)
	if err != nil {
		msg := fmt.Sprintf("Active Directory user search failed: %v", err)
		h.recordADSyncResult(ctx, "failed", msg, trigger, nil)
		return nil, &adSyncError{fasthttp.StatusInternalServerError, msg}
	}

	counts := h.adSyncEntries(ctx, &cfg, entries)
	status, statusMsg := counts.summary()
	h.recordADSyncResult(ctx, status, statusMsg, trigger, &counts)
	return &counts, nil
}

// adSyncCounts is the outcome of one Active Directory sync.
type adSyncCounts struct {
	discovered   int
	created      int
	existing     int
	updated      int
	deactivated  int
	skipped      int
	teamsCreated int
	// setupFailed counts users whose Prompt Repository or default-team setup did not complete.
	setupFailed  int
	quotaReached bool
	report       ADSyncReport
	// vkChecked remembers teams whose default virtual key link was already verified in this run.
	vkChecked map[string]bool
}

// summary returns the status recorded for the sync and the message shown to the admin. "partial"
// means the sync ran to the end but at least one user's setup did not complete.
func (c adSyncCounts) summary() (status, message string) {
	status = "success"
	lead := "Successfully synced Active Directory!"
	if c.setupFailed > 0 {
		status = "partial"
		lead = "Active Directory sync finished with problems."
	}
	message = fmt.Sprintf("%s Discovered %d users: %d new users created, %d existing users.", lead, c.discovered, c.created, c.existing)
	if c.updated > 0 {
		message += fmt.Sprintf(" Updated %d existing user(s).", c.updated)
	}
	if c.deactivated > 0 {
		message += fmt.Sprintf(" Deactivated %d user(s) no longer in Active Directory.", c.deactivated)
	}
	if c.skipped > 0 {
		message += fmt.Sprintf(" Skipped %d reserved account(s).", c.skipped)
	}
	if c.teamsCreated > 0 {
		message += fmt.Sprintf(" Created %d new team(s) from Active Directory groups/departments.", c.teamsCreated)
	}
	if c.setupFailed > 0 {
		message += fmt.Sprintf(" Prompt Repository or team setup failed for %d user(s); check the gateway logs.", c.setupFailed)
	}
	if c.quotaReached {
		message += " Note: Further accounts paused because the license user limit was reached."
	}
	return status, message
}

func (h *WorkspaceHandler) recordADSyncResult(ctx *fasthttp.RequestCtx, status, message, trigger string, counts *adSyncCounts) {
	ws := h.scimWorkspaceStore()
	if ws == nil {
		return
	}
	// Re-read the settings so a save made while the sync ran is not overwritten.
	var cfg ActiveDirectoryConfig
	if row, err := ws.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory); err == nil && row != nil && row.Data != "" {
		if json.Unmarshal([]byte(row.Data), &cfg) != nil {
			return
		}
	}
	cfg.applyDefaults()

	cfg.LastSyncAt = time.Now().UTC().Format(time.RFC3339)
	cfg.LastSyncStatus = status
	cfg.LastSyncMessage = message
	cfg.LastSyncTrigger = trigger
	if counts != nil {
		cfg.LastSyncCount = counts.created
		cfg.DiscoveredUsersCount = counts.discovered
		report := counts.report
		cfg.LastSyncReport = &report
	} else {
		cfg.LastSyncCount = 0
		cfg.DiscoveredUsersCount = 0
		cfg.LastSyncReport = &ADSyncReport{Errors: []string{message}}
	}

	if raw, err := json.Marshal(cfg); err == nil {
		_ = ws.UpsertWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory, string(raw))
	}
}
