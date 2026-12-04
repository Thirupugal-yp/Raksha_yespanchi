package handlers

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

var errInjectedStoreFailure = errors.New("injected store failure")

// failureInjectingStore is the real SQLite-backed store with switchable write failures, so these
// tests exercise real transactions and rollbacks rather than a test double's idea of them.
type failureInjectingStore struct {
	*configstore.RDBConfigStore
	failUpdateForUserID string
	failDeleteUser      bool
}

func (s *failureInjectingStore) UpdateUser(ctx context.Context, user *tables.TableUser, tx ...*gorm.DB) error {
	if user != nil && user.ID == s.failUpdateForUserID {
		return errInjectedStoreFailure
	}
	return s.RDBConfigStore.UpdateUser(ctx, user, tx...)
}

func (s *failureInjectingStore) DeleteUser(ctx context.Context, id string, tx ...*gorm.DB) error {
	if s.failDeleteUser {
		return errInjectedStoreFailure
	}
	return s.RDBConfigStore.DeleteUser(ctx, id, tx...)
}

func newFailureInjectingStore(t *testing.T) *failureInjectingStore {
	t.Helper()
	SetLogger(&testMockLogger{})
	ctx := context.Background()
	store, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeSQLite,
		Config:  &configstore.SQLiteConfig{Path: filepath.Join(t.TempDir(), "config.db")},
	}, &testMockLogger{})
	if err != nil {
		t.Fatalf("open real config store: %v", err)
	}
	t.Cleanup(func() { _ = store.Close(ctx) })
	rdb, ok := store.(*configstore.RDBConfigStore)
	if !ok {
		t.Fatalf("expected *configstore.RDBConfigStore, got %T", store)
	}
	return &failureInjectingStore{RDBConfigStore: rdb}
}

// promptFailureFixture is a team of three whose owner's prompt sits in the team folder, with
// every member already granted access to it.
type promptFailureFixture struct {
	store         *failureInjectingStore
	lifecycle     *PromptLifecycleManager
	team          *tables.TableTeam
	folder        *tables.TableFolder
	owner         *tables.TableUser
	teammate      *tables.TableUser
	otherTeammate *tables.TableUser
	prompt        *tables.TablePrompt
}

func newPromptFailureFixture(t *testing.T) *promptFailureFixture {
	t.Helper()
	ctx := context.Background()
	store := newFailureInjectingStore(t)
	// Built directly: NewPromptLifecycleManager also starts a repair goroutine that could outlive the test's database.
	lifecycle := &PromptLifecycleManager{store: store}

	team := &tables.TableTeam{ID: syncTestID("team"), Name: syncTestID("Team")}
	if err := store.CreateTeam(ctx, team); err != nil {
		t.Fatalf("create team: %v", err)
	}
	if err := lifecycle.OnTeamCreated(ctx, team); err != nil {
		t.Fatalf("create team folder: %v", err)
	}
	folder, err := findEntityFolder(store.DB(), team.ID, "", "team")
	if err != nil {
		t.Fatalf("team folder missing: %v", err)
	}

	f := &promptFailureFixture{store: store, lifecycle: lifecycle, team: team, folder: folder}
	f.owner = f.newUser(t)
	f.teammate = f.newUser(t)
	f.otherTeammate = f.newUser(t)
	for _, u := range []*tables.TableUser{f.owner, f.teammate, f.otherTeammate} {
		if err := store.AddTeamMember(ctx, team.ID, u.ID); err != nil {
			t.Fatalf("join team: %v", err)
		}
	}

	f.prompt = &tables.TablePrompt{ID: syncTestID("prompt"), Name: f.owner.Email, FolderID: &folder.ID, OwnerUserID: &f.owner.ID}
	if err := store.CreatePrompt(ctx, f.prompt); err != nil {
		t.Fatalf("create prompt: %v", err)
	}
	if err := lifecycle.OnPromptCreated(ctx, f.prompt, ""); err != nil {
		t.Fatalf("grant prompt to the team: %v", err)
	}

	now := time.Now().UTC()
	if err := store.CreateSession(ctx, &tables.SessionsTable{
		Token:     syncTestID("token"),
		Username:  f.owner.Username,
		Role:      "user",
		ExpiresAt: now.Add(time.Hour),
		CreatedAt: now,
		UpdatedAt: now,
	}); err != nil {
		t.Fatalf("create session: %v", err)
	}
	return f
}

func (f *promptFailureFixture) newUser(t *testing.T) *tables.TableUser {
	t.Helper()
	name := syncTestID("user")
	user := &tables.TableUser{
		ID:       syncTestID("uid"),
		Username: name,
		Email:    name + "@example.com",
		Password: "not-a-real-hash",
		Role:     "user",
		Status:   tables.UserStatusApproved,
	}
	if err := f.store.CreateUser(context.Background(), user); err != nil {
		t.Fatalf("create user: %v", err)
	}
	return user
}

func (f *promptFailureFixture) newSharedPrompt(t *testing.T, folderID *string) *tables.TablePrompt {
	t.Helper()
	prompt := &tables.TablePrompt{ID: syncTestID("prompt"), Name: syncTestID("Shared"), FolderID: folderID}
	if err := f.store.CreatePrompt(context.Background(), prompt); err != nil {
		t.Fatalf("create shared prompt: %v", err)
	}
	return prompt
}

func (f *promptFailureFixture) hasAccess(t *testing.T, user *tables.TableUser, promptID string) bool {
	t.Helper()
	current, err := f.store.RDBConfigStore.GetUserByID(context.Background(), user.ID)
	if err != nil {
		t.Fatalf("reload user %s: %v", user.ID, err)
	}
	for _, id := range splitPromptIDs(current.AllowedPromptRepos) {
		if id == promptID {
			return true
		}
	}
	return false
}

func (f *promptFailureFixture) promptFolderID(t *testing.T, promptID string) string {
	t.Helper()
	var prompt tables.TablePrompt
	if err := f.store.DB().Where("id = ?", promptID).First(&prompt).Error; err != nil {
		t.Fatalf("reload prompt %s: %v", promptID, err)
	}
	if prompt.FolderID == nil {
		return ""
	}
	return *prompt.FolderID
}

func (f *promptFailureFixture) count(t *testing.T, model any, query string, args ...any) int64 {
	t.Helper()
	var n int64
	if err := f.store.DB().Model(model).Where(query, args...).Count(&n).Error; err != nil {
		t.Fatalf("count: %v", err)
	}
	return n
}

// assertOwnerDeletionRolledBack checks that nothing a failed user deletion touched has changed.
func (f *promptFailureFixture) assertOwnerDeletionRolledBack(t *testing.T) {
	t.Helper()
	if got := f.promptFolderID(t, f.prompt.ID); got != f.folder.ID {
		t.Errorf("prompt must stay in its team folder after a failed delete, got folder %q", got)
	}
	if !f.hasAccess(t, f.owner, f.prompt.ID) {
		t.Errorf("owner must keep access to the prompt after a failed delete")
	}
	if !f.hasAccess(t, f.teammate, f.prompt.ID) || !f.hasAccess(t, f.otherTeammate, f.prompt.ID) {
		t.Errorf("teammates must keep access to the prompt after a failed delete")
	}
	if f.count(t, &tables.TableUser{}, "id = ?", f.owner.ID) != 1 {
		t.Errorf("user row must survive a failed delete")
	}
	if f.count(t, &tables.TableTeamMember{}, "user_id = ?", f.owner.ID) != 1 {
		t.Errorf("team membership must survive a failed delete")
	}
	if f.count(t, &tables.SessionsTable{}, "username = ?", f.owner.Username) != 1 {
		t.Errorf("session must survive a failed delete")
	}
}

func TestPurgeUserRelations_MovesPromptAndDeletesUser(t *testing.T) {
	f := newPromptFailureFixture(t)
	ctx := context.Background()

	if err := purgeUserRelations(ctx, f.store, f.lifecycle, f.owner); err != nil {
		t.Fatalf("purge user: %v", err)
	}

	removed, err := f.lifecycle.EnsureSystemFolder(ctx, "Removed Users", "system_removed_users_root", nil)
	if err != nil {
		t.Fatalf("Removed Users root: %v", err)
	}
	if got := f.promptFolderID(t, f.prompt.ID); got != removed.ID {
		t.Errorf("prompt must move to Removed Users, got folder %q", got)
	}
	if f.hasAccess(t, f.teammate, f.prompt.ID) || f.hasAccess(t, f.otherTeammate, f.prompt.ID) {
		t.Errorf("deleted user's prompt must be withdrawn from teammates")
	}
	if f.count(t, &tables.TableUser{}, "id = ?", f.owner.ID) != 0 {
		t.Errorf("user row must be deleted")
	}
	if f.count(t, &tables.TableTeamMember{}, "user_id = ?", f.owner.ID) != 0 {
		t.Errorf("team membership must be deleted")
	}
	if f.count(t, &tables.SessionsTable{}, "username = ?", f.owner.Username) != 0 {
		t.Errorf("sessions must be revoked")
	}
}

func TestPurgeUserRelations_UserDeleteFailureRollsBackPromptMove(t *testing.T) {
	f := newPromptFailureFixture(t)
	f.store.failDeleteUser = true

	err := purgeUserRelations(context.Background(), f.store, f.lifecycle, f.owner)
	if !errors.Is(err, errInjectedStoreFailure) {
		t.Fatalf("expected the injected failure, got %v", err)
	}
	f.assertOwnerDeletionRolledBack(t)
}

func TestPurgeUserRelations_TeammateRevokeFailureStillDeletesUser(t *testing.T) {
	f := newPromptFailureFixture(t)
	f.store.failUpdateForUserID = f.teammate.ID

	// Teammate AllowedPromptRepos updates must not block governance user delete (was a 500).
	if err := purgeUserRelations(context.Background(), f.store, f.lifecycle, f.owner); err != nil {
		t.Fatalf("purge user: %v", err)
	}
	if f.count(t, &tables.TableUser{}, "id = ?", f.owner.ID) != 0 {
		t.Errorf("user row must be deleted even when teammate revoke fails")
	}
	if f.count(t, &tables.TableTeamMember{}, "user_id = ?", f.owner.ID) != 0 {
		t.Errorf("team membership must be deleted")
	}
}

func TestOnPromptCreated_ReportsMemberGrantFailureAndGrantsTheRest(t *testing.T) {
	f := newPromptFailureFixture(t)
	prompt := f.newSharedPrompt(t, &f.folder.ID)
	f.store.failUpdateForUserID = f.teammate.ID

	err := f.lifecycle.OnPromptCreated(context.Background(), prompt, "")
	if !errors.Is(err, errInjectedStoreFailure) {
		t.Fatalf("expected the injected failure, got %v", err)
	}
	if !strings.Contains(err.Error(), f.teammate.ID) {
		t.Errorf("error must name the member who missed out, got %v", err)
	}
	if f.hasAccess(t, f.teammate, prompt.ID) {
		t.Errorf("failing member cannot have been granted the prompt")
	}
	if !f.hasAccess(t, f.owner, prompt.ID) || !f.hasAccess(t, f.otherTeammate, prompt.ID) {
		t.Errorf("one failing member must not stop the others being granted the prompt")
	}
}

func TestOnPromptCreated_ReportsCreatorGrantFailure(t *testing.T) {
	f := newPromptFailureFixture(t)
	prompt := f.newSharedPrompt(t, nil)
	f.store.failUpdateForUserID = f.teammate.ID

	err := f.lifecycle.OnPromptCreated(context.Background(), prompt, f.teammate.Username)
	if !errors.Is(err, errInjectedStoreFailure) {
		t.Fatalf("expected the injected failure, got %v", err)
	}
}

func TestOnPromptCreated_ReportsTeamMemberLookupFailure(t *testing.T) {
	store := setupLifecycleTestStore(t)
	lifecycle := NewPromptLifecycleManager(store)
	team, folder := syncTestTeamWithFolder(t, store, lifecycle, nil)
	syncTestJoin(t, store, team.ID, syncTestUser(t, store).ID)
	prompt := &tables.TablePrompt{ID: syncTestID("prompt"), Name: syncTestID("Shared"), FolderID: &folder.ID}
	if err := store.CreatePrompt(context.Background(), prompt); err != nil {
		t.Fatalf("create prompt: %v", err)
	}
	if err := store.DB().Migrator().DropTable(&tables.TableTeamMember{}); err != nil {
		t.Fatalf("drop team members table: %v", err)
	}

	if err := lifecycle.OnPromptCreated(context.Background(), prompt, ""); err == nil {
		t.Fatalf("a failed team member lookup must be reported")
	}
}

func TestOnPromptCreated_ReportsFolderAudienceLookupFailure(t *testing.T) {
	store := setupLifecycleTestStore(t)
	lifecycle := NewPromptLifecycleManager(store)
	_, folder := syncTestTeamWithFolder(t, store, lifecycle, nil)
	prompt := &tables.TablePrompt{ID: syncTestID("prompt"), Name: syncTestID("Shared"), FolderID: &folder.ID}
	if err := store.CreatePrompt(context.Background(), prompt); err != nil {
		t.Fatalf("create prompt: %v", err)
	}
	if err := store.DB().Migrator().DropTable(&tables.TableFolder{}); err != nil {
		t.Fatalf("drop folders table: %v", err)
	}

	if err := lifecycle.OnPromptCreated(context.Background(), prompt, ""); err == nil {
		t.Fatalf("a failed folder audience lookup must be reported")
	}
}

// A membership row left behind by a deleted user has nobody to grant to, so it is not a failure.
func TestOnPromptCreated_IgnoresMembershipOfDeletedUser(t *testing.T) {
	store := setupLifecycleTestStore(t)
	lifecycle := NewPromptLifecycleManager(store)
	team, folder := syncTestTeamWithFolder(t, store, lifecycle, nil)
	member := syncTestUser(t, store)
	syncTestJoin(t, store, team.ID, member.ID)
	syncTestJoin(t, store, team.ID, syncTestID("deleted-user"))
	prompt := &tables.TablePrompt{ID: syncTestID("prompt"), Name: syncTestID("Shared"), FolderID: &folder.ID}
	if err := store.CreatePrompt(context.Background(), prompt); err != nil {
		t.Fatalf("create prompt: %v", err)
	}

	if err := lifecycle.OnPromptCreated(context.Background(), prompt, ""); err != nil {
		t.Fatalf("membership of a deleted user must not be reported: %v", err)
	}
	if !syncTestHasPrompt(t, store, member.ID, prompt.ID) {
		t.Fatalf("real member must still get the prompt")
	}
}

func TestOnTeamMemberAdded_ReportsGrantFailure(t *testing.T) {
	f := newPromptFailureFixture(t)
	ctx := context.Background()
	joiner := f.newUser(t)
	if err := f.store.AddTeamMember(ctx, f.team.ID, joiner.ID); err != nil {
		t.Fatalf("join team: %v", err)
	}
	f.store.failUpdateForUserID = joiner.ID

	err := f.lifecycle.OnTeamMemberAdded(ctx, f.team.ID, joiner.ID)
	if !errors.Is(err, errInjectedStoreFailure) {
		t.Fatalf("expected the injected failure, got %v", err)
	}
}

func failurePathRequest(t *testing.T, body any) *fasthttp.RequestCtx {
	t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		t.Fatalf("marshal request body: %v", err)
	}
	ctx := newTestCtx()
	ctx.Request.SetBody(raw)
	return ctx
}

func assertErrorResponse(t *testing.T, ctx *fasthttp.RequestCtx, wantMessage string) {
	t.Helper()
	if ctx.Response.StatusCode() != fasthttp.StatusInternalServerError {
		t.Fatalf("expected status 500, got %d: %s", ctx.Response.StatusCode(), ctx.Response.Body())
	}
	if body := string(ctx.Response.Body()); !strings.Contains(body, wantMessage) {
		t.Fatalf("expected response to contain %q, got %s", wantMessage, body)
	}
}

func TestCreatePromptHandler_ReportsTeamAccessFailure(t *testing.T) {
	f := newPromptFailureFixture(t)
	h := &PromptsHandler{store: f.store, lifecycle: f.lifecycle}
	f.store.failUpdateForUserID = f.teammate.ID
	name := syncTestID("Shared")

	ctx := failurePathRequest(t, map[string]any{"name": name, "folder_id": f.folder.ID})
	h.createPrompt(ctx)

	assertErrorResponse(t, ctx, "Prompt was created, but")
	var prompt tables.TablePrompt
	if err := f.store.DB().Where("name = ?", name).First(&prompt).Error; err != nil {
		t.Fatalf("the prompt must exist despite the access failure: %v", err)
	}
	if !f.hasAccess(t, f.otherTeammate, prompt.ID) {
		t.Errorf("other members must still be granted the prompt")
	}
}

func TestUpdatePromptHandler_ReportsTeamAccessFailure(t *testing.T) {
	f := newPromptFailureFixture(t)
	h := &PromptsHandler{store: f.store, lifecycle: f.lifecycle}
	prompt := f.newSharedPrompt(t, nil)
	f.store.failUpdateForUserID = f.teammate.ID

	ctx := failurePathRequest(t, map[string]any{"folder_id": f.folder.ID})
	ctx.SetUserValue("id", prompt.ID)
	h.updatePrompt(ctx)

	assertErrorResponse(t, ctx, "Prompt was saved, but")
	if got := f.promptFolderID(t, prompt.ID); got != f.folder.ID {
		t.Errorf("the move itself must be saved, got folder %q", got)
	}
	if !f.hasAccess(t, f.otherTeammate, prompt.ID) {
		t.Errorf("other members must still be granted the prompt")
	}
}

func TestUpdateFolderHandler_ReportsTeamAccessFailure(t *testing.T) {
	f := newPromptFailureFixture(t)
	ctx := context.Background()
	h := &PromptsHandler{store: f.store, lifecycle: f.lifecycle}
	sub := &tables.TableFolder{ID: syncTestID("folder"), Name: syncTestID("Docs")}
	if err := f.store.CreateFolder(ctx, sub); err != nil {
		t.Fatalf("create folder: %v", err)
	}
	prompt := f.newSharedPrompt(t, &sub.ID)
	f.store.failUpdateForUserID = f.teammate.ID

	req := failurePathRequest(t, map[string]any{"parent_id": f.folder.ID})
	req.SetUserValue("id", sub.ID)
	h.updateFolder(req)

	assertErrorResponse(t, req, "Folder was moved, but")
	moved, err := f.store.GetFolderByID(ctx, sub.ID)
	if err != nil {
		t.Fatalf("reload folder: %v", err)
	}
	if moved.ParentID == nil || *moved.ParentID != f.folder.ID {
		t.Errorf("the move itself must be saved")
	}
	if !f.hasAccess(t, f.otherTeammate, prompt.ID) {
		t.Errorf("other members must still be granted the moved folder's prompt")
	}
}

func TestAddTeamMemberHandler_ReportsFailureAndRetryRepairs(t *testing.T) {
	f := newPromptFailureFixture(t)
	h := &GovernanceHandler{configStore: f.store, promptLifecycle: f.lifecycle}
	joiner := f.newUser(t)
	f.store.failUpdateForUserID = joiner.ID

	ctx := failurePathRequest(t, map[string]any{"user_id": joiner.ID})
	ctx.SetUserValue("team_id", f.team.ID)
	h.addTeamMember(ctx)

	assertErrorResponse(t, ctx, "added to the team, but")
	if f.count(t, &tables.TableTeamMember{}, "team_id = ? AND user_id = ?", f.team.ID, joiner.ID) != 1 {
		t.Fatalf("the membership itself must be saved")
	}

	f.store.failUpdateForUserID = ""
	retry := failurePathRequest(t, map[string]any{"user_id": joiner.ID})
	retry.SetUserValue("team_id", f.team.ID)
	h.addTeamMember(retry)

	if retry.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("retry must succeed, got %d: %s", retry.Response.StatusCode(), retry.Response.Body())
	}
	if !f.hasAccess(t, joiner, f.prompt.ID) {
		t.Fatalf("retry must grant the team's prompts")
	}
}
