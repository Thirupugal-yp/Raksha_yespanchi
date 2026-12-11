package handlers

import (
	"context"
	"encoding/json"
	"net"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

type regressionGovMgr struct {
	GovernanceManager
	budgetUsage       map[string]float64
	deletedGovUsers   []string
	deletedModelUsers []string
	deletedBUs        []string
	reloadedBUIndex   int
	syncedUsers       map[string]*tables.TableBudget
	govData           *governance.GovernanceData
}

func newRegressionGovMgr() *regressionGovMgr {
	return &regressionGovMgr{
		budgetUsage: make(map[string]float64),
		syncedUsers: make(map[string]*tables.TableBudget),
	}
}

func (m *regressionGovMgr) GetGovernanceData(_ context.Context) *governance.GovernanceData {
	return m.govData
}

func (m *regressionGovMgr) ReloadBusinessUnitTeamIndex(_ context.Context) {
	m.reloadedBUIndex++
}

func (m *regressionGovMgr) DeleteBusinessUnitInMemory(_ context.Context, buID string) {
	m.deletedBUs = append(m.deletedBUs, buID)
}

func (m *regressionGovMgr) ReloadTeam(_ context.Context, _ string) (*tables.TableTeam, error) {
	return nil, nil
}

func (m *regressionGovMgr) ReloadCustomer(_ context.Context, _ string) (*tables.TableCustomer, error) {
	return nil, nil
}

func (m *regressionGovMgr) ReloadVirtualKey(_ context.Context, _ string) (*tables.TableVirtualKey, error) {
	return nil, nil
}

func (m *regressionGovMgr) SyncUserGovernance(_ context.Context, userID string, budget *tables.TableBudget, _ *tables.TableRateLimit) {
	m.syncedUsers[userID] = budget
}

func (m *regressionGovMgr) DeleteUserGovernance(_ context.Context, userID string) {
	m.deletedGovUsers = append(m.deletedGovUsers, userID)
	delete(m.syncedUsers, userID)
}

func (m *regressionGovMgr) DeleteUserModelConfigs(_ context.Context, userID string) {
	m.deletedModelUsers = append(m.deletedModelUsers, userID)
}

func (m *regressionGovMgr) GetBudgetUsage(_ context.Context, budgetID string) (float64, bool) {
	v, ok := m.budgetUsage[budgetID]
	return v, ok
}

type countingReloader struct {
	count int
}

func (r *countingReloader) Reload(_ context.Context) error {
	r.count++
	return nil
}

func newRegressionSQLiteStore(t *testing.T) configstore.ConfigStore {
	t.Helper()
	SetLogger(&testMockLogger{})
	store, err := configstore.NewConfigStore(context.Background(), &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeSQLite,
		Config: &configstore.SQLiteConfig{
			Path: filepath.Join(t.TempDir(), "regression.db"),
		},
	}, &testMockLogger{})
	if err != nil {
		t.Fatalf("NewConfigStore: %v", err)
	}
	t.Cleanup(func() {
		if db := store.DB(); db != nil {
			if sqlDB, err := db.DB(); err == nil {
				_ = sqlDB.Close()
			}
		}
	})
	return store
}

func newRegHTTPCtx(method, uri string, body []byte) *fasthttp.RequestCtx {
	ctx := &fasthttp.RequestCtx{}
	ctx.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("127.0.0.1"), Port: 8080}, nil)
	ctx.Request.Header.SetMethod(method)
	ctx.Request.SetRequestURI(uri)
	if body != nil {
		ctx.Request.SetBody(body)
		ctx.Request.Header.SetContentType("application/json")
	}
	return ctx
}

func seedApprovedUserAndSession(t *testing.T, store configstore.ConfigStore, username, role, vkID string) (*tables.TableUser, string) {
	t.Helper()
	ctx := context.Background()
	uid := "user_" + uuid.NewString()[:8]
	u := &tables.TableUser{
		ID:        uid,
		Username:  username,
		Email:     username + "@example.com",
		Password:  "hash",
		Role:      role,
		Status:    tables.UserStatusApproved,
		CreatedAt: time.Now().UTC(),
		UpdatedAt: time.Now().UTC(),
	}
	if err := store.CreateUser(ctx, u); err != nil {
		t.Fatalf("CreateUser: %v", err)
	}
	if vkID != "" {
		if err := store.DB().Create(&tables.TableVirtualKeyUser{VirtualKeyID: vkID, UserID: uid}).Error; err != nil {
			t.Fatalf("assign user VK: %v", err)
		}
	}
	tok := "tok_" + uuid.NewString()
	sess := &tables.SessionsTable{
		Token:     tok,
		Username:  username,
		Role:      role,
		ExpiresAt: time.Now().UTC().Add(time.Hour),
		CreatedAt: time.Now().UTC(),
		UpdatedAt: time.Now().UTC(),
	}
	if err := store.CreateSession(ctx, sess); err != nil {
		t.Fatalf("CreateSession: %v", err)
	}
	return u, tok
}

func TestAuthMiddleware_PromptBodyResolutionAttachmentHelperAndLiveBudget(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	now := time.Now().UTC()

	vkSecret := "sk-uf-member-vk-" + uuid.NewString()[:6]
	active := true
	vk := &tables.TableVirtualKey{
		ID:        "vk-" + uuid.NewString()[:8],
		Name:      "Member VK",
		Value:     *schemas.NewSecretVar(vkSecret),
		IsActive:  &active,
		CreatedAt: now,
		UpdatedAt: now,
	}
	if err := store.CreateVirtualKey(ctx, vk); err != nil {
		t.Fatalf("CreateVirtualKey: %v", err)
	}

	prov := &tables.TableProvider{Name: "openai"}
	if err := store.DB().Create(prov).Error; err != nil {
		t.Fatalf("create provider: %v", err)
	}
	keyAllowedID := "key-prompt-1"
	keyDeniedID := "key-other-1"
	for _, kid := range []string{keyAllowedID, keyDeniedID} {
		if err := store.DB().Create(&tables.TableKey{
			Name:       kid,
			ProviderID: prov.ID,
			Provider:   "openai",
			KeyID:      kid,
			Value:      *schemas.NewSecretVar("sk-real-" + kid),
			Enabled:    &active,
			CreatedAt:  now,
			UpdatedAt:  now,
		}).Error; err != nil {
			t.Fatalf("create key %s: %v", kid, err)
		}
	}

	member, memberTok := seedApprovedUserAndSession(t, store, "alice_member", "user", vk.ID)

	promptID := "prompt-" + uuid.NewString()[:8]
	prompt := &tables.TablePrompt{
		ID:        promptID,
		Name:      "Versioned Prompt",
		UserIDs:   member.ID,
		CreatedAt: now,
		UpdatedAt: now,
	}
	if err := store.CreatePrompt(ctx, prompt); err != nil {
		t.Fatalf("CreatePrompt: %v", err)
	}
	v1 := &tables.TablePromptVersion{
		PromptID:      promptID,
		VersionNumber: 1,
		Provider:      "openai",
		Model:         "gpt-4o",
		IsLatest:      false,
		ModelParams: tables.ModelParams{
			"virtual_key_id":           vk.ID,
			"prompt_allowed_models":    []any{"gpt-4o"},
			"prompt_allowed_providers": []any{"openai"},
			"prompt_allowed_api_keys":  []any{keyAllowedID},
		},
		CreatedAt: now,
	}
	v2 := &tables.TablePromptVersion{
		PromptID:      promptID,
		VersionNumber: 2,
		Provider:      "openai",
		Model:         "gpt-4o-mini",
		IsLatest:      true,
		ModelParams: tables.ModelParams{
			"virtual_key_id":           vk.ID,
			"prompt_allowed_models":    []any{"gpt-4o-mini"},
			"prompt_allowed_providers": []any{"openai"},
			"prompt_allowed_api_keys":  []any{keyAllowedID},
		},
		CreatedAt: now,
	}
	if err := store.CreatePromptVersion(ctx, v1); err != nil {
		t.Fatalf("CreatePromptVersion v1: %v", err)
	}
	if err := store.CreatePromptVersion(ctx, v2); err != nil {
		t.Fatalf("CreatePromptVersion v2: %v", err)
	}

	am, err := InitAuthMiddleware(store, nil, nil)
	if err != nil {
		t.Fatalf("InitAuthMiddleware: %v", err)
	}
	govMgr := newRegressionGovMgr()
	am.SetUserGovernance(govMgr)

	// 1. Body-only prompt_id + prompt_version=1 must enforce v1 (gpt-4o), NOT latest v2 (gpt-4o-mini).
	t.Run("body prompt_id and prompt_version enforce exact version", func(t *testing.T) {
		bodyWrong, _ := json.Marshal(map[string]any{
			"prompt_id":      promptID,
			"prompt_version": 1,
			"model":          "openai/gpt-4o-mini",
		})
		reqBad := newRegHTTPCtx("POST", "/v1/chat/completions", bodyWrong)
		reqBad.Request.Header.SetCookie("token", memberTok)
		reqBad.Request.Header.Set("x-uf-vk", vkSecret)
		if msg := am.enforceCommittedPromptModelForMember(reqBad); !strings.Contains(msg, "not allowed") {
			t.Fatalf("expected v1 model violation when requesting gpt-4o-mini against v1, got %q", msg)
		}

		bodyOK, _ := json.Marshal(map[string]any{
			"prompt_id":      promptID,
			"prompt_version": 1,
			"model":          "openai/gpt-4o",
		})
		reqOK := newRegHTTPCtx("POST", "/v1/chat/completions", bodyOK)
		reqOK.Request.Header.SetCookie("token", memberTok)
		reqOK.Request.Header.Set("x-uf-vk", vkSecret)
		if msg := am.enforceCommittedPromptModelForMember(reqOK); msg != "" {
			t.Fatalf("unexpected rejection for matching v1 model: %s", msg)
		}
		var preserved map[string]any
		if err := json.Unmarshal(reqOK.Request.Body(), &preserved); err != nil || preserved["prompt_id"] != promptID {
			t.Fatalf("expected request body preserved after middleware, got %s (%v)", reqOK.Request.Body(), err)
		}
	})

	// 2. Prompt Repository is VK-only: a direct provider key id is rejected on every path.
	t.Run("direct api key id is rejected for members", func(t *testing.T) {
		for _, path := range []string{"/v1/chat/completions", "/v1/ocr", "/v1/audio/transcriptions"} {
			req := newRegHTTPCtx("POST", path, []byte(`{"model":"openai/gpt-4o"}`))
			req.Request.Header.SetCookie("token", memberTok)
			req.Request.Header.Set("x-uf-api-key-id", keyAllowedID)
			if msg := am.enrichInferenceFromDashboardSession(req); msg != errDirectAPIKeyRemoved {
				t.Fatalf("%s: expected direct key rejection, got %q", path, msg)
			}
		}
		prompted := newRegHTTPCtx("POST", "/v1/chat/completions", []byte(`{"prompt_id":"`+promptID+`","prompt_version":1,"model":"openai/gpt-4o"}`))
		prompted.Request.Header.SetCookie("token", memberTok)
		prompted.Request.Header.Set("x-uf-api-key-id", keyAllowedID)
		if msg := am.enforceCommittedPromptModelForMember(prompted); msg != errDirectAPIKeyRemoved {
			t.Fatalf("expected committed-prompt direct key rejection, got %q", msg)
		}
	})

	// 2b. x-uf-vk-id binds the real key server-side; the id header is consumed.
	t.Run("x-uf-vk-id binds the assigned key and is consumed", func(t *testing.T) {
		req := newRegHTTPCtx("POST", "/v1/chat/completions", []byte(`{"model":"openai/gpt-4o"}`))
		req.Request.Header.SetCookie("token", memberTok)
		req.Request.Header.Set(headerVirtualKeyID, vk.ID)
		if msg := am.enrichInferenceFromDashboardSession(req); msg != "" {
			t.Fatalf("unexpected block: %s", msg)
		}
		if got := string(req.Request.Header.Peek("Authorization")); got != "Bearer "+vkSecret {
			t.Fatalf("expected VK injected server-side, got %q", got)
		}
		if req.Request.Header.Peek(headerVirtualKeyID) != nil {
			t.Fatalf("x-uf-vk-id must not be forwarded downstream")
		}

		foreign := newRegHTTPCtx("POST", "/v1/chat/completions", []byte(`{"model":"openai/gpt-4o"}`))
		foreign.Request.Header.SetCookie("token", memberTok)
		foreign.Request.Header.Set(headerVirtualKeyID, "vk-not-mine")
		if msg := am.enrichInferenceFromDashboardSession(foreign); msg == "" {
			t.Fatalf("a VK the member cannot reach must be rejected")
		}
	})

	// 3. Live in-memory UserGovernanceSyncer usage blocks exhausted user even when DB current_usage is stale at 0.
	t.Run("live in-memory budget usage enforced", func(t *testing.T) {
		bid := "budget-" + uuid.NewString()[:8]
		uid := member.ID
		if err := store.CreateBudget(ctx, &tables.TableBudget{
			ID:            bid,
			MaxLimit:      10,
			CurrentUsage:  0,
			ResetDuration: "1M",
			LastReset:     now,
			UserID:        &uid,
		}); err != nil {
			t.Fatalf("CreateBudget: %v", err)
		}
		member.Budget = 10
		member.BudgetID = &bid
		if err := store.UpdateUser(ctx, member); err != nil {
			t.Fatalf("UpdateUser: %v", err)
		}
		govMgr.budgetUsage[bid] = 10.5

		reqOver := newRegHTTPCtx("POST", "/v1/chat/completions", []byte(`{}`))
		reqOver.Request.Header.SetCookie("token", memberTok)
		if msg := am.enrichInferenceFromDashboardSession(reqOver); msg == "" {
			t.Fatalf("expected live exceeded budget usage to block member")
		}
	})
}

func TestPromptsAndGovernance_FolderCreationAuthFailureBUCascadeAndAccessGuard(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	now := time.Now().UTC()

	reloader := &countingReloader{}
	ph := NewPromptsHandler(store, reloader)
	govMgr := newRegressionGovMgr()
	gh, err := NewGovernanceHandler(govMgr, store, nil)
	if err != nil {
		t.Fatalf("NewGovernanceHandler: %v", err)
	}
	gh.SetPromptCacheReloader(reloader)

	// 1. Unknown folder_id on createPrompt returns 400 and does NOT create the folder or prompt.
	createCtx := newRegHTTPCtx("POST", "/api/prompt-repo/prompts", []byte(`{"name":"Orphan Prompt","folder_id":"missing-folder-id"}`))
	ph.createPrompt(createCtx)
	if createCtx.Response.StatusCode() != fasthttp.StatusBadRequest {
		t.Fatalf("expected 400 for missing folder_id, got %d (%s)", createCtx.Response.StatusCode(), createCtx.Response.Body())
	}
	afterFolders, _ := store.GetFolders(ctx)
	for _, f := range afterFolders {
		if f.ID == "missing-folder-id" || f.Name == "missing-folder-id" {
			t.Fatalf("unexpected folder created for missing-folder-id: %+v", f)
		}
	}
	var orphanCount int64
	store.DB().Model(&tables.TablePrompt{}).Where("name = ?", "Orphan Prompt").Count(&orphanCount)
	if orphanCount != 0 {
		t.Fatalf("expected no prompt created on 400, got %d", orphanCount)
	}

	// 2. Non-empty invalid bearer token fails closed in checkPromptAccess.
	pOnlyID := "prompt-" + uuid.NewString()[:8]
	owner, ownerTok := seedApprovedUserAndSession(t, store, "prompt_owner", "user", "")
	stranger, _ := seedApprovedUserAndSession(t, store, "stranger", "user", "")
	_, adminTok := seedApprovedUserAndSession(t, store, "super_boss", "admin", "")
	_ = store.CreatePrompt(ctx, &tables.TablePrompt{
		ID:          pOnlyID,
		Name:        "Owner Scoped",
		OwnerUserID: &owner.ID,
		UserIDs:     owner.ID,
		CreatedAt:   now,
		UpdatedAt:   now,
	})
	badAuthCtx := newRegHTTPCtx("GET", "/api/prompt-repo/prompts/"+pOnlyID, nil)
	badAuthCtx.Request.Header.Set("Authorization", "Bearer completely-bogus-token")
	if ph.checkPromptAccess(badAuthCtx, pOnlyID) {
		t.Fatalf("expected checkPromptAccess to fail closed on invalid bearer token")
	}

	// 3. Customer -> Business Unit -> Team -> User access + VK users origin=business_unit.
	custID := "cust-" + uuid.NewString()[:8]
	if err := store.CreateCustomer(ctx, &tables.TableCustomer{ID: custID, Name: "Acme BU Corp", CreatedAt: now, UpdatedAt: now}); err != nil {
		t.Fatalf("CreateCustomer: %v", err)
	}
	buID := "bu-" + uuid.NewString()[:8]
	teamID := "team-" + uuid.NewString()[:8]
	ws, _ := configstore.AsWorkspaceStore(store)
	if err := ws.CreateBusinessUnit(ctx, &tables.TableBusinessUnit{
		ID:            buID,
		Name:          "Platform BU",
		CustomerID:    &custID,
		ParsedTeamIDs: []string{teamID},
		CreatedAt:     now,
		UpdatedAt:     now,
	}); err != nil {
		t.Fatalf("CreateBusinessUnit: %v", err)
	}
	if err := store.CreateTeam(ctx, &tables.TableTeam{
		ID:             teamID,
		Name:           "Core Team",
		BusinessUnitID: &buID,
		CreatedAt:      now,
		UpdatedAt:      now,
	}); err != nil {
		t.Fatalf("CreateTeam: %v", err)
	}
	buMember, _ := seedApprovedUserAndSession(t, store, "bu_member", "user", "")
	if err := ws.AddTeamMember(ctx, teamID, buMember.ID); err != nil {
		t.Fatalf("AddTeamMember: %v", err)
	}

	buPromptID := "prompt-cust-" + uuid.NewString()[:8]
	custFolder := &tables.TableFolder{
		ID:        "folder-cust-" + uuid.NewString()[:8],
		Name:      "Acme BU Corp",
		Type:      "customer",
		EntityID:  &custID,
		CreatedAt: now,
		UpdatedAt: now,
	}
	_ = store.CreateFolder(ctx, custFolder)
	if err := store.CreatePrompt(ctx, &tables.TablePrompt{
		ID:          buPromptID,
		Name:        "Customer BU Prompt",
		FolderID:    &custFolder.ID,
		OwnerUserID: &owner.ID,
		CustomerIDs: custID,
		CreatedAt:   now,
		UpdatedAt:   now,
	}); err != nil {
		t.Fatalf("CreatePrompt BU prompt: %v", err)
	}
	if !userCanAccessPrompt(ctx, store, buMember, &tables.TablePrompt{ID: buPromptID, CustomerIDs: custID}) {
		t.Fatalf("expected user in BU team under customer to access customer-scoped prompt")
	}

	// Verify OwnerUserID on getPromptAccess response
	getAccCtx := newRegHTTPCtx("GET", "/api/prompt-repo/prompts/"+buPromptID+"/access", nil)
	getAccCtx.SetUserValue("id", buPromptID)
	getAccCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	ph.getPromptAccess(getAccCtx)
	if getAccCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("getPromptAccess status=%d body=%s", getAccCtx.Response.StatusCode(), getAccCtx.Response.Body())
	}
	var accResp PromptAccessResponse
	if err := json.Unmarshal(getAccCtx.Response.Body(), &accResp); err != nil {
		t.Fatalf("unmarshal PromptAccessResponse: %v", err)
	}
	if accResp.OwnerUserID != owner.ID {
		t.Fatalf("PromptAccessResponse.OwnerUserID = %q, want %q", accResp.OwnerUserID, owner.ID)
	}

	// Non-admin owner cannot grant prompt access to unrelated user
	forbidBody, _ := json.Marshal(UpdatePromptAccessRequest{UserIDs: []string{stranger.ID}})
	forbidCtx := newRegHTTPCtx("PUT", "/api/prompt-repo/prompts/"+pOnlyID+"/access", forbidBody)
	forbidCtx.SetUserValue("id", pOnlyID)
	forbidCtx.Request.Header.Set("Authorization", "Bearer "+ownerTok)
	ph.updatePromptAccess(forbidCtx)
	if forbidCtx.Response.StatusCode() != fasthttp.StatusForbidden {
		t.Fatalf("expected non-admin owner granting access to unaffiliated user to be 403, got %d (%s)", forbidCtx.Response.StatusCode(), forbidCtx.Response.Body())
	}

	// Admin clearing explicit CustomerIDs on a prompt inside a Customer folder preserves folder-audience user buMember!
	clearBody, _ := json.Marshal(UpdatePromptAccessRequest{CustomerIDs: []string{}, TeamIDs: []string{}, UserIDs: []string{}})
	clearCtx := newRegHTTPCtx("PUT", "/api/prompt-repo/prompts/"+buPromptID+"/access", clearBody)
	clearCtx.SetUserValue("id", buPromptID)
	clearCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	ph.updatePromptAccess(clearCtx)
	if clearCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("admin updatePromptAccess status=%d body=%s", clearCtx.Response.StatusCode(), clearCtx.Response.Body())
	}
	reloadedBUMember, _ := store.GetUserByID(ctx, buMember.ID)
	if !containsPromptRepoID(reloadedBUMember.AllowedPromptRepos, buPromptID) {
		t.Fatalf("expected enclosing customer folder audience user %s to keep AllowedPromptRepos containing %s, got %q", buMember.ID, buPromptID, reloadedBUMember.AllowedPromptRepos)
	}

	// Virtual key assigned to BU lists buMember with origin="business_unit"
	buVKActive := true
	buVK := &tables.TableVirtualKey{
		ID:        "vk-bu-" + uuid.NewString()[:8],
		Name:      "BU Virtual Key",
		Value:     *schemas.NewSecretVar("sk-uf-bu-" + uuid.NewString()[:6]),
		IsActive:  &buVKActive,
		CreatedAt: now,
		UpdatedAt: now,
	}
	if err := store.CreateVirtualKey(ctx, buVK); err != nil {
		t.Fatalf("CreateVirtualKey BU: %v", err)
	}
	if err := ws.SetVirtualKeyBusinessUnits(ctx, buVK.ID, []string{buID}); err != nil {
		t.Fatalf("SetVirtualKeyBusinessUnits: %v", err)
	}
	vkUsersCtx := newRegHTTPCtx("GET", "/api/governance/virtual-keys/"+buVK.ID+"/users", nil)
	vkUsersCtx.SetUserValue("vk_id", buVK.ID)
	gh.getVirtualKeyUsers(vkUsersCtx)
	if vkUsersCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("getVirtualKeyUsers status=%d body=%s", vkUsersCtx.Response.StatusCode(), vkUsersCtx.Response.Body())
	}
	var vkUsersResp struct {
		Users []struct {
			ID     string `json:"id"`
			Origin string `json:"origin"`
		} `json:"users"`
	}
	if err := json.Unmarshal(vkUsersCtx.Response.Body(), &vkUsersResp); err != nil {
		t.Fatalf("unmarshal getVirtualKeyUsers: %v", err)
	}
	foundBUMember := false
	for _, entry := range vkUsersResp.Users {
		if entry.ID == buMember.ID && entry.Origin == "business_unit" {
			foundBUMember = true
		}
	}
	if !foundBUMember {
		t.Fatalf("expected getVirtualKeyUsers to include BU team member %s with origin=business_unit, got %+v", buMember.ID, vkUsersResp.Users)
	}

	// Verify OnCustomerUpdated and OnBusinessUnitUpdated trigger cache reloader
	beforeReloads := reloader.count
	_ = gh.promptLifecycle.OnCustomerUpdated(ctx, &tables.TableCustomer{ID: custID, Name: "Acme Renamed"}, "Acme BU Corp")
	if reloader.count <= beforeReloads {
		t.Fatalf("expected OnCustomerUpdated to trigger PromptCacheReloader")
	}
}

func TestUserDeactivationAndSCIMLifecycleSync(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	reloader := &countingReloader{}
	govMgr := newRegressionGovMgr()

	sh := NewSessionHandler(store, nil, govMgr)
	sh.SetPromptCacheReloader(reloader)

	wh := NewWorkspaceHandler(&lib.Config{ConfigStore: store}, govMgr)
	wh.SetPromptCacheReloader(reloader)

	_, adminTok := seedApprovedUserAndSession(t, store, "admin_owner", "admin", "")
	if err := store.UpdateAuthConfig(ctx, &configstore.AuthConfig{IsEnabled: true}); err != nil {
		t.Fatalf("UpdateAuthConfig: %v", err)
	}

	// Create user with budget via SessionHandler so personal prompt + budget row exist
	createBody, _ := json.Marshal(map[string]any{
		"username":           "member_lifecycle",
		"email":              "member_lifecycle@example.com",
		"password":           "StrongPass2026!",
		"role":               "user",
		"budget":             25.0,
		"auto_create_prompt": true,
	})
	createCtx := newRegHTTPCtx("POST", "/api/session/users", createBody)
	createCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	sh.createUser(createCtx)
	if createCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("createUser failed: %d %s", createCtx.Response.StatusCode(), createCtx.Response.Body())
	}
	u, err := store.GetUserByUsername(ctx, "member_lifecycle")
	if err != nil || u == nil {
		t.Fatalf("load created user: %v", err)
	}

	findUserPrompt := func(userID string) *tables.TablePrompt {
		var p tables.TablePrompt
		if err := store.DB().Where("owner_user_id = ?", userID).First(&p).Error; err != nil {
			t.Fatalf("load personal prompt for %s: %v", userID, err)
		}
		return &p
	}

	// Block user -> evicts governance + model configs + archives prompt to Removed Users
	blockCtx := newRegHTTPCtx("POST", "/api/session/users/"+u.ID+"/block", nil)
	blockCtx.SetUserValue("id", u.ID)
	blockCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	sh.blockUser(blockCtx)
	if blockCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("blockUser failed: %d %s", blockCtx.Response.StatusCode(), blockCtx.Response.Body())
	}
	if len(govMgr.deletedGovUsers) == 0 || len(govMgr.deletedModelUsers) == 0 {
		t.Fatalf("expected blockUser to evict user governance and model configs")
	}
	archivedPrompt := findUserPrompt(u.ID)
	removedUsersRoot, _ := findEntityFolderByType(store.DB(), "system_removed_users_root")
	if archivedPrompt.FolderID == nil || removedUsersRoot == nil || *archivedPrompt.FolderID != removedUsersRoot.ID {
		t.Fatalf("expected blocked user prompt archived under Removed Users, got folder=%v", archivedPrompt.FolderID)
	}

	// Unblock user -> restores personal prompt & governance memory
	unblockCtx := newRegHTTPCtx("POST", "/api/session/users/"+u.ID+"/unblock", nil)
	unblockCtx.SetUserValue("id", u.ID)
	unblockCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	sh.unblockUser(unblockCtx)
	if unblockCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("unblockUser failed: %d %s", unblockCtx.Response.StatusCode(), unblockCtx.Response.Body())
	}
	restoredPrompt := findUserPrompt(u.ID)
	if restoredPrompt.FolderID == nil || *restoredPrompt.FolderID == removedUsersRoot.ID {
		t.Fatalf("expected unblocked user prompt restored out of Removed Users")
	}
	if govMgr.syncedUsers[u.ID] == nil {
		t.Fatalf("expected unblockUser to restore live budget sync")
	}

	// SCIM deactivation -> archives prompt & evicts governance
	prevUser, _ := store.GetUserByID(ctx, u.ID)
	deactivated := *prevUser
	deactivated.Status = tables.UserStatusDisabled
	scimCtx := newRegHTTPCtx("PATCH", "/scim/v2/Users/"+u.ID, nil)
	govMgr.deletedGovUsers = nil
	if err := wh.scimAfterUserChange(scimCtx, prevUser, &deactivated); err != nil {
		t.Fatalf("scimAfterUserChange deactivate: %v", err)
	}
	if len(govMgr.deletedGovUsers) == 0 {
		t.Fatalf("expected SCIM deactivation to evict user governance")
	}
	afterSCIM := findUserPrompt(u.ID)
	if afterSCIM.FolderID == nil || *afterSCIM.FolderID != removedUsersRoot.ID {
		t.Fatalf("expected SCIM-deactivated user prompt moved to Removed Users")
	}
}

func containsPromptRepoID(raw, want string) bool {
	for _, id := range splitNonEmpty(raw, ",") {
		if id == want {
			return true
		}
	}
	return false
}

func findEntityFolderByType(db *gorm.DB, folderType string) (*tables.TableFolder, error) {
	var f tables.TableFolder
	if err := db.Where("type = ?", folderType).First(&f).Error; err != nil {
		return nil, err
	}
	return &f, nil
}

func TestApproveUserSyncsGovernanceAndTeamMemberStatusGuard(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	govMgr := newRegressionGovMgr()

	sh := NewSessionHandler(store, nil, govMgr)
	gh, err := NewGovernanceHandler(govMgr, store, nil)
	if err != nil {
		t.Fatalf("NewGovernanceHandler: %v", err)
	}
	_, adminTok := seedApprovedUserAndSession(t, store, "gov_admin", "admin", "")

	now := time.Now().UTC()
	team := &tables.TableTeam{ID: "team-status-guard", Name: "Status Guard Team", CreatedAt: now, UpdatedAt: now}
	if err := store.CreateTeam(ctx, team); err != nil {
		t.Fatalf("CreateTeam: %v", err)
	}

	budget := &tables.TableBudget{
		ID:            "bud-reapprove",
		MaxLimit:      50,
		CurrentUsage:  12,
		ResetDuration: "1M",
		LastReset:     now,
		CreatedAt:     now,
		UpdatedAt:     now,
	}
	if err := store.CreateBudget(ctx, budget); err != nil {
		t.Fatalf("CreateBudget: %v", err)
	}
	rejectedUser := &tables.TableUser{
		ID:        "u-rejected-" + uuid.NewString()[:8],
		Username:  "reapprove_user",
		Email:     "reapprove@example.com",
		Password:  "hash",
		Role:      "user",
		Status:    tables.UserStatusRejected,
		Budget:    50,
		BudgetID:  &budget.ID,
		CreatedAt: now,
		UpdatedAt: now,
	}
	if err := store.CreateUser(ctx, rejectedUser); err != nil {
		t.Fatalf("CreateUser: %v", err)
	}

	// Non-approved user cannot be added to a team.
	memberBody, _ := json.Marshal(map[string]string{"user_id": rejectedUser.ID})
	addRejectedCtx := newRegHTTPCtx("POST", "/api/governance/teams/"+team.ID+"/members", memberBody)
	addRejectedCtx.SetUserValue("team_id", team.ID)
	gh.addTeamMember(addRejectedCtx)
	if addRejectedCtx.Response.StatusCode() != fasthttp.StatusConflict {
		t.Fatalf("expected 409 adding rejected user to team, got %d (%s)", addRejectedCtx.Response.StatusCode(), addRejectedCtx.Response.Body())
	}

	// Approving the user syncs their governance memory and allows team membership.
	approveCtx := newRegHTTPCtx("POST", "/api/session/users/"+rejectedUser.ID+"/approve", nil)
	approveCtx.SetUserValue("id", rejectedUser.ID)
	approveCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	sh.approveUser(approveCtx)
	if approveCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("approveUser failed: %d (%s)", approveCtx.Response.StatusCode(), approveCtx.Response.Body())
	}
	if govMgr.syncedUsers[rejectedUser.ID] == nil || govMgr.syncedUsers[rejectedUser.ID].ID != budget.ID {
		t.Fatalf("expected approveUser to sync user budget %s into memory, got %+v", budget.ID, govMgr.syncedUsers[rejectedUser.ID])
	}

	addApprovedCtx := newRegHTTPCtx("POST", "/api/governance/teams/"+team.ID+"/members", memberBody)
	addApprovedCtx.SetUserValue("team_id", team.ID)
	gh.addTeamMember(addApprovedCtx)
	if addApprovedCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("expected approved user to join team cleanly, got %d (%s)", addApprovedCtx.Response.StatusCode(), addApprovedCtx.Response.Body())
	}
}

func TestBusinessUnitLiveUsageOverlayAndDeleteEviction(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	ws, ok := configstore.AsWorkspaceStore(store)
	if !ok || ws == nil {
		t.Fatalf("WorkspaceStore unavailable")
	}

	buID := "bu-live-" + uuid.NewString()[:8]
	tokLimit := int64(1000)
	reqLimit := int64(50)
	govMgr := newRegressionGovMgr()
	govMgr.govData = &governance.GovernanceData{
		Budgets: map[string]*tables.TableBudget{
			"bu_" + buID: {
				ID:           "bu_" + buID,
				MaxLimit:     100,
				CurrentUsage: 42.5,
			},
		},
		RateLimits: map[string]*tables.TableRateLimit{
			"bu_rl_" + buID: {
				ID:                  "bu_rl_" + buID,
				TokenMaxLimit:       &tokLimit,
				TokenCurrentUsage:   321,
				RequestMaxLimit:     &reqLimit,
				RequestCurrentUsage: 7,
			},
		},
	}

	wh := NewWorkspaceHandler(&lib.Config{ConfigStore: store}, govMgr)
	now := time.Now().UTC()
	bu := &tables.TableBusinessUnit{
		ID:   buID,
		Name: "Platform Unit",
		ParsedBudget: map[string]any{
			"max_limit":      100.0,
			"current_usage":  0.0,
			"reset_duration": "1M",
		},
		ParsedRateLimit: map[string]any{
			"token_max_limit":        1000.0,
			"token_current_usage":    0.0,
			"token_reset_duration":   "1h",
			"request_max_limit":      50.0,
			"request_current_usage":  0.0,
			"request_reset_duration": "1h",
		},
		CreatedAt: now,
		UpdatedAt: now,
	}
	if err := ws.CreateBusinessUnit(ctx, bu); err != nil {
		t.Fatalf("CreateBusinessUnit: %v", err)
	}

	listCtx := newRegHTTPCtx("GET", "/api/governance/business-units?all=true", nil)
	wh.listBusinessUnits(listCtx)
	if listCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("listBusinessUnits failed: %d (%s)", listCtx.Response.StatusCode(), listCtx.Response.Body())
	}
	var listResp struct {
		BusinessUnits []struct {
			ID     string         `json:"id"`
			Budget map[string]any `json:"budget"`
			Rate   map[string]any `json:"rate_limit"`
		} `json:"business_units"`
	}
	if err := json.Unmarshal(listCtx.Response.Body(), &listResp); err != nil {
		t.Fatalf("unmarshal listBusinessUnits: %v", err)
	}
	if len(listResp.BusinessUnits) != 1 || listResp.BusinessUnits[0].Budget["current_usage"] != 42.5 {
		t.Fatalf("expected live budget current_usage 42.5 on listBusinessUnits, got %+v", listResp.BusinessUnits)
	}
	if listResp.BusinessUnits[0].Rate["token_current_usage"] != float64(321) || listResp.BusinessUnits[0].Rate["request_current_usage"] != float64(7) {
		t.Fatalf("expected live rate usage on listBusinessUnits, got %+v", listResp.BusinessUnits[0].Rate)
	}

	getCtx := newRegHTTPCtx("GET", "/api/governance/business-units/"+buID, nil)
	getCtx.SetUserValue("id", buID)
	wh.getBusinessUnit(getCtx)
	if getCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("getBusinessUnit failed: %d (%s)", getCtx.Response.StatusCode(), getCtx.Response.Body())
	}
	var getResp struct {
		Budget map[string]any `json:"budget"`
	}
	if err := json.Unmarshal(getCtx.Response.Body(), &getResp); err != nil {
		t.Fatalf("unmarshal getBusinessUnit: %v", err)
	}
	if getResp.Budget["current_usage"] != 42.5 {
		t.Fatalf("expected live budget current_usage 42.5 on getBusinessUnit, got %+v", getResp.Budget)
	}

	delCtx := newRegHTTPCtx("DELETE", "/api/governance/business-units/"+buID, nil)
	delCtx.SetUserValue("id", buID)
	wh.deleteBusinessUnit(delCtx)
	if delCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("deleteBusinessUnit failed: %d (%s)", delCtx.Response.StatusCode(), delCtx.Response.Body())
	}
	if len(govMgr.deletedBUs) != 1 || govMgr.deletedBUs[0] != buID || govMgr.reloadedBUIndex == 0 {
		t.Fatalf("expected deleteBusinessUnit to evict BU %s and reload index, got deleted=%+v reloads=%d", buID, govMgr.deletedBUs, govMgr.reloadedBUIndex)
	}
}

func TestResetVKBudgetUsageSkipsBeforeSaveValidation(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	now := time.Now().UTC()

	govMgr := newRegressionGovMgr()
	gh, err := NewGovernanceHandler(govMgr, store, nil)
	if err != nil {
		t.Fatalf("NewGovernanceHandler: %v", err)
	}

	vkID := "vk-" + uuid.NewString()[:8]
	mcID := "mc-" + uuid.NewString()[:8]
	bID := "b-" + uuid.NewString()[:8]
	isActive := true
	if err := store.CreateVirtualKey(ctx, &tables.TableVirtualKey{
		ID:       vkID,
		Name:     "reset-test-vk",
		Value:    *schemas.NewSecretVar("sk-uf-" + uuid.NewString()),
		IsActive: &isActive,
	}); err != nil {
		t.Fatalf("CreateVirtualKey: %v", err)
	}
	if err := store.CreateModelConfig(ctx, &tables.TableModelConfig{
		ID:        mcID,
		ModelName: "*",
		Scope:     tables.ModelConfigScopeVirtualKey,
		ScopeID:   &vkID,
		Budgets: []tables.TableBudget{{
			ID:            bID,
			MaxLimit:      10,
			CurrentUsage:  5.5,
			ResetDuration: "1d",
			LastReset:     now.Add(-time.Hour),
			ModelConfigID: &mcID,
		}},
	}); err != nil {
		t.Fatalf("CreateModelConfig: %v", err)
	}

	req := newRegHTTPCtx("PUT", "/api/governance/virtual-keys/"+vkID, []byte(`{"reset_budget_usage":true}`))
	req.SetUserValue("vk_id", vkID)
	gh.updateVirtualKey(req)
	if req.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("expected 200 resetting VK budget usage, got %d (%s)", req.Response.StatusCode(), req.Response.Body())
	}
	updated, err := store.GetBudget(ctx, bID)
	if err != nil {
		t.Fatalf("GetBudget: %v", err)
	}
	if updated.CurrentUsage != 0 {
		t.Fatalf("expected budget current_usage 0 after reset, got %v", updated.CurrentUsage)
	}
}
