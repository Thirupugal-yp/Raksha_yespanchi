package handlers

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/glebarez/sqlite"
	"github.com/go-ldap/ldap/v3"
	"github.com/google/uuid"
	"gorm.io/gorm"
)

func adSyncTestHandler(t *testing.T, lifecycle *PromptLifecycleManager) (*WorkspaceHandler, *scimTestWorkspaceStore) {
	t.Helper()
	SetLogger(&testMockLogger{})
	// The licence usage cache is shared across tests; start from a clean read of this store.
	quotaCacheMu.Lock()
	cachedQuotaAt = time.Time{}
	quotaCacheMu.Unlock()
	store := newSCIMTestStore(t)
	return &WorkspaceHandler{
		workspace:       store,
		store:           &lib.Config{ConfigStore: store},
		promptLifecycle: lifecycle,
	}, store
}

// brokenPromptLifecycle fails every Prompt Repository step: its database has no tables.
func brokenPromptLifecycle(t *testing.T) *PromptLifecycleManager {
	t.Helper()
	db, err := gorm.Open(sqlite.Open("file:"+uuid.NewString()+"?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatalf("open empty database: %v", err)
	}
	sqlDB, err := db.DB()
	if err != nil {
		t.Fatalf("get empty database connection: %v", err)
	}
	t.Cleanup(func() { _ = sqlDB.Close() })
	return &PromptLifecycleManager{store: &lifecycleTestStore{db: db}}
}

func adEntry(username, department string) *ldap.Entry {
	attrs := map[string][]string{
		"sAMAccountName": {username},
		"mail":           {username + "@example.com"},
	}
	if department != "" {
		attrs["department"] = []string{department}
	}
	return ldap.NewEntry("CN="+username+",DC=company,DC=local", attrs)
}

func adSyncTestConfig() *ActiveDirectoryConfig {
	cfg := &ActiveDirectoryConfig{}
	cfg.applyDefaults()
	return cfg
}

func TestADSync_ReportsPromptSetupFailureAndKeepsSyncing(t *testing.T) {
	handler, store := adSyncTestHandler(t, brokenPromptLifecycle(t))
	if err := store.CreateUser(context.Background(), &tables.TableUser{ID: "existing-id", Username: "existing", Email: "existing@example.com"}); err != nil {
		t.Fatalf("create existing user: %v", err)
	}

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{
		adEntry("alice", ""),
		adEntry("bob", ""),
		adEntry("existing", "Engineering"),
	})

	if counts.discovered != 3 || counts.created != 2 || counts.existing != 1 {
		t.Fatalf("a failed setup must not stop the sync, got %+v", counts)
	}
	if counts.setupFailed != 3 {
		t.Fatalf("expected 3 users with failed setup, got %+v", counts)
	}
	for _, username := range []string{"alice", "bob"} {
		if user, _ := store.GetUserByUsername(context.Background(), username); user == nil {
			t.Errorf("user %s must still be created", username)
		}
	}

	status, message := counts.summary()
	if status != "partial" {
		t.Errorf("expected partial status, got %q", status)
	}
	if !strings.Contains(message, "setup failed for 3 user(s)") {
		t.Errorf("message must report the failures, got %q", message)
	}
	if strings.Contains(message, "Successfully") {
		t.Errorf("message must not claim success, got %q", message)
	}
}

func TestADSync_HealthySyncReportsSuccess(t *testing.T) {
	lifecycleStore := setupLifecycleTestStore(t)
	handler, _ := adSyncTestHandler(t, &PromptLifecycleManager{store: lifecycleStore})

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntry("carol", "")})

	if counts.created != 1 || counts.setupFailed != 0 {
		t.Fatalf("unexpected counts: %+v", counts)
	}
	if usersTestPromptCount(lifecycleStore, "carol@example.com") != 1 {
		t.Fatalf("new user must get a prompt")
	}
	status, message := counts.summary()
	if status != "success" || !strings.HasPrefix(message, "Successfully synced Active Directory!") {
		t.Fatalf("unexpected summary: %q, %q", status, message)
	}
}

type oneTeamRuleStore struct {
	*scimTestWorkspaceStore
}

func (s *oneTeamRuleStore) AddTeamMember(ctx context.Context, teamID, userID string) error {
	return errors.New("a user can belong to only one team")
}

// AD users are often in several groups but may join only one team, so this rejection is routine.
func TestADSync_OneTeamRuleRejectionIsNotASetupFailure(t *testing.T) {
	handler, store := adSyncTestHandler(t, nil)
	handler.workspace = &oneTeamRuleStore{scimTestWorkspaceStore: store}

	counts := handler.adSyncEntries(newTestCtx(), adSyncTestConfig(), []*ldap.Entry{adEntry("dave", "Engineering")})

	if counts.created != 1 || counts.teamsCreated != 1 || counts.setupFailed != 0 {
		t.Fatalf("unexpected counts: %+v", counts)
	}
	if status, _ := counts.summary(); status != "success" {
		t.Fatalf("expected success status, got %q", status)
	}
}
