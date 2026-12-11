package handlers

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/go-ldap/ldap/v3"
	"gorm.io/gorm"
)

// ---- test doubles -------------------------------------------------------------------------

func (s *scimTestWorkspaceStore) CreateAuditLog(ctx context.Context, row *tables.TableAuditLog) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.audits = append(s.audits, row)
	return nil
}

func (s *scimTestWorkspaceStore) ListVirtualKeyTeams(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyTeam, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	var out []tables.TableVirtualKeyTeam
	for _, teamID := range s.vkTeams[virtualKeyID] {
		out = append(out, tables.TableVirtualKeyTeam{VirtualKeyID: virtualKeyID, TeamID: teamID})
	}
	return out, nil
}

func (s *scimTestWorkspaceStore) SetVirtualKeyTeams(ctx context.Context, virtualKeyID string, teamIDs []string, tx ...*gorm.DB) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.vkTeams == nil {
		s.vkTeams = make(map[string][]string)
	}
	s.vkTeams[virtualKeyID] = append([]string(nil), teamIDs...)
	return nil
}

// fakeADConn behaves like a directory server: a plain search stops at serverMax entries with
// "size limit exceeded" (what Active Directory does at 1000), a paged search returns everything.
type fakeADConn struct {
	mu          sync.Mutex
	entries     []*ldap.Entry
	serverMax   int
	passwords   map[string]string // DN -> password
	pagedCalls  int
	plainCalls  int
	boundAs     []string
	closed      bool
	lastFilters []string
}

func (f *fakeADConn) Search(req *ldap.SearchRequest) (*ldap.SearchResult, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.plainCalls++
	f.lastFilters = append(f.lastFilters, req.Filter)
	matches := f.entries
	// A lookup by account name (used for sign-in) narrows the result like a real filter would.
	if i := strings.Index(strings.ToLower(req.Filter), "(samaccountname="); i >= 0 {
		rest := req.Filter[i+len("(samaccountname="):]
		name := strings.ToLower(rest[:strings.Index(rest, ")")])
		matches = nil
		for _, e := range f.entries {
			if strings.EqualFold(e.GetAttributeValue("sAMAccountName"), name) {
				matches = append(matches, e)
			}
		}
	}
	limit := f.serverMax
	if req.SizeLimit > 0 && req.SizeLimit < limit {
		limit = req.SizeLimit
	}
	if len(matches) > limit {
		return &ldap.SearchResult{Entries: matches[:limit]}, ldap.NewError(ldap.LDAPResultSizeLimitExceeded, errors.New("size limit exceeded"))
	}
	return &ldap.SearchResult{Entries: matches}, nil
}

func (f *fakeADConn) SearchWithPaging(req *ldap.SearchRequest, size uint32) (*ldap.SearchResult, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.pagedCalls++
	return &ldap.SearchResult{Entries: f.entries}, nil
}

func (f *fakeADConn) Bind(dn, password string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.boundAs = append(f.boundAs, dn)
	if want, ok := f.passwords[dn]; ok && want == password {
		return nil
	}
	return ldap.NewError(ldap.LDAPResultInvalidCredentials, errors.New("invalid credentials"))
}

func (f *fakeADConn) Close() error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.closed = true
	return nil
}

// useFakeDirectory makes every directory connection in the test go to conn.
func useFakeDirectory(t *testing.T, conn *fakeADConn) {
	t.Helper()
	prev := adConnect
	adConnect = func(cfg *ActiveDirectoryConfig) (adLDAPConn, error) { return conn, nil }
	t.Cleanup(func() { adConnect = prev })
}

func adEntryFull(username, department string, groups ...string) *ldap.Entry {
	attrs := map[string][]string{
		"sAMAccountName": {username},
		"mail":           {username + "@example.com"},
	}
	if department != "" {
		attrs["department"] = []string{department}
	}
	for _, g := range groups {
		attrs["memberOf"] = append(attrs["memberOf"], "CN="+g+",OU=Groups,DC=company,DC=local")
	}
	return ldap.NewEntry("CN="+username+",OU=Staff,DC=company,DC=local", attrs)
}

func teamNamesOf(t *testing.T, store *scimTestWorkspaceStore, userID string) []string {
	t.Helper()
	links, err := store.ListTeamsForUser(context.Background(), userID)
	if err != nil {
		t.Fatalf("list teams: %v", err)
	}
	var names []string
	for _, l := range links {
		team, err := store.GetTeam(context.Background(), l.TeamID)
		if err != nil || team == nil {
			t.Fatalf("team %s missing", l.TeamID)
		}
		names = append(names, team.Name)
	}
	return names
}

func mustUser(t *testing.T, store *scimTestWorkspaceStore, username string) *tables.TableUser {
	t.Helper()
	u, err := store.GetUserByUsername(context.Background(), username)
	if err != nil || u == nil {
		t.Fatalf("user %s not found: %v", username, err)
	}
	return u
}

func teamCount(store *scimTestWorkspaceStore) int {
	teams, _ := store.GetTeams(context.Background(), "")
	return len(teams)
}

// ---- paging and size limits ----------------------------------------------------------------

func TestADSearchSample_SizeLimitIsNotAnError(t *testing.T) {
	conn := &fakeADConn{serverMax: 1000}
	for i := 0; i < 12; i++ {
		conn.entries = append(conn.entries, adEntry(fmt.Sprintf("user%02d", i), ""))
	}
	cfg := adSyncTestConfig()

	entries, err := adSearchSample(conn, cfg, 5)
	if err != nil {
		t.Fatalf("a directory with more users than the sample must not fail Test Connection: %v", err)
	}
	if len(entries) != 5 {
		t.Fatalf("expected a sample of 5 users, got %d", len(entries))
	}
}

func TestADSearchSample_RealErrorsStillFail(t *testing.T) {
	conn := &errorADConn{err: ldap.NewError(ldap.LDAPResultInsufficientAccessRights, errors.New("access denied"))}
	if _, err := adSearchSample(conn, adSyncTestConfig(), 5); err == nil {
		t.Fatalf("an access error must still be reported")
	}
}

type errorADConn struct{ err error }

func (e *errorADConn) Search(*ldap.SearchRequest) (*ldap.SearchResult, error) { return nil, e.err }
func (e *errorADConn) SearchWithPaging(*ldap.SearchRequest, uint32) (*ldap.SearchResult, error) {
	return nil, e.err
}
func (e *errorADConn) Bind(string, string) error { return e.err }
func (e *errorADConn) Close() error              { return nil }

func TestADSearchAllUsers_PagesPastServerLimit(t *testing.T) {
	conn := &fakeADConn{serverMax: 1000}
	for i := 0; i < 1500; i++ {
		conn.entries = append(conn.entries, adEntry(fmt.Sprintf("user%04d", i), ""))
	}
	cfg := adSyncTestConfig()

	entries, err := adSearchAllUsers(conn, cfg)
	if err != nil {
		t.Fatalf("paged search failed: %v", err)
	}
	if len(entries) != 1500 {
		t.Fatalf("expected all 1500 users, got %d", len(entries))
	}
	if conn.pagedCalls != 1 || conn.plainCalls != 0 {
		t.Fatalf("sync must use a paged search, got paged=%d plain=%d", conn.pagedCalls, conn.plainCalls)
	}
}

func TestADSearchAllUsers_ErrorAbortsWithNoPartialList(t *testing.T) {
	conn := &errorADConn{err: errors.New("connection reset")}
	entries, err := adSearchAllUsers(conn, adSyncTestConfig())
	if err == nil || entries != nil {
		t.Fatalf("a failed search must return no users, got %v / %v", entries, err)
	}
}

func TestRunADSync_EndToEndWithMoreUsersThanThePageLimit(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	conn := &fakeADConn{serverMax: 1000}
	for i := 0; i < 1100; i++ {
		conn.entries = append(conn.entries, adEntryFull(fmt.Sprintf("emp%04d", i), "Engineering"))
	}
	useFakeDirectory(t, conn)
	saveADConfig(t, store, func(c *ActiveDirectoryConfig) { c.Enabled = true; c.BaseDN = "DC=company,DC=local" })

	counts, err := handler.runADSync(newTestCtx(), "manual")
	if err != nil {
		t.Fatalf("sync failed: %v", err)
	}
	if counts.discovered != 1100 || counts.created != 1100 {
		t.Fatalf("expected 1100 users created, got %+v", counts)
	}
	if teamCount(store) != 1 {
		t.Fatalf("1100 users in one department need exactly one team, got %d", teamCount(store))
	}
	if !conn.closed {
		t.Errorf("the directory connection must be closed")
	}

	cfg := loadADConfig(t, store)
	if cfg.LastSyncStatus != "success" || cfg.DiscoveredUsersCount != 1100 || cfg.LastSyncTrigger != "manual" {
		t.Fatalf("unexpected stored result: %+v", cfg)
	}
	if cfg.LastSyncReport == nil || len(cfg.LastSyncReport.Created) != adReportCap {
		t.Fatalf("report must list created users, capped at %d: %+v", adReportCap, cfg.LastSyncReport)
	}
}

func TestRunADSync_RejectsAConcurrentRun(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	useFakeDirectory(t, &fakeADConn{serverMax: 1000})
	saveADConfig(t, store, func(c *ActiveDirectoryConfig) { c.Enabled = true; c.BaseDN = "DC=company,DC=local" })

	adSyncRunning.Store(true)
	defer adSyncRunning.Store(false)
	_, err := handler.runADSync(newTestCtx(), "manual")
	var syncErr *adSyncError
	if !errors.As(err, &syncErr) || syncErr.status != 409 {
		t.Fatalf("expected a 409 conflict, got %v", err)
	}
}

func TestRunADSync_FailedSearchRecordsFailureAndDeactivatesNobody(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	if err := store.CreateUser(context.Background(), &tables.TableUser{ID: "u1", Username: "keep", Status: tables.UserStatusApproved, ExternalID: "ad:keep"}); err != nil {
		t.Fatal(err)
	}
	prev := adConnect
	adConnect = func(*ActiveDirectoryConfig) (adLDAPConn, error) {
		return &errorADConn{err: errors.New("server went away")}, nil
	}
	defer func() { adConnect = prev }()
	saveADConfig(t, store, func(c *ActiveDirectoryConfig) {
		c.Enabled = true
		c.BaseDN = "DC=company,DC=local"
		c.DeactivateRemoved = true
	})

	if _, err := handler.runADSync(newTestCtx(), "scheduled"); err == nil {
		t.Fatalf("expected the failed search to be returned")
	}
	if u := mustUser(t, store, "keep"); u.Status != tables.UserStatusApproved {
		t.Fatalf("a failed search must not deactivate anyone, status=%q", u.Status)
	}
	cfg := loadADConfig(t, store)
	if cfg.LastSyncStatus != "failed" || cfg.LastSyncTrigger != "scheduled" {
		t.Fatalf("failure must be recorded: %+v", cfg)
	}
}

// ---- licence limit -------------------------------------------------------------------------

func TestADSync_QuotaReachedStillPlacesExistingUsers(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	if err := store.CreateUser(context.Background(), &tables.TableUser{ID: "late-id", Username: "late", Email: "late@example.com", Status: tables.UserStatusApproved}); err != nil {
		t.Fatal(err)
	}
	quotaCacheMu.Lock()
	cachedQuotaData = logstore.ProductUserUsage{Limited: true, Used: 5, Max: 5}
	cachedQuotaAt = time.Now()
	quotaCacheMu.Unlock()

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{
		adEntryFull("brandnew", "Sales"),
		adEntryFull("late", "Sales"), // comes after the user the limit stops
	})

	if !counts.quotaReached || counts.created != 0 {
		t.Fatalf("the new user must be refused: %+v", counts)
	}
	if got := teamNamesOf(t, store, "late-id"); len(got) != 1 || got[0] != "Sales" {
		t.Fatalf("an existing user after the limit must still get a team, got %v", got)
	}
	if u, _ := store.GetUserByUsername(context.Background(), "brandnew"); u != nil {
		t.Fatalf("the user over the limit must not be created")
	}
}

// ---- existing users ------------------------------------------------------------------------

func TestADSync_LinksExistingUserAndUpdatesEmail(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	if err := store.CreateUser(context.Background(), &tables.TableUser{ID: "u1", Username: "erin", Email: "old@example.com", Status: tables.UserStatusApproved}); err != nil {
		t.Fatal(err)
	}

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("erin", "")})

	if counts.existing != 1 || counts.updated != 1 {
		t.Fatalf("unexpected counts: %+v", counts)
	}
	u := mustUser(t, store, "erin")
	if u.ExternalID != "ad:erin" {
		t.Errorf("user must be linked to the directory, external id=%q", u.ExternalID)
	}
	if u.Email != "erin@example.com" {
		t.Errorf("email must follow the directory, got %q", u.Email)
	}
}

func TestADSync_DoesNotTakeOverAnotherUsersEmail(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	ctx := context.Background()
	_ = store.CreateUser(ctx, &tables.TableUser{ID: "u1", Username: "frank", Email: "old@example.com", Status: tables.UserStatusApproved})
	_ = store.CreateUser(ctx, &tables.TableUser{ID: "u2", Username: "someone", Email: "frank@example.com", Status: tables.UserStatusApproved})

	handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("frank", "")})

	if u := mustUser(t, store, "frank"); u.Email != "old@example.com" {
		t.Fatalf("an email owned by another user must not be taken, got %q", u.Email)
	}
}

func TestADSync_KeepsSCIMExternalID(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	_ = store.CreateUser(context.Background(), &tables.TableUser{ID: "u1", Username: "gina", Email: "gina@example.com", ExternalID: "entra-123", Status: tables.UserStatusApproved})

	handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("gina", "")})

	if u := mustUser(t, store, "gina"); u.ExternalID != "entra-123" {
		t.Fatalf("an external id from another provider must be kept, got %q", u.ExternalID)
	}
}

func TestADSync_SkipsBuiltinAdmin(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("admin", "Engineering"), adEntryFull("hank", "")})

	if counts.skipped != 1 || counts.created != 1 {
		t.Fatalf("the built-in admin name must be skipped, got %+v", counts)
	}
	if u, _ := store.GetUserByUsername(context.Background(), "admin"); u != nil {
		t.Fatalf("no user named admin may be created from the directory")
	}
	if teamCount(store) != 0 {
		t.Fatalf("a skipped account must not cause a team to be created")
	}
}

func TestADSync_NewUsernameCollisionGetsUniqueName(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	// "ivy" exists with a different email, so the directory user is matched by name and linked, not duplicated.
	_ = store.CreateUser(context.Background(), &tables.TableUser{ID: "u1", Username: "Ivy", Email: "ivy.other@example.com", Status: tables.UserStatusApproved})

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("ivy", "")})
	if counts.created+counts.existing != 1 {
		t.Fatalf("exactly one user must result, got %+v", counts)
	}
	users, _ := store.GetUsers(context.Background())
	if len(users) != 1 {
		t.Fatalf("no duplicate account may be created, got %d users", len(users))
	}
}

// ---- teams ---------------------------------------------------------------------------------

func TestADPickTeam_IsDeterministicAndSingle(t *testing.T) {
	entry := adEntryFull("kate", "", "Zeta", "alpha", "Domain Users", "Beta")
	cfg := adSyncTestConfig()
	for i := 0; i < 5; i++ {
		if got := adPickTeam(cfg, entry); got != "alpha" {
			t.Fatalf("groups must be sorted, expected alpha, got %q", got)
		}
	}
	if got := adPickTeam(cfg, adEntryFull("kate", "Finance", "Zeta")); got != "Finance" {
		t.Errorf("auto mode prefers the department, got %q", got)
	}

	cfg.TeamSource = adTeamSourceDepartment
	if got := adPickTeam(cfg, adEntryFull("kate", "", "Zeta")); got != "" {
		t.Errorf("department mode ignores groups, got %q", got)
	}

	cfg.TeamSource = adTeamSourceGroup
	if got := adPickTeam(cfg, adEntryFull("kate", "Finance", "Zeta", "Raksha-Data")); got != "Raksha-Data" && got != "Zeta" {
		t.Errorf("group mode must pick a group, got %q", got)
	}

	cfg.TeamGroupPrefix = "raksha-"
	if got := adPickTeam(cfg, adEntryFull("kate", "Finance", "Zeta", "Raksha-Data")); got != "Raksha-Data" {
		t.Errorf("only groups with the prefix may become teams, got %q", got)
	}
	if got := adPickTeam(cfg, adEntryFull("kate", "Finance", "Zeta")); got != "" {
		t.Errorf("no group matches the prefix, got %q", got)
	}
}

func TestADSync_OneTeamPerUserAndNoOrphanTeams(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{
		adEntryFull("lena", "Engineering", "Platform", "Oncall", "Security"),
	})

	if counts.teamsCreated != 1 || teamCount(store) != 1 {
		t.Fatalf("a department plus three groups must create one team, got %+v with %d teams", counts, teamCount(store))
	}
	if got := teamNamesOf(t, store, mustUser(t, store, "lena").ID); len(got) != 1 || got[0] != "Engineering" {
		t.Fatalf("user must be in the department team only, got %v", got)
	}
}

func TestADSync_MovesUserWhenTheirTeamChangesInDirectory(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("mia", "Sales")})
	userID := mustUser(t, store, "mia").ID

	handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("mia", "Support")})

	got := teamNamesOf(t, store, userID)
	if len(got) != 1 || got[0] != "Support" {
		t.Fatalf("user must have moved to Support, got %v", got)
	}
}

func TestADSync_KeepsAManuallyAssignedTeam(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	ctx := context.Background()
	_ = store.CreateUser(ctx, &tables.TableUser{ID: "u1", Username: "noah", Email: "noah@example.com", Status: tables.UserStatusApproved})
	manual := &tables.TableTeam{ID: "manual-team", Name: "Hand Picked", CreatedAt: time.Now(), UpdatedAt: time.Now()}
	_ = store.CreateTeam(ctx, manual)
	_ = store.AddTeamMember(ctx, manual.ID, "u1")

	handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("noah", "Engineering")})

	if got := teamNamesOf(t, store, "u1"); len(got) != 1 || got[0] != "Hand Picked" {
		t.Fatalf("a team an admin chose must be kept, got %v", got)
	}
	if teamCount(store) != 1 {
		t.Fatalf("no empty AD team may be created for a user who stays in a manual team, got %d teams", teamCount(store))
	}
}

func TestADSync_DefaultTeamForUsersWithoutADTeam(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	_ = store.CreateTeam(context.Background(), &tables.TableTeam{ID: "default-team", Name: "Everyone", CreatedAt: time.Now(), UpdatedAt: time.Now()})
	cfg := adSyncTestConfig()
	cfg.DefaultTeamID = "default-team"

	handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{adEntryFull("olga", "")})

	if got := teamNamesOf(t, store, mustUser(t, store, "olga").ID); len(got) != 1 || got[0] != "Everyone" {
		t.Fatalf("user without an AD team must join the default team, got %v", got)
	}
}

func TestADSync_NewTeamGetsDefaultsAndVirtualKey(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	cfg := adSyncTestConfig()
	cfg.DefaultVirtualKeyID = "vk-default"
	cfg.DefaultBusinessUnitID = "bu-1"
	cfg.DefaultCustomerID = "cust-1"

	handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{adEntryFull("pia", "Research"), adEntryFull("quinn", "Research")})

	teams, _ := store.GetTeams(context.Background(), "")
	if len(teams) != 1 {
		t.Fatalf("expected one team, got %d", len(teams))
	}
	team := teams[0]
	if team.BusinessUnitID == nil || *team.BusinessUnitID != "bu-1" || team.CustomerID == nil || *team.CustomerID != "cust-1" {
		t.Fatalf("team must carry the default business unit and customer: %+v", team)
	}
	linked := store.vkTeams["vk-default"]
	if len(linked) != 1 || linked[0] != team.ID {
		t.Fatalf("the default virtual key must be linked once to the new team, got %v", linked)
	}
}

func TestADSync_DefaultVirtualKeyIsAttachedToTeamsFromEarlierSyncs(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("ruth", "Legal")})
	cfg := adSyncTestConfig()
	cfg.DefaultVirtualKeyID = "vk-late"

	handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{adEntryFull("ruth", "Legal")})

	if len(store.vkTeams["vk-late"]) != 1 {
		t.Fatalf("a key configured later must reach existing AD teams, got %v", store.vkTeams)
	}
}

// ---- defaults for new users ----------------------------------------------------------------

func TestADSync_NewUserGetsDefaultsAndBudget(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	cfg := adSyncTestConfig()
	cfg.DefaultBudget = 25
	cfg.DefaultRateLimit = 60
	cfg.DefaultAllowedSections = "prompt-repository,observability"

	handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{adEntryFull("sam", "")})

	u := mustUser(t, store, "sam")
	if u.AllowedSections != "prompt-repository,observability" {
		t.Errorf("allowed sections: %q", u.AllowedSections)
	}
	if u.BudgetID == nil || *u.BudgetID == "" || u.RateLimitID == nil || *u.RateLimitID == "" {
		t.Fatalf("default budget and rate limit must be materialised as live rows: %+v", u)
	}
	// The in-memory config store stubs budget rows, so only the link from the user is checked here.
	if u.Budget != 25 || u.RateLimit != 60 {
		t.Fatalf("defaults not applied: budget %v, rate limit %v", u.Budget, u.RateLimit)
	}
}

func TestADSync_RoleMapping(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	cfg := adSyncTestConfig()
	cfg.RoleMappings = []ADRoleMapping{{Group: "Raksha-Analysts", Role: "analyst"}, {Group: "Domain Admins", Role: "admin"}}

	handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{
		adEntryFull("tara", "", "Raksha-Analysts"),
		adEntryFull("uma", ""),
		adEntryFull("vic", "", "Domain Admins"),
	})

	if r := mustUser(t, store, "tara").Role; r != "analyst" {
		t.Errorf("mapped group must give its role, got %q", r)
	}
	if r := mustUser(t, store, "uma").Role; r != "user" {
		t.Errorf("an unmapped user keeps the default role, got %q", r)
	}
	if r := mustUser(t, store, "vic").Role; r != "admin" {
		t.Errorf("an explicit admin mapping is honoured, got %q", r)
	}
}

func TestADSync_NobodyBecomesAdminWithoutAMapping(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)

	handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("wes", "", "Domain Admins", "Enterprise Admins")})

	if r := mustUser(t, store, "wes").Role; r != "user" {
		t.Fatalf("membership of Domain Admins alone must not grant admin, got %q", r)
	}
}

func TestADSync_RoleMappingUpdatesExistingADUserOnly(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	ctx := context.Background()
	_ = store.CreateUser(ctx, &tables.TableUser{ID: "u1", Username: "xena", Email: "xena@example.com", Role: "user", Status: tables.UserStatusApproved, ExternalID: "ad:xena"})
	_ = store.CreateUser(ctx, &tables.TableUser{ID: "u2", Username: "yuri", Email: "yuri@example.com", Role: "user", Status: tables.UserStatusApproved, ExternalID: "entra-9"})
	cfg := adSyncTestConfig()
	cfg.RoleMappings = []ADRoleMapping{{Group: "Analysts", Role: "analyst"}}

	handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{adEntryFull("xena", "", "Analysts"), adEntryFull("yuri", "", "Analysts")})

	if r := mustUser(t, store, "xena").Role; r != "analyst" {
		t.Errorf("AD user role must follow the mapping, got %q", r)
	}
	if r := mustUser(t, store, "yuri").Role; r != "user" {
		t.Errorf("a user managed by another provider must keep their role, got %q", r)
	}
}

// ---- deactivation --------------------------------------------------------------------------

func seedADUsers(t *testing.T, store *scimTestWorkspaceStore, names ...string) {
	t.Helper()
	for i, n := range names {
		err := store.CreateUser(context.Background(), &tables.TableUser{
			ID: fmt.Sprintf("seed-%d", i), Username: n, Email: n + "@example.com",
			Status: tables.UserStatusApproved, ExternalID: "ad:" + n,
		})
		if err != nil {
			t.Fatal(err)
		}
	}
}

func TestADSync_DeactivatesUsersRemovedFromDirectory(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	seedADUsers(t, store, "a1", "a2", "a3", "a4", "a5", "a6")
	_ = store.CreateUser(context.Background(), &tables.TableUser{ID: "manual", Username: "manual-user", Status: tables.UserStatusApproved})
	cfg := adSyncTestConfig()
	cfg.DeactivateRemoved = true

	counts := handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{
		adEntryFull("a1", ""), adEntryFull("a2", ""), adEntryFull("a3", ""), adEntryFull("a4", ""), adEntryFull("a5", ""),
	})

	if counts.deactivated != 1 {
		t.Fatalf("expected one deactivation, got %+v", counts)
	}
	gone := mustUser(t, store, "a6")
	if gone.Status != tables.UserStatusDisabled || gone.StatusBeforeDisable != tables.UserStatusApproved {
		t.Fatalf("removed user must be disabled and remember the old status: %+v", gone)
	}
	if mustUser(t, store, "a1").Status != tables.UserStatusApproved {
		t.Fatalf("users still in the directory stay active")
	}
	if mustUser(t, store, "manual-user").Status != tables.UserStatusApproved {
		t.Fatalf("users not managed by the directory must never be touched")
	}
}

func TestADSync_DeactivationIsOffByDefault(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	seedADUsers(t, store, "b1", "b2", "b3", "b4", "b5", "b6")

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("b1", ""), adEntryFull("b2", ""), adEntryFull("b3", ""), adEntryFull("b4", ""), adEntryFull("b5", "")})

	if counts.deactivated != 0 || mustUser(t, store, "b6").Status != tables.UserStatusApproved {
		t.Fatalf("nobody may be deactivated unless the setting is on: %+v", counts)
	}
}

func TestADSync_RefusesMassDeactivation(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	seedADUsers(t, store, "c1", "c2", "c3", "c4", "c5", "c6")
	cfg := adSyncTestConfig()
	cfg.DeactivateRemoved = true

	// A wrong Base DN or filter returns almost nobody; that must not lock out the company.
	counts := handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{adEntryFull("c1", "")})

	if counts.deactivated != 0 {
		t.Fatalf("5 of 6 users would be disabled; the guard must stop it: %+v", counts)
	}
	if len(counts.report.Errors) == 0 || !strings.Contains(counts.report.Errors[0], "Deactivation skipped") {
		t.Fatalf("the refusal must be reported: %+v", counts.report)
	}
	if mustUser(t, store, "c2").Status != tables.UserStatusApproved {
		t.Fatalf("users must stay active")
	}
}

func TestADSync_EmptyDirectoryDeactivatesNobody(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	seedADUsers(t, store, "d1", "d2")
	cfg := adSyncTestConfig()
	cfg.DeactivateRemoved = true

	counts := handler.adSyncEntries(newTestCtx(), cfg, nil)

	if counts.deactivated != 0 || mustUser(t, store, "d1").Status != tables.UserStatusApproved {
		t.Fatalf("an empty result must never deactivate users: %+v", counts)
	}
}

func TestADSync_DoesNotDeactivateBuiltinAdmin(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	seedADUsers(t, store, "e1", "e2", "e3", "e4", "e5", "e6")
	_ = store.CreateUser(context.Background(), &tables.TableUser{ID: "adm", Username: "admin", Status: tables.UserStatusApproved, ExternalID: "ad:admin"})
	cfg := adSyncTestConfig()
	cfg.DeactivateRemoved = true

	handler.adSyncEntries(newTestCtx(), cfg, []*ldap.Entry{adEntryFull("e1", ""), adEntryFull("e2", ""), adEntryFull("e3", ""), adEntryFull("e4", ""), adEntryFull("e5", ""), adEntryFull("e6", "")})

	if mustUser(t, store, "admin").Status != tables.UserStatusApproved {
		t.Fatalf("the built-in admin must never be deactivated")
	}
}

// ---- report and audit ----------------------------------------------------------------------

func TestADSync_ReportAndAuditListWhatHappened(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntryFull("fay", "Design"), adEntryFull("gus", "Design")})

	if len(counts.report.Created) != 2 || len(counts.report.TeamsCreated) != 1 {
		t.Fatalf("report incomplete: %+v", counts.report)
	}
	var created, teams int
	for _, a := range store.audits {
		if a.Initiator != "ad:sync" {
			t.Errorf("audit rows from the sync must say so, got %q", a.Initiator)
		}
		if strings.HasPrefix(a.Target, "user:") {
			created++
		}
		if strings.HasPrefix(a.Target, "team:") {
			teams++
		}
	}
	if created != 2 || teams != 1 {
		t.Fatalf("expected 2 user and 1 team audit events, got %d and %d", created, teams)
	}
}

func TestADSyncReport_IsCapped(t *testing.T) {
	var r ADSyncReport
	for i := 0; i < adReportCap+20; i++ {
		r.add(&r.Created, fmt.Sprintf("u%d", i))
	}
	if len(r.Created) != adReportCap {
		t.Fatalf("report must be capped at %d, got %d", adReportCap, len(r.Created))
	}
}

// ---- config --------------------------------------------------------------------------------

func TestADConfigDefaults(t *testing.T) {
	cfg := ActiveDirectoryConfig{SyncIntervalMinutes: 1, TeamSource: "nonsense", DefaultBudget: -3,
		RoleMappings: []ADRoleMapping{{Group: " ", Role: "admin"}, {Group: "G", Role: ""}, {Group: " Ops ", Role: " user "}}}
	cfg.applyDefaults()

	if cfg.SyncIntervalMinutes != adMinSyncIntervalMinutes {
		t.Errorf("interval below the minimum must be raised, got %d", cfg.SyncIntervalMinutes)
	}
	if cfg.TeamSource != adTeamSourceAuto || cfg.DefaultBudget != 0 {
		t.Errorf("invalid values must be corrected: %+v", cfg)
	}
	if len(cfg.RoleMappings) != 1 || cfg.RoleMappings[0].Group != "Ops" || cfg.RoleMappings[0].Role != "user" {
		t.Errorf("blank mappings must be dropped and the rest trimmed: %+v", cfg.RoleMappings)
	}
	off := ActiveDirectoryConfig{SyncIntervalMinutes: 0}
	off.applyDefaults()
	if off.SyncIntervalMinutes != 0 {
		t.Errorf("0 means manual only")
	}
}

func TestADSyncDue(t *testing.T) {
	now := time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC)
	cases := []struct {
		name string
		cfg  ActiveDirectoryConfig
		want bool
	}{
		{"disabled", ActiveDirectoryConfig{Enabled: false, SyncIntervalMinutes: 15}, false},
		{"interval off", ActiveDirectoryConfig{Enabled: true}, false},
		{"never synced", ActiveDirectoryConfig{Enabled: true, SyncIntervalMinutes: 15}, true},
		{"too soon", ActiveDirectoryConfig{Enabled: true, SyncIntervalMinutes: 15, LastSyncAt: now.Add(-5 * time.Minute).Format(time.RFC3339)}, false},
		{"due", ActiveDirectoryConfig{Enabled: true, SyncIntervalMinutes: 15, LastSyncAt: now.Add(-16 * time.Minute).Format(time.RFC3339)}, true},
		{"bad timestamp", ActiveDirectoryConfig{Enabled: true, SyncIntervalMinutes: 15, LastSyncAt: "garbage"}, true},
	}
	for _, tc := range cases {
		cfg := tc.cfg
		if got := adSyncDue(&cfg, now); got != tc.want {
			t.Errorf("%s: got %v want %v", tc.name, got, tc.want)
		}
	}
}

func TestADAutoSyncTick_RunsOnlyWhenDue(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	conn := &fakeADConn{serverMax: 1000, entries: []*ldap.Entry{adEntryFull("hal", "Ops")}}
	useFakeDirectory(t, conn)
	saveADConfig(t, store, func(c *ActiveDirectoryConfig) {
		c.Enabled = true
		c.BaseDN = "DC=company,DC=local"
		c.SyncIntervalMinutes = 15
	})

	handler.adAutoSyncTick()
	if mustUser(t, store, "hal") == nil {
		t.Fatalf("a due scheduled sync must run")
	}
	cfg := loadADConfig(t, store)
	if cfg.LastSyncTrigger != "scheduled" || cfg.LastSyncStatus != "success" {
		t.Fatalf("scheduled run must be recorded: %+v", cfg)
	}

	conn.pagedCalls = 0
	handler.adAutoSyncTick() // just ran, so it is not due again
	if conn.pagedCalls != 0 {
		t.Fatalf("the interval has not passed; no second sync may start")
	}
}

func TestRecordADSyncResult_DoesNotOverwriteSettingsSavedDuringSync(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	saveADConfig(t, store, func(c *ActiveDirectoryConfig) { c.Enabled = true; c.SyncIntervalMinutes = 60 })

	handler.recordADSyncResult(newTestCtx(), "success", "done", "manual", &adSyncCounts{discovered: 3, created: 2})

	cfg := loadADConfig(t, store)
	if cfg.SyncIntervalMinutes != 60 || !cfg.Enabled {
		t.Fatalf("settings must survive recording a result: %+v", cfg)
	}
	if cfg.LastSyncStatus != "success" || cfg.LastSyncCount != 2 || cfg.DiscoveredUsersCount != 3 {
		t.Fatalf("result not stored: %+v", cfg)
	}
}

// ---- sign-in with the domain password ------------------------------------------------------

func loginFixture(t *testing.T, mutate func(*ActiveDirectoryConfig)) (*scimTestWorkspaceStore, *fakeADConn, *tables.TableUser) {
	t.Helper()
	_, store := adSyncTestHandler(t, nil)
	conn := &fakeADConn{
		serverMax: 1000,
		entries:   []*ldap.Entry{adEntryFull("zoe", "Ops")},
		passwords: map[string]string{"CN=zoe,OU=Staff,DC=company,DC=local": "Domain#Pass1"},
	}
	useFakeDirectory(t, conn)
	saveADConfig(t, store, func(c *ActiveDirectoryConfig) {
		c.Enabled = true
		c.BaseDN = "DC=company,DC=local"
		c.AuthViaAD = true
		if mutate != nil {
			mutate(c)
		}
	})
	user := &tables.TableUser{ID: "zoe-id", Username: "zoe", Email: "zoe@example.com", ExternalID: "ad:zoe", Status: tables.UserStatusApproved}
	return store, conn, user
}

func TestADLogin_AcceptsTheDomainPassword(t *testing.T) {
	store, conn, user := loginFixture(t, nil)
	if got := adLoginAttempt(context.Background(), store, user, "Domain#Pass1"); got != adLoginAccepted {
		t.Fatalf("correct domain password must be accepted, got %v", got)
	}
	if len(conn.boundAs) != 1 || conn.boundAs[0] != "CN=zoe,OU=Staff,DC=company,DC=local" {
		t.Fatalf("must bind as the user's own DN, got %v", conn.boundAs)
	}
}

func TestADLogin_WrongPasswordFallsBackToLocalByDefault(t *testing.T) {
	store, _, user := loginFixture(t, nil)
	if got := adLoginAttempt(context.Background(), store, user, "wrong"); got != adLoginLocal {
		t.Fatalf("with local passwords allowed the stored password is checked next, got %v", got)
	}
}

func TestADLogin_WrongPasswordRejectedWhenLocalPasswordsAreOff(t *testing.T) {
	store, _, user := loginFixture(t, func(c *ActiveDirectoryConfig) { c.DisableLocalPasswordForAD = true })
	if got := adLoginAttempt(context.Background(), store, user, "wrong"); got != adLoginRejected {
		t.Fatalf("got %v", got)
	}
}

func TestADLogin_EmptyPasswordIsNeverAnAnonymousBind(t *testing.T) {
	store, conn, user := loginFixture(t, nil)
	if got := adLoginAttempt(context.Background(), store, user, ""); got != adLoginRejected {
		t.Fatalf("an empty password must be rejected, got %v", got)
	}
	if len(conn.boundAs) != 0 {
		t.Fatalf("no bind may be attempted with an empty password")
	}
}

func TestADLogin_OnlyAppliesToDirectoryUsersWhenEnabled(t *testing.T) {
	store, conn, user := loginFixture(t, nil)
	local := *user
	local.ExternalID = ""
	if got := adLoginAttempt(context.Background(), store, &local, "Domain#Pass1"); got != adLoginLocal {
		t.Fatalf("a local account is never checked against the directory, got %v", got)
	}
	scim := *user
	scim.ExternalID = "entra-1"
	if got := adLoginAttempt(context.Background(), store, &scim, "Domain#Pass1"); got != adLoginLocal {
		t.Fatalf("an account from another provider is not checked against AD, got %v", got)
	}
	if conn.plainCalls != 0 {
		t.Fatalf("the directory must not even be contacted for those accounts")
	}

	store2, _, user2 := loginFixture(t, func(c *ActiveDirectoryConfig) { c.AuthViaAD = false })
	if got := adLoginAttempt(context.Background(), store2, user2, "Domain#Pass1"); got != adLoginLocal {
		t.Fatalf("switched off means the old behaviour, got %v", got)
	}
}

func TestADLogin_AmbiguousLookupIsRefused(t *testing.T) {
	store, conn, user := loginFixture(t, nil)
	conn.entries = append(conn.entries, adEntryFull("zoe", "Other"))
	if got := adLoginAttempt(context.Background(), store, user, "Domain#Pass1"); got == adLoginAccepted {
		t.Fatalf("two directory entries for one name must never be accepted")
	}
}

func TestADLogin_DirectoryDownFallsBackToLocal(t *testing.T) {
	store, _, user := loginFixture(t, nil)
	prev := adConnect
	adConnect = func(*ActiveDirectoryConfig) (adLDAPConn, error) { return nil, errors.New("unreachable") }
	defer func() { adConnect = prev }()

	if got := adLoginAttempt(context.Background(), store, user, "Domain#Pass1"); got != adLoginLocal {
		t.Fatalf("an unreachable directory falls back to the stored password, got %v", got)
	}
}

func TestADLogin_FilterEscapesTheAccountName(t *testing.T) {
	store, conn, user := loginFixture(t, nil)
	user.ExternalID = "ad:zoe)(objectClass=*"
	adLoginAttempt(context.Background(), store, user, "x")
	for _, f := range conn.lastFilters {
		if strings.Contains(f, "zoe)(objectClass=*") {
			t.Fatalf("the account name must be escaped in the LDAP filter: %q", f)
		}
	}
}

// ---- helpers -------------------------------------------------------------------------------

func saveADConfig(t *testing.T, store *scimTestWorkspaceStore, mutate func(*ActiveDirectoryConfig)) {
	t.Helper()
	cfg := ActiveDirectoryConfig{}
	cfg.applyDefaults()
	mutate(&cfg)
	raw, err := json.Marshal(cfg)
	if err != nil {
		t.Fatal(err)
	}
	if err := store.UpsertWorkspaceSetting(context.Background(), WorkspaceSettingActiveDirectory, string(raw)); err != nil {
		t.Fatal(err)
	}
}

func loadADConfig(t *testing.T, store *scimTestWorkspaceStore) ActiveDirectoryConfig {
	t.Helper()
	row, err := store.GetWorkspaceSetting(context.Background(), WorkspaceSettingActiveDirectory)
	if err != nil || row == nil {
		t.Fatalf("no stored AD config: %v", err)
	}
	var cfg ActiveDirectoryConfig
	if err := json.Unmarshal([]byte(row.Data), &cfg); err != nil {
		t.Fatal(err)
	}
	return cfg
}
