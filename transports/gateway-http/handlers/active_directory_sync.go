package handlers

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/go-ldap/ldap/v3"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
)

// adSyncRunning stops two syncs (button and scheduler, or two clicks) from running at once.
var adSyncRunning atomic.Bool

// adDeactivateMaxFraction is the share of AD-managed users a single sync may deactivate. A bigger
// share almost always means the filter or Base DN was changed, not that most staff left, so the
// sync refuses and reports it instead of locking everyone out.
const adDeactivateMaxFraction = 0.5

// adDeactivateMinGuard is the number of AD-managed users below which the fraction guard is not applied.
const adDeactivateMinGuard = 5

// adAudit writes one audit event for an object the sync created, changed or removed.
func (h *WorkspaceHandler) adAudit(ctx *fasthttp.RequestCtx, action, target, detail string) {
	ws := h.scimWorkspaceStore()
	if ws == nil {
		return
	}
	ip := ""
	if addr := ctx.RemoteIP(); addr != nil {
		ip = addr.String()
	}
	_ = ws.CreateAuditLog(ctx, &tables.TableAuditLog{
		Action:    action,
		Outcome:   "success",
		Initiator: "ad:sync",
		Target:    target,
		Method:    "SYNC",
		Path:      "/api/scim/ad/sync",
		IP:        ip,
		Detail:    detail,
		CreatedAt: time.Now().UTC(),
	})
}

// adSyncEntries creates or updates a gateway user for each directory entry and places users in their
// AD team. A failed setup for one user is logged and counted, and the sync carries on with the rest.
func (h *WorkspaceHandler) adSyncEntries(ctx *fasthttp.RequestCtx, cfg *ActiveDirectoryConfig, entries []*ldap.Entry) adSyncCounts {
	counts := adSyncCounts{discovered: len(entries)}
	cs := h.store.ConfigStore

	allUsers, _ := cs.GetUsers(ctx)
	byExternal := make(map[string]*tables.TableUser, len(allUsers))
	for _, u := range allUsers {
		if u != nil && u.ExternalID != "" {
			byExternal[strings.ToLower(u.ExternalID)] = u
		}
	}
	seen := make(map[string]bool, len(entries)) // IDs of users present in the directory
	quotaBlocked := false

	for _, entry := range entries {
		username, email := adEntryIdentity(cfg, entry)
		if username == "" {
			continue
		}
		// The built-in admin signs in through its own path. A directory user with the same name could
		// never sign in and would be moved into teams, so leave that name alone.
		if isBuiltinAdminIdentity(ctx, cs, username, email) {
			counts.skipped++
			counts.report.add(&counts.report.Skipped, username+" (reserved for the built-in admin)")
			logger.Warn("Active Directory sync: skipped %s because it matches the built-in admin account", username)
			continue
		}

		externalID := "ad:" + username
		teamName := adPickTeam(cfg, entry)

		existing := byExternal[strings.ToLower(externalID)]
		if existing == nil {
			if u, err := cs.GetUserByUsername(ctx, username); err == nil && u != nil {
				existing = u
			}
		}
		if existing == nil && email != "" {
			if u, err := cs.GetUserByEmail(ctx, email); err == nil && u != nil {
				existing = u
			}
		}

		if existing != nil {
			seen[existing.ID] = true
			counts.existing++
			failed := false
			changed, err := h.adUpdateExistingUser(ctx, cfg, entry, existing, externalID, email)
			if err != nil {
				logger.Error("Active Directory sync: updating user %s failed: %v", username, err)
				counts.report.add(&counts.report.Errors, fmt.Sprintf("%s: %v", username, err))
				failed = true
			}
			if changed {
				counts.updated++
				counts.report.add(&counts.report.Updated, username)
			}
			if h.adPlaceUser(ctx, cfg, &counts, existing, teamName) {
				failed = true
			}
			if failed {
				counts.setupFailed++
			}
			continue
		}

		// New user. A reached licence limit stops creating users but must not stop the sync: existing
		// users further down the list still need their updates and team placement.
		if quotaBlocked {
			continue
		}
		if usage, usageErr := loadProductUserUsage(ctx, cs); usageErr == nil {
			if blockReason := usage.BlockReason(); blockReason != "" {
				quotaBlocked = true
				counts.quotaReached = true
				logger.Warn("Active Directory sync stopped user creation: %s", blockReason)
				continue
			}
		}

		newUser, failed := h.adCreateUser(ctx, cfg, entry, username, email, externalID, teamName, &counts)
		if newUser == nil {
			continue
		}
		seen[newUser.ID] = true
		if failed {
			counts.setupFailed++
		}
		counts.created++
		counts.report.add(&counts.report.Created, newUser.Username)
		h.adAudit(ctx, "create", "user:"+newUser.Username, "created by Active Directory sync")
	}

	h.adDeactivateMissing(ctx, cfg, seen, &counts)
	return counts
}

// adCreateUser builds a gateway user from a directory entry. It returns nil when the user could not
// be stored; the bool reports a failed Prompt Repository, budget or team setup.
func (h *WorkspaceHandler) adCreateUser(
	ctx *fasthttp.RequestCtx,
	cfg *ActiveDirectoryConfig,
	entry *ldap.Entry,
	username, email, externalID, teamName string,
	counts *adSyncCounts,
) (*tables.TableUser, bool) {
	cs := h.store.ConfigStore

	// Generate a temporary password so the user can log in for the first time.
	// MustChangePassword=true forces a reset on first login.
	tempPass, _ := generateTemporaryPassword()
	hashedPassword, hashErr := encrypt.Hash(tempPass)
	if hashErr != nil {
		hashedPassword = "ad-managed-account"
		tempPass = ""
	}

	requestedRole := cfg.DefaultRole
	if mapped, ok := adMappedRole(cfg, entry); ok {
		requestedRole = mapped
	}
	role := h.scimValidRole(ctx, requestedRole, "")

	now := time.Now().UTC()
	newUser := &tables.TableUser{
		ID:                 uuid.NewString(),
		Username:           h.scimAllocateUsername(ctx, username, username, email, ""),
		Email:              email,
		Password:           hashedPassword,
		Role:               role,
		Status:             tables.UserStatusApproved,
		ExternalID:         externalID,
		MustChangePassword: true,
		Budget:             cfg.DefaultBudget,
		RateLimit:          cfg.DefaultRateLimit,
		AllowedSections:    cfg.DefaultAllowedSections,
		CreatedAt:          now,
		UpdatedAt:          now,
	}

	if createErr := cs.CreateUser(ctx, newUser); createErr != nil {
		logger.Warn("failed to persist Active Directory user %s: %v", username, createErr)
		counts.report.add(&counts.report.Errors, fmt.Sprintf("%s: could not be created: %v", username, createErr))
		return nil, false
	}

	failed := false
	// The default budget and rate limit are rows of their own that the governance plugin enforces.
	if newUser.Budget > 0 || newUser.RateLimit > 0 {
		sh := &SessionHandler{configStore: cs}
		if syncer, ok := h.governanceManager.(UserGovernanceSyncer); ok {
			sh.userGovernance = syncer
		}
		if err := sh.materializeUserGovernanceLimits(ctx, newUser); err != nil {
			logger.Error("Active Directory sync: default budget for user %s failed: %v", username, err)
			counts.report.add(&counts.report.Errors, fmt.Sprintf("%s: default budget/rate limit failed: %v", username, err))
			failed = true
		} else if err := cs.UpdateUser(ctx, newUser); err != nil {
			logger.Error("Active Directory sync: saving default budget for user %s failed: %v", username, err)
			failed = true
		}
	}

	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnUserCreated(ctx, newUser, true); err != nil {
			logger.Error("Active Directory sync: user %s was created but Prompt Repository setup failed: %v", username, err)
			failed = true
		}
	}

	// Send welcome email with temporary password (same as SCIM provisioning flow). It is pointless
	// when the temporary password has been switched off for directory users.
	localPasswordAllowed := !(cfg.AuthViaAD && cfg.DisableLocalPasswordForAD)
	if localPasswordAllowed && tempPass != "" && newUser.Email != "" {
		trySendProvisionedEmail(cs, ctx, newUser.Username, newUser.Email, tempPass)
	}

	if h.adPlaceUser(ctx, cfg, counts, newUser, teamName) {
		failed = true
	}
	return newUser, failed
}

// adUpdateExistingUser links a matched user to the directory and keeps AD-managed fields current.
// It reports whether anything changed.
func (h *WorkspaceHandler) adUpdateExistingUser(
	ctx *fasthttp.RequestCtx,
	cfg *ActiveDirectoryConfig,
	entry *ldap.Entry,
	user *tables.TableUser,
	externalID, email string,
) (bool, error) {
	cs := h.store.ConfigStore
	prev := *user
	changed := false
	identityChanged := false

	// Link by stable directory identity. A user that came from SCIM keeps its own external id.
	if strings.TrimSpace(user.ExternalID) == "" {
		user.ExternalID = externalID
		changed = true
	}

	if adIsADManaged(user) {
		if email != "" && !strings.EqualFold(user.Email, email) {
			other, err := cs.GetUserByEmail(ctx, email)
			if err != nil || other == nil || other.ID == user.ID {
				user.Email = email
				changed = true
				identityChanged = true
			}
		}
		if mapped, ok := adMappedRole(cfg, entry); ok {
			role := h.scimValidRole(ctx, mapped, user.Role)
			if !strings.EqualFold(role, user.Role) {
				user.Role = role
				changed = true
			}
		}
	}

	if !changed {
		return false, nil
	}
	user.UpdatedAt = time.Now().UTC()
	if err := h.scimPersistUserChange(ctx, &prev, user); err != nil {
		*user = prev
		return false, err
	}
	h.adAudit(ctx, "update", "user:"+user.Username, "updated by Active Directory sync")
	if identityChanged {
		if err := h.scimAfterUserChange(ctx, &prev, user); err != nil {
			return true, err
		}
	}
	return true, nil
}

// adPlaceUser puts the user in their one team and removes stale AD-made memberships. It returns true
// when a Prompt Repository or team step failed.
func (h *WorkspaceHandler) adPlaceUser(ctx *fasthttp.RequestCtx, cfg *ActiveDirectoryConfig, counts *adSyncCounts, user *tables.TableUser, teamName string) bool {
	ws := h.scimWorkspaceStore()
	if ws == nil {
		return false
	}
	cs := h.store.ConfigStore

	fallbackTeamID := cfg.DefaultTeamID
	if fallbackTeamID == "" {
		fallbackTeamID = h.scimDefaultTeam(ctx)
	}

	links, err := ws.ListTeamsForUser(ctx, user.ID)
	if err != nil {
		logger.Error("Active Directory sync: could not read teams of user %s: %v", user.Username, err)
		return true
	}

	// No AD team: use the default team, but never move someone who already has a team.
	if teamName == "" {
		if fallbackTeamID == "" || len(links) > 0 {
			return false
		}
		return h.adJoinFallbackTeam(ctx, ws, fallbackTeamID, user.ID)
	}

	var stale []string
	inTarget, manual := false, false
	for _, link := range links {
		team, terr := cs.GetTeam(ctx, link.TeamID)
		if terr != nil || team == nil {
			continue
		}
		switch {
		case strings.EqualFold(team.Name, teamName):
			inTarget = true
		case adIsADTeam(team) || team.ID == fallbackTeamID:
			stale = append(stale, team.ID)
		default:
			manual = true
		}
	}
	// An administrator put this user in another team by hand: that choice wins, and no team is
	// created just to stay empty.
	if manual && !inTarget {
		return false
	}

	failed := false
	var target *tables.TableTeam
	if inTarget && cfg.DefaultVirtualKeyID != "" && !counts.vkChecked[strings.ToLower(teamName)] {
		// The user is already where they belong, but the team may predate the default virtual key.
		if counts.vkChecked == nil {
			counts.vkChecked = map[string]bool{}
		}
		counts.vkChecked[strings.ToLower(teamName)] = true
		if _, _, syncErr := h.adEnsureTeam(ctx, cfg, teamName); syncErr != nil {
			logger.Error("Active Directory sync: default virtual key for team '%s' failed: %v", teamName, syncErr)
			failed = true
		}
	}
	if !inTarget {
		team, created, syncErr := h.adEnsureTeam(ctx, cfg, teamName)
		if created {
			counts.teamsCreated++
			counts.report.add(&counts.report.TeamsCreated, teamName)
			h.adAudit(ctx, "create", "team:"+teamName, "created by Active Directory sync")
		}
		if syncErr != nil {
			logger.Error("Active Directory sync: team setup failed for user %s: %v", user.Username, syncErr)
			failed = true
		}
		if team == nil {
			return failed
		}
		target = team
	}

	for _, teamID := range stale {
		if err := ws.RemoveTeamMember(ctx, teamID, user.ID); err != nil {
			logger.Warn("Active Directory sync: could not remove user %s from old team %s: %v", user.Username, teamID, err)
			failed = true
			continue
		}
		if refresher, ok := h.governanceManager.(interface{ RefreshUserTeams(context.Context, string) }); ok {
			refresher.RefreshUserTeams(ctx, user.ID)
		}
		if h.promptLifecycle != nil {
			if hookErr := h.promptLifecycle.OnTeamMemberRemoved(ctx, teamID, user.ID); hookErr != nil {
				logger.Error("Active Directory sync: Prompt Repository cleanup for old team %s failed: %v", teamID, hookErr)
				failed = true
			}
		}
		h.adAudit(ctx, "update", "user:"+user.Username, "removed from team "+teamID+" (no longer in it in Active Directory)")
	}

	if target != nil {
		if err := h.adAddTeamMember(ctx, target, user.ID); err != nil {
			logger.Error("Active Directory sync: team membership for user %s failed: %v", user.Username, err)
			failed = true
		}
	}
	return failed
}

// adJoinFallbackTeam adds the user to the configured default team.
func (h *WorkspaceHandler) adJoinFallbackTeam(ctx *fasthttp.RequestCtx, ws configstore.WorkspaceStore, teamID, userID string) bool {
	if err := ws.AddTeamMember(ctx, teamID, userID); err != nil {
		if errors.Is(err, configstore.ErrUserAlreadyInTeam) {
			return false
		}
		logger.Error("Active Directory sync: assign user %s to default team %s failed: %v", userID, teamID, err)
		return true
	}
	if refresher, ok := h.governanceManager.(interface{ RefreshUserTeams(context.Context, string) }); ok {
		refresher.RefreshUserTeams(ctx, userID)
	}
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnTeamMemberAdded(ctx, teamID, userID); err != nil {
			logger.Error("Active Directory sync: Prompt Repository sync for default team failed: %v", err)
			return true
		}
	}
	return false
}

// adEnsureTeam returns the team with this name, creating it (with the configured defaults) when it
// does not exist. created reports a brand new team; the error reports a failed Prompt Repository or
// virtual key step, in which case the team may still be usable.
func (h *WorkspaceHandler) adEnsureTeam(ctx *fasthttp.RequestCtx, cfg *ActiveDirectoryConfig, teamName string) (*tables.TableTeam, bool, error) {
	teamName = strings.TrimSpace(teamName)
	if teamName == "" || h.store == nil || h.store.ConfigStore == nil {
		return nil, false, nil
	}
	cs := h.store.ConfigStore

	var syncErr error
	team, _ := cs.GetTeamByName(ctx, teamName, "")
	if team != nil {
		// A team the sync made earlier may predate the default virtual key setting.
		if adIsADTeam(team) && cfg.DefaultVirtualKeyID != "" {
			if err := h.adAttachDefaultVirtualKey(ctx, cfg, team.ID); err != nil {
				syncErr = fmt.Errorf("attach default virtual key to team '%s': %w", teamName, err)
			}
		}
		return team, false, syncErr
	}

	now := time.Now().UTC()
	sourceID := "ad:" + strings.ToLower(teamName)
	team = &tables.TableTeam{
		ID:        uuid.NewString(),
		Name:      teamName,
		SourceID:  &sourceID,
		CreatedAt: now,
		UpdatedAt: now,
	}
	if cfg.DefaultBusinessUnitID != "" {
		id := cfg.DefaultBusinessUnitID
		team.BusinessUnitID = &id
	}
	if cfg.DefaultCustomerID != "" {
		id := cfg.DefaultCustomerID
		team.CustomerID = &id
	}
	if err := cs.CreateTeam(ctx, team); err != nil {
		logger.Warn("Active Directory sync: failed to create team '%s': %v", teamName, err)
		return nil, false, nil
	}
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnTeamCreated(ctx, team); err != nil {
			syncErr = fmt.Errorf("create Prompt Repository folder for team '%s': %w", teamName, err)
		}
	}
	if cfg.DefaultVirtualKeyID != "" {
		if err := h.adAttachDefaultVirtualKey(ctx, cfg, team.ID); err != nil {
			syncErr = errors.Join(syncErr, fmt.Errorf("attach default virtual key to team '%s': %w", teamName, err))
		}
	}
	logger.Info("Active Directory sync: created new team '%s' (id=%s) from AD group/department", teamName, team.ID)
	return team, true, syncErr
}

// adAttachDefaultVirtualKey links the configured virtual key to the team and reloads it in memory.
func (h *WorkspaceHandler) adAttachDefaultVirtualKey(ctx *fasthttp.RequestCtx, cfg *ActiveDirectoryConfig, teamID string) error {
	vkID := cfg.DefaultVirtualKeyID
	if vkID == "" {
		return nil
	}
	ws := h.scimWorkspaceStore()
	if ws == nil {
		return errors.New("workspace store is not available")
	}
	links, err := ws.ListVirtualKeyTeams(ctx, vkID)
	if err != nil {
		return err
	}
	ids := make([]string, 0, len(links)+1)
	for _, l := range links {
		if l.TeamID == teamID {
			return nil
		}
		ids = append(ids, l.TeamID)
	}
	ids = append(ids, teamID)
	if err := ws.SetVirtualKeyTeams(ctx, vkID, ids); err != nil {
		return err
	}
	if h.governanceManager != nil {
		_, _ = h.governanceManager.ReloadVirtualKey(ctx, vkID)
		_, _ = h.governanceManager.ReloadTeam(ctx, teamID)
	}
	return nil
}

// adAddTeamMember adds the user to the team. A refused membership (a user can only join one team) is
// logged but is not a setup failure; the error reports a failed Prompt Repository sync.
func (h *WorkspaceHandler) adAddTeamMember(ctx *fasthttp.RequestCtx, team *tables.TableTeam, userID string) error {
	ws := h.scimWorkspaceStore()
	if ws == nil || team == nil {
		return nil
	}

	if members, err := ws.ListTeamMembers(ctx, team.ID); err == nil {
		for _, m := range members {
			if m.UserID == userID {
				return nil
			}
		}
	}

	if err := ws.AddTeamMember(ctx, team.ID, userID); err != nil {
		logger.Warn("Active Directory sync: failed to add user %s to team '%s': %v", userID, team.Name, err)
		return nil
	}
	if refresher, ok := h.governanceManager.(interface{ RefreshUserTeams(context.Context, string) }); ok {
		refresher.RefreshUserTeams(ctx, userID)
	}
	var syncErr error
	if h.promptLifecycle != nil {
		if hookErr := h.promptLifecycle.OnTeamMemberAdded(ctx, team.ID, userID); hookErr != nil {
			syncErr = fmt.Errorf("sync Prompt Repository for team '%s': %w", team.Name, hookErr)
		}
	}
	logger.Info("Active Directory sync: added user %s to team '%s'", userID, team.Name)
	return syncErr
}

// adDeactivateMissing disables users the sync manages that are no longer returned by the directory
// (deleted, or disabled in AD, which the default filter excludes). It does nothing unless enabled.
func (h *WorkspaceHandler) adDeactivateMissing(ctx *fasthttp.RequestCtx, cfg *ActiveDirectoryConfig, seen map[string]bool, counts *adSyncCounts) {
	if !cfg.DeactivateRemoved {
		return
	}
	cs := h.store.ConfigStore
	if counts.discovered == 0 {
		msg := "Deactivation skipped: the directory returned no users, which usually means a wrong Base DN or filter."
		counts.report.add(&counts.report.Errors, msg)
		logger.Warn("Active Directory sync: %s", msg)
		return
	}

	users, err := cs.GetUsers(ctx)
	if err != nil {
		counts.report.add(&counts.report.Errors, "Deactivation skipped: could not read users: "+err.Error())
		return
	}
	var managed, candidates []*tables.TableUser
	for _, u := range users {
		if u == nil || !adIsADManaged(u) {
			continue
		}
		managed = append(managed, u)
		if seen[u.ID] || !u.IsApproved() {
			continue
		}
		if isBuiltinAdminIdentity(ctx, cs, u.Username, u.Email) {
			continue
		}
		candidates = append(candidates, u)
	}
	if len(candidates) == 0 {
		return
	}
	if len(managed) >= adDeactivateMinGuard && float64(len(candidates)) > adDeactivateMaxFraction*float64(len(managed)) {
		msg := fmt.Sprintf("Deactivation skipped: %d of %d directory users would be disabled. Check the Base DN and user filter, then sync again.", len(candidates), len(managed))
		counts.report.add(&counts.report.Errors, msg)
		logger.Warn("Active Directory sync: %s", msg)
		return
	}

	for _, u := range candidates {
		prev := *u
		u.StatusBeforeDisable = u.Status
		if u.StatusBeforeDisable == "" {
			u.StatusBeforeDisable = tables.UserStatusApproved
		}
		u.Status = tables.UserStatusDisabled
		u.UpdatedAt = time.Now().UTC()
		if err := h.scimPersistUserChange(ctx, &prev, u); err != nil {
			logger.Error("Active Directory sync: deactivating user %s failed: %v", u.Username, err)
			counts.report.add(&counts.report.Errors, fmt.Sprintf("%s: could not be deactivated: %v", u.Username, err))
			*u = prev
			counts.setupFailed++
			continue
		}
		if err := h.scimAfterUserChange(ctx, &prev, u); err != nil {
			logger.Error("Active Directory sync: cleanup after deactivating user %s failed: %v", u.Username, err)
			counts.report.add(&counts.report.Errors, fmt.Sprintf("%s: deactivated, cleanup failed: %v", u.Username, err))
			counts.setupFailed++
		}
		counts.deactivated++
		counts.report.add(&counts.report.Deactivated, u.Username)
		h.adAudit(ctx, "update", "user:"+u.Username, "deactivated: no longer in Active Directory")
	}
}

// ---------------------------------------------------------------------------------------------
// Sign-in with the domain password
// ---------------------------------------------------------------------------------------------

// adLoginVerdict is the outcome of checking a password against the directory.
type adLoginVerdict int

const (
	// adLoginLocal means the directory has no say: check the stored password as usual.
	adLoginLocal adLoginVerdict = iota
	// adLoginAccepted means the directory confirmed the password.
	adLoginAccepted
	// adLoginRejected means the directory refused it and local passwords are switched off for AD users.
	adLoginRejected
)

// adLoginAttempt verifies the password of a directory user by binding to Active Directory as that
// user. It only applies to users the sync manages, and only when "sign in with the domain password"
// is switched on.
func adLoginAttempt(ctx context.Context, store configstore.ConfigStore, user *tables.TableUser, password string) adLoginVerdict {
	if user == nil || store == nil || !adIsADManaged(user) {
		return adLoginLocal
	}
	ws, ok := configstore.AsWorkspaceStore(store)
	if !ok || ws == nil {
		return adLoginLocal
	}
	row, err := ws.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory)
	if err != nil || row == nil || row.Data == "" {
		return adLoginLocal
	}
	var cfg ActiveDirectoryConfig
	if json.Unmarshal([]byte(row.Data), &cfg) != nil {
		return adLoginLocal
	}
	cfg.applyDefaults()
	if !cfg.Enabled || !cfg.AuthViaAD {
		return adLoginLocal
	}

	// An empty password makes LDAP treat the bind as anonymous, which succeeds. Never allow that.
	if strings.TrimSpace(password) == "" {
		return adLoginRejected
	}

	if adBindAsUser(&cfg, user, password) {
		return adLoginAccepted
	}
	if cfg.DisableLocalPasswordForAD {
		return adLoginRejected
	}
	return adLoginLocal
}

// adBindAsUser finds the user's DN with the service account, then binds with the user's own password.
func adBindAsUser(cfg *ActiveDirectoryConfig, user *tables.TableUser, password string) bool {
	adName := strings.TrimSpace(user.ExternalID[len("ad:"):])
	if adName == "" {
		return false
	}
	conn, err := adConnect(cfg)
	if err != nil {
		logger.Warn("Active Directory sign-in: directory unreachable: %v", err)
		return false
	}
	defer conn.Close()

	req := ldap.NewSearchRequest(
		strings.TrimSpace(cfg.BaseDN),
		ldap.ScopeWholeSubtree, ldap.NeverDerefAliases, 2, 10, false,
		fmt.Sprintf("(&%s(%s=%s))", adWrapFilter(cfg.UserFilter), cfg.UsernameAttr, ldap.EscapeFilter(adName)),
		[]string{"dn"},
		nil,
	)
	sr, err := conn.Search(req)
	if err != nil && !ldap.IsErrorWithCode(err, ldap.LDAPResultSizeLimitExceeded) {
		logger.Warn("Active Directory sign-in: user lookup failed: %v", err)
		return false
	}
	// More than one match is ambiguous; refuse rather than bind as the wrong person.
	if sr == nil || len(sr.Entries) != 1 {
		return false
	}
	return conn.Bind(sr.Entries[0].DN, password) == nil
}

// adWrapFilter makes sure the configured filter is a single parenthesised expression.
func adWrapFilter(filter string) string {
	filter = strings.TrimSpace(filter)
	if filter == "" {
		return "(objectClass=*)"
	}
	if !strings.HasPrefix(filter, "(") {
		return "(" + filter + ")"
	}
	return filter
}

// ---------------------------------------------------------------------------------------------
// Scheduled sync
// ---------------------------------------------------------------------------------------------

var adAutoSyncOnce sync.Once

// startADAutoSync starts the background loop that runs the sync at the configured interval. It
// is cheap while the interval is off: one settings read per minute.
func (h *WorkspaceHandler) startADAutoSync() {
	if h == nil || h.store == nil || h.store.ConfigStore == nil {
		return
	}
	adAutoSyncOnce.Do(func() {
		go func() {
			ticker := time.NewTicker(time.Minute)
			defer ticker.Stop()
			for range ticker.C {
				h.adAutoSyncTick()
			}
		}()
	})
}

// newBackgroundRequestCtx returns a request context for work that no HTTP request started. The
// store helpers take a *fasthttp.RequestCtx; Init gives it a working Done channel.
func newBackgroundRequestCtx() *fasthttp.RequestCtx {
	ctx := &fasthttp.RequestCtx{}
	ctx.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("127.0.0.1"), Port: 0}, nil)
	return ctx
}

func (h *WorkspaceHandler) adAutoSyncTick() {
	defer func() {
		if r := recover(); r != nil && logger != nil {
			logger.Error("Active Directory scheduled sync panicked: %v", r)
		}
	}()
	ws := h.scimWorkspaceStore()
	if ws == nil {
		return
	}
	ctx := newBackgroundRequestCtx()
	row, err := ws.GetWorkspaceSetting(ctx, WorkspaceSettingActiveDirectory)
	if err != nil || row == nil || row.Data == "" {
		return
	}
	var cfg ActiveDirectoryConfig
	if json.Unmarshal([]byte(row.Data), &cfg) != nil {
		return
	}
	cfg.applyDefaults()
	if !adSyncDue(&cfg, time.Now()) {
		return
	}
	if _, err := h.runADSync(ctx, "scheduled"); err != nil && logger != nil {
		var syncErr *adSyncError
		if errors.As(err, &syncErr) && syncErr.status == fasthttp.StatusConflict {
			return
		}
		logger.Warn("Active Directory scheduled sync failed: %v", err)
	}
}

// adSyncDue reports whether the configured interval has passed since the last sync.
func adSyncDue(cfg *ActiveDirectoryConfig, now time.Time) bool {
	if !cfg.Enabled || cfg.SyncIntervalMinutes <= 0 {
		return false
	}
	if cfg.LastSyncAt == "" {
		return true
	}
	last, err := time.Parse(time.RFC3339, cfg.LastSyncAt)
	if err != nil {
		return true
	}
	return now.Sub(last) >= time.Duration(cfg.SyncIntervalMinutes)*time.Minute
}
