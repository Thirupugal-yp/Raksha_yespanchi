package handlers

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/go-ldap/ldap/v3"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
)

const WorkspaceSettingActiveDirectory = "active_directory"

// ActiveDirectoryConfig stores settings to connect to an on-premises Microsoft Active Directory (AD DS) server via LDAP/LDAPS.
type ActiveDirectoryConfig struct {
	Enabled              bool   `json:"enabled"`
	ServerURL            string `json:"server_url"`             // e.g. ldap://192.168.1.100:389 or ldaps://ad.company.local:636
	Domain               string `json:"domain"`                 // e.g. company.local
	BaseDN               string `json:"base_dn"`                // e.g. DC=company,DC=local or OU=Employees,DC=company,DC=local
	BindDN               string `json:"bind_dn"`                // e.g. CN=Administrator,CN=Users,DC=company,DC=local or admin@company.local
	BindPassword         string `json:"bind_password"`          // Service account password
	UseTLS               bool   `json:"use_tls"`                // Upgrade plain connection to StartTLS
	InsecureSkipTLS      bool   `json:"insecure_skip_tls"`      // Trust self-signed certificates from internal AD
	UserFilter           string `json:"user_filter"`            // e.g. (&(objectCategory=person)(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))
	UsernameAttr         string `json:"username_attr"`          // default: sAMAccountName
	EmailAttr            string `json:"email_attr"`             // default: mail
	DisplayNameAttr      string `json:"display_name_attr"`      // default: displayName
	DefaultRole          string `json:"default_role"`           // default: user
	LastSyncAt           string `json:"last_sync_at,omitempty"`
	LastSyncStatus       string `json:"last_sync_status,omitempty"`
	LastSyncMessage      string `json:"last_sync_message,omitempty"`
	LastSyncCount        int    `json:"last_sync_count,omitempty"`
	DiscoveredUsersCount int    `json:"discovered_users_count,omitempty"`
}

const adPasswordRedacted = "********"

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

	// Restore preserved password if placeholder was sent
	if incoming.BindPassword == adPasswordRedacted || incoming.BindPassword == "" {
		if row, err := store.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory); err == nil && row != nil && row.Data != "" {
			var prev ActiveDirectoryConfig
			if json.Unmarshal([]byte(row.Data), &prev) == nil {
				incoming.BindPassword = prev.BindPassword
				if incoming.LastSyncAt == "" {
					incoming.LastSyncAt = prev.LastSyncAt
					incoming.LastSyncStatus = prev.LastSyncStatus
					incoming.LastSyncMessage = prev.LastSyncMessage
					incoming.LastSyncCount = prev.LastSyncCount
					incoming.DiscoveredUsersCount = prev.DiscoveredUsersCount
				}
			}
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

	conn, err := connectLDAP(&cfg)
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

	// Test user search query with limit 5
	searchReq := ldap.NewSearchRequest(
		baseDN,
		ldap.ScopeWholeSubtree, ldap.NeverDerefAliases, 5, 10, false,
		cfg.UserFilter,
		[]string{cfg.UsernameAttr, cfg.EmailAttr, cfg.DisplayNameAttr, "userPrincipalName", "cn", "department", "memberOf"},
		nil,
	)

	sr, err := conn.Search(searchReq)
	if err != nil {
		SendJSON(ctx, map[string]any{
			"success": false,
			"message": fmt.Sprintf("Authentication succeeded, but Base DN user search failed: %v", err),
		})
		return
	}

	sampleUsers := make([]string, 0, len(sr.Entries))
	for _, entry := range sr.Entries {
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
			adTeams := extractADTeams(entry)
			if len(adTeams) > 0 {
				name += " [Team: " + strings.Join(adTeams, ", ") + "]"
			}
			sampleUsers = append(sampleUsers, name)
		}
	}

	SendJSON(ctx, map[string]any{
		"success":          true,
		"message":          fmt.Sprintf("Active Directory connection & search succeeded! Found %d sample users in Base DN.", len(sr.Entries)),
		"discovered_count": len(sr.Entries),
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
	memberOfValues := entry.GetAttributeValues("memberOf")
	for _, rawDN := range memberOfValues {
		rawDN = strings.TrimSpace(rawDN)
		if rawDN == "" {
			continue
		}
		firstPart := strings.TrimSpace(strings.Split(rawDN, ",")[0])
		if strings.HasPrefix(strings.ToLower(firstPart), "cn=") {
			groupName := strings.TrimSpace(firstPart[3:])
			if groupName == "" || isSystemADGroup(groupName) {
				continue
			}
			lower := strings.ToLower(groupName)
			if !seen[lower] {
				teams = append(teams, groupName)
				seen[lower] = true
			}
		}
	}

	return teams
}

// adAssignUserToTeam ensures that the team exists (creates it if missing) and adds the user as a member.
// Returns true if a brand new team was created in the database. The error reports a failed
// Prompt Repository sync; a rejected team membership (a user can only join one team) is not one.
func (h *WorkspaceHandler) adAssignUserToTeam(ctx *fasthttp.RequestCtx, teamName string, userID string) (bool, error) {
	teamName = strings.TrimSpace(teamName)
	if teamName == "" || userID == "" {
		return false, nil
	}
	if h.store == nil || h.store.ConfigStore == nil {
		return false, nil
	}

	teamCreated := false
	var syncErr error
	team, _ := h.store.ConfigStore.GetTeamByName(ctx, teamName, "")
	if team == nil {
		now := time.Now().UTC()
		sourceID := "ad:" + strings.ToLower(teamName)
		team = &tables.TableTeam{
			ID:        uuid.NewString(),
			Name:      teamName,
			SourceID:  &sourceID,
			CreatedAt: now,
			UpdatedAt: now,
		}
		if err := h.store.ConfigStore.CreateTeam(ctx, team); err != nil {
			logger.Warn("Active Directory sync: failed to create team '%s': %v", teamName, err)
			return false, nil
		}
		teamCreated = true
		if h.promptLifecycle != nil {
			if err := h.promptLifecycle.OnTeamCreated(ctx, team); err != nil {
				syncErr = fmt.Errorf("create Prompt Repository folder for team '%s': %w", teamName, err)
			}
		}
		logger.Info("Active Directory sync: created new team '%s' (id=%s) from AD group/department", teamName, team.ID)
	}

	ws := h.scimWorkspaceStore()
	if ws == nil {
		return teamCreated, syncErr
	}

	// Avoid duplicate team member insert
	if members, err := ws.ListTeamMembers(ctx, team.ID); err == nil {
		for _, m := range members {
			if m.UserID == userID {
				return teamCreated, syncErr
			}
		}
	}

	if err := ws.AddTeamMember(ctx, team.ID, userID); err == nil {
		if refresher, ok := h.governanceManager.(interface{ RefreshUserTeams(context.Context, string) }); ok {
			refresher.RefreshUserTeams(ctx, userID)
		}
		if h.promptLifecycle != nil {
			if hookErr := h.promptLifecycle.OnTeamMemberAdded(ctx, team.ID, userID); hookErr != nil {
				syncErr = errors.Join(syncErr, fmt.Errorf("sync Prompt Repository for team '%s': %w", teamName, hookErr))
			}
		}
		logger.Info("Active Directory sync: added user %s to team '%s'", userID, teamName)
	} else {
		logger.Warn("Active Directory sync: failed to add user %s to team '%s': %v", userID, teamName, err)
	}

	return teamCreated, syncErr
}

// syncActiveDirectoryUsers handles POST /api/scim/ad/sync
func (h *WorkspaceHandler) syncActiveDirectoryUsers(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}

	if h.callerRole(ctx) != "admin" {
		SendError(ctx, fasthttp.StatusForbidden, "only administrators can perform Active Directory sync")
		return
	}

	row, err := store.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory)
	if err != nil || row == nil || row.Data == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Active Directory is not configured yet. Please configure server details first.")
		return
	}

	var cfg ActiveDirectoryConfig
	if err := json.Unmarshal([]byte(row.Data), &cfg); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to parse Active Directory configuration")
		return
	}
	cfg.applyDefaults()

	if !cfg.Enabled {
		SendError(ctx, fasthttp.StatusBadRequest, "Active Directory sync is currently disabled. Please enable it in settings.")
		return
	}

	baseDN := strings.TrimSpace(cfg.BaseDN)
	if baseDN == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Base DN is required for Active Directory user sync (e.g. DC=company,DC=local)")
		return
	}

	conn, err := connectLDAP(&cfg)
	if err != nil {
		h.recordADSyncResult(ctx, &cfg, "failed", err.Error(), 0, 0)
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	defer conn.Close()

	// Search up to 1000 users in Active Directory
	searchReq := ldap.NewSearchRequest(
		baseDN,
		ldap.ScopeWholeSubtree, ldap.NeverDerefAliases, 1000, 30, false,
		cfg.UserFilter,
		[]string{cfg.UsernameAttr, cfg.EmailAttr, cfg.DisplayNameAttr, "userPrincipalName", "cn", "department", "memberOf"},
		nil,
	)

	sr, err := conn.Search(searchReq)
	if err != nil {
		msg := fmt.Sprintf("Active Directory user search failed: %v", err)
		h.recordADSyncResult(ctx, &cfg, "failed", msg, 0, 0)
		SendError(ctx, fasthttp.StatusInternalServerError, msg)
		return
	}

	counts := h.adSyncEntries(ctx, &cfg, sr.Entries)
	status, statusMsg := counts.summary()
	h.recordADSyncResult(ctx, &cfg, status, statusMsg, counts.created, counts.discovered)

	SendJSON(ctx, map[string]any{
		"success":             true,
		"message":             statusMsg,
		"discovered_count":    counts.discovered,
		"created_count":       counts.created,
		"existing_count":      counts.existing,
		"teams_created_count": counts.teamsCreated,
		"quota_reached":       counts.quotaReached,
		"setup_failed_count":  counts.setupFailed,
	})
}

// adSyncCounts is the outcome of one Active Directory sync.
type adSyncCounts struct {
	discovered   int
	created      int
	existing     int
	teamsCreated int
	// setupFailed counts users whose Prompt Repository or default-team setup did not complete.
	setupFailed  int
	quotaReached bool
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

// adSyncEntries creates a gateway user for each new directory entry and joins users to their AD
// teams. A failed setup for one user is logged and counted, and the sync carries on with the rest.
func (h *WorkspaceHandler) adSyncEntries(ctx *fasthttp.RequestCtx, cfg *ActiveDirectoryConfig, entries []*ldap.Entry) adSyncCounts {
	counts := adSyncCounts{discovered: len(entries)}

	// assignTeams reports whether the Prompt Repository sync failed for any of the user's teams.
	assignTeams := func(teamNames []string, userID string) bool {
		failed := false
		for _, teamName := range teamNames {
			created, err := h.adAssignUserToTeam(ctx, teamName, userID)
			if created {
				counts.teamsCreated++
			}
			if err != nil {
				logger.Error("Active Directory sync: team setup failed for user %s: %v", userID, err)
				failed = true
			}
		}
		return failed
	}

	now := time.Now().UTC()
	for _, entry := range entries {
		username := strings.TrimSpace(entry.GetAttributeValue(cfg.UsernameAttr))
		if username == "" {
			upn := entry.GetAttributeValue("userPrincipalName")
			if upn != "" {
				username = strings.Split(upn, "@")[0]
			}
		}
		if username == "" {
			username = strings.TrimSpace(entry.GetAttributeValue("cn"))
		}
		if username == "" {
			continue
		}

		// Normalize username
		username = strings.ToLower(username)

		email := strings.TrimSpace(strings.ToLower(entry.GetAttributeValue(cfg.EmailAttr)))
		if email == "" {
			upn := strings.TrimSpace(entry.GetAttributeValue("userPrincipalName"))
			if strings.Contains(upn, "@") {
				email = strings.ToLower(upn)
			}
		}
		if email == "" && cfg.Domain != "" {
			email = username + "@" + strings.TrimPrefix(cfg.Domain, "@")
		}

		adTeams := extractADTeams(entry)

		// Check if user already exists by username
		existing, getErr := h.store.ConfigStore.GetUserByUsername(ctx, username)
		if getErr == nil && existing != nil {
			counts.existing++
			if assignTeams(adTeams, existing.ID) {
				counts.setupFailed++
			}
			continue
		}

		// Also check if user already exists by email to avoid unique constraint conflict
		if email != "" {
			existingByEmail, emailErr := h.store.ConfigStore.GetUserByEmail(ctx, email)
			if emailErr == nil && existingByEmail != nil {
				counts.existing++
				if assignTeams(adTeams, existingByEmail.ID) {
					counts.setupFailed++
				}
				continue
			}
		}

		// Verify license limit before creating new user
		if h.store != nil && h.store.ConfigStore != nil {
			usage, usageErr := loadProductUserUsage(ctx, h.store.ConfigStore)
			if usageErr == nil {
				if blockReason := usage.BlockReason(); blockReason != "" {
					counts.quotaReached = true
					logger.Warn("Active Directory sync stopped user creation: %s", blockReason)
					break
				}
			}
		}

		// Generate a temporary password so the user can log in for the first time.
		// MustChangePassword=true forces a reset on first login.
		tempPass, _ := generateTemporaryPassword()
		hashedPassword, hashErr := encrypt.Hash(tempPass)
		if hashErr != nil {
			hashedPassword = "ad-managed-account"
			tempPass = ""
		}

		role := cfg.DefaultRole
		if role == "" {
			role = "user"
		}

		newUser := &tables.TableUser{
			ID:                 uuid.NewString(),
			Username:           username,
			Email:              email,
			Password:           hashedPassword,
			Role:               role,
			Status:             tables.UserStatusApproved,
			ExternalID:         "ad:" + username,
			MustChangePassword: true,
			CreatedAt:          now,
			UpdatedAt:          now,
		}

		if createErr := h.store.ConfigStore.CreateUser(ctx, newUser); createErr != nil {
			logger.Warn("failed to persist Active Directory user %s: %v", username, createErr)
			continue
		}

		setupFailed := false
		if h.promptLifecycle != nil {
			if err := h.promptLifecycle.OnUserCreated(ctx, newUser, true); err != nil {
				logger.Error("Active Directory sync: user %s was created but Prompt Repository setup failed: %v", username, err)
				setupFailed = true
			}
		}

		// Send welcome email with temporary password (same as SCIM provisioning flow).
		if tempPass != "" && newUser.Email != "" {
			trySendProvisionedEmail(h.store.ConfigStore, ctx, newUser.Username, newUser.Email, tempPass)
		}

		// Assign to AD teams (creating team if it exists in AD) or fall back to default SCIM team
		if len(adTeams) > 0 {
			if assignTeams(adTeams, newUser.ID) {
				setupFailed = true
			}
		} else if err := h.scimAssignDefaultTeam(ctx, newUser.ID); err != nil {
			logger.Error("Active Directory sync: default team setup failed for user %s: %v", username, err)
			setupFailed = true
		}
		if setupFailed {
			counts.setupFailed++
		}

		counts.created++
	}
	return counts
}

func (h *WorkspaceHandler) recordADSyncResult(ctx *fasthttp.RequestCtx, cfg *ActiveDirectoryConfig, status, message string, syncedCount, discoveredCount int) {
	cfg.LastSyncAt = time.Now().UTC().Format(time.RFC3339)
	cfg.LastSyncStatus = status
	cfg.LastSyncMessage = message
	cfg.LastSyncCount = syncedCount
	cfg.DiscoveredUsersCount = discoveredCount

	raw, err := json.Marshal(cfg)
	if err == nil {
		store := h.requireStore(ctx)
		if store != nil {
			_ = store.UpsertWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory, string(raw))
		}
	}
}
