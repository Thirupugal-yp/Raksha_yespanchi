package handlers

import (
	"context"
	"encoding/json"
	"net"
	"testing"
	"time"

	"github.com/glebarez/sqlite"
	"github.com/google/uuid"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

type concurrencyTestStore struct {
	accessTestStore
}

func (s *concurrencyTestStore) GetPromptByID(ctx context.Context, id string) (*tables.TablePrompt, error) {
	var p tables.TablePrompt
	if err := s.db.Where("id = ?", id).First(&p).Error; err != nil {
		return nil, err
	}
	var latest tables.TablePromptVersion
	if err := s.db.Where("prompt_id = ? AND is_latest = ?", id, true).First(&latest).Error; err == nil {
		p.LatestVersion = &latest
	}
	return &p, nil
}

func (s *concurrencyTestStore) GetPromptSessionByID(ctx context.Context, id uint) (*tables.TablePromptSession, error) {
	var sess tables.TablePromptSession
	if err := s.db.Preload("Messages").Where("id = ?", id).First(&sess).Error; err != nil {
		return nil, err
	}
	for i := range sess.Messages {
		if len(sess.Messages[i].Message) == 0 && sess.Messages[i].MessageJSON != "" {
			sess.Messages[i].Message = json.RawMessage(sess.Messages[i].MessageJSON)
		}
	}
	return &sess, nil
}

func (s *concurrencyTestStore) CreatePromptVersion(ctx context.Context, v *tables.TablePromptVersion) error {
	var maxVer int
	_ = s.db.Model(&tables.TablePromptVersion{}).Where("prompt_id = ?", v.PromptID).Select("COALESCE(MAX(version_number), 0)").Scan(&maxVer).Error
	v.VersionNumber = maxVer + 1

	_ = s.db.Model(&tables.TablePromptVersion{}).Where("prompt_id = ?", v.PromptID).Update("is_latest", false).Error
	v.IsLatest = true
	v.CreatedAt = time.Now()
	return s.db.Create(v).Error
}

func (s *concurrencyTestStore) UpdatePromptSession(ctx context.Context, sess *tables.TablePromptSession) error {
	sess.UpdatedAt = time.Now()
	return s.db.Save(sess).Error
}

func (s *concurrencyTestStore) UpdatePrompt(ctx context.Context, prompt *tables.TablePrompt) error {
	prompt.UpdatedAt = time.Now()
	return s.db.Save(prompt).Error
}

func TestPrompts_ConcurrentEditConflict_Detected(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file:"+t.Name()+"?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatalf("failed to open sqlite in memory: %v", err)
	}

	err = db.AutoMigrate(
		&tables.TableFolder{},
		&tables.TablePrompt{},
		&tables.TablePromptVersion{},
		&tables.TablePromptVersionMessage{},
		&tables.TablePromptSession{},
		&tables.TablePromptSessionMessage{},
		&tables.TableUser{},
		&tables.SessionsTable{},
	)
	if err != nil {
		t.Fatalf("auto migrate failed: %v", err)
	}

	store := &concurrencyTestStore{accessTestStore: accessTestStore{db: db}}
	h := NewPromptsHandler(store, nil)

	// 1. Setup Admin user session
	adminToken := "tok_alice_" + uuid.NewString()[:8]
	aliceUser := &tables.TableUser{
		ID:        "uid_alice",
		Username:  "alice",
		Role:      "admin",
		Status:    "approved",
		CreatedAt: time.Now(),
		UpdatedAt: time.Now(),
	}
	db.Create(aliceUser)
	db.Create(&tables.SessionsTable{
		Token:     adminToken,
		Username:  aliceUser.Username,
		Role:      "admin",
		CreatedAt: time.Now(),
		ExpiresAt: time.Now().Add(24 * time.Hour),
	})

	// 2. Create Prompt with Version 1
	promptID := "p_" + uuid.NewString()[:8]
	prompt := &tables.TablePrompt{
		ID:        promptID,
		Name:      "Customer Support Assistant",
		CreatedAt: time.Now(),
		UpdatedAt: time.Now(),
	}
	db.Create(prompt)

	v1 := &tables.TablePromptVersion{
		PromptID:      promptID,
		VersionNumber: 1,
		CommitMessage: "Initial baseline version",
		Provider:      "openai",
		Model:         "gpt-4o",
		IsLatest:      true,
		CreatedAt:     time.Now().Add(-10 * time.Minute),
	}
	db.Create(v1)

	// 3. User Alice opens a playground session based on Version 1
	sess := &tables.TablePromptSession{
		PromptID:  promptID,
		VersionID: &v1.ID,
		Name:      "Alice work branch",
		UserID:    aliceUser.ID,
		Provider:  "openai",
		Model:     "gpt-4o",
		CreatedAt: time.Now(),
		UpdatedAt: time.Now(),
		Messages: []tables.TablePromptSessionMessage{
			{PromptID: promptID, Message: json.RawMessage(`{"role":"user","content":"Alice edits here"}`)},
		},
	}
	db.Create(sess)

	// 4. Meanwhile, User Bob publishes Version 2 ("Bob security overhaul")
	v2 := &tables.TablePromptVersion{
		PromptID:      promptID,
		VersionNumber: 2,
		CommitMessage: "Bob security overhaul",
		Provider:      "openai",
		Model:         "gpt-4o",
		IsLatest:      true,
		CreatedAt:     time.Now(),
	}
	_ = store.CreatePromptVersion(context.Background(), v2)

	// 5. Alice attempts to commit her session without knowing Bob published Version 2.
	// BaseVersionID is v1.ID.
	reqBody, _ := json.Marshal(CommitSessionRequest{
		CommitMessage: "Alice fine-tuning",
		BaseVersionID: &v1.ID,
		Force:         false,
	})

	ctx := &fasthttp.RequestCtx{}
	ctx.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("127.0.0.1"), Port: 80}, nil)
	ctx.Request.Header.SetMethod("POST")
	ctx.SetUserValue(schemas.GatewayContextKeySessionToken, adminToken)
	ctx.SetUserValue("id", "1")
	ctx.Request.SetBody(reqBody)

	h.commitSession(ctx)

	// 6. Assert that commit was rejected with 409 Conflict
	if ctx.Response.StatusCode() != fasthttp.StatusConflict {
		t.Fatalf("expected status 409 Conflict, got %d. Body: %s", ctx.Response.StatusCode(), string(ctx.Response.Body()))
	}

	var conflictResp struct {
		StatusCode int `json:"status_code"`
		Error      struct {
			Message string `json:"message"`
			Code    string `json:"code"`
		} `json:"error"`
		Conflict struct {
			BaseVersionID       *uint  `json:"base_version_id"`
			LatestVersionID     uint   `json:"latest_version_id"`
			LatestVersionNumber int    `json:"latest_version_number"`
			LatestCommitMessage string `json:"latest_commit_message"`
		} `json:"conflict"`
	}
	if err := json.Unmarshal(ctx.Response.Body(), &conflictResp); err != nil {
		t.Fatalf("failed to decode conflict response: %v", err)
	}

	if conflictResp.Error.Code != "CONCURRENT_VERSION_CONFLICT" {
		t.Errorf("expected code CONCURRENT_VERSION_CONFLICT, got %s", conflictResp.Error.Code)
	}
	if conflictResp.Conflict.LatestVersionNumber != 2 {
		t.Errorf("expected latest version number 2, got %d", conflictResp.Conflict.LatestVersionNumber)
	}
	if conflictResp.Conflict.LatestCommitMessage != "Bob security overhaul" {
		t.Errorf("expected latest commit message %q, got %q", "Bob security overhaul", conflictResp.Conflict.LatestCommitMessage)
	}

	// 7. Verify that Alice can resolve with Force: true
	reqForceBody, _ := json.Marshal(CommitSessionRequest{
		CommitMessage: "Alice fine-tuning (intentional overwrite)",
		BaseVersionID: &v1.ID,
		Force:         true,
	})

	ctxForce := &fasthttp.RequestCtx{}
	ctxForce.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("127.0.0.1"), Port: 80}, nil)
	ctxForce.Request.Header.SetMethod("POST")
	ctxForce.SetUserValue(schemas.GatewayContextKeySessionToken, adminToken)
	ctxForce.SetUserValue("id", "1")
	ctxForce.Request.SetBody(reqForceBody)

	h.commitSession(ctxForce)

	if ctxForce.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("expected status 200 OK with force: true, got %d. Body: %s", ctxForce.Response.StatusCode(), string(ctxForce.Response.Body()))
	}

	// Latest version is now Version 3
	latestPrompt, _ := store.GetPromptByID(context.Background(), promptID)
	if latestPrompt.LatestVersion.VersionNumber != 3 {
		t.Errorf("expected latest version 3 after force save, got %d", latestPrompt.LatestVersion.VersionNumber)
	}
}

func TestPrompts_ConcurrentSession_Conflict(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file:"+t.Name()+"?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatalf("failed to open sqlite in memory: %v", err)
	}

	_ = db.AutoMigrate(
		&tables.TableFolder{},
		&tables.TablePrompt{},
		&tables.TablePromptSession{},
		&tables.TablePromptSessionMessage{},
		&tables.TableUser{},
		&tables.SessionsTable{},
	)

	store := &concurrencyTestStore{accessTestStore: accessTestStore{db: db}}
	h := NewPromptsHandler(store, nil)

	adminToken := "tok_admin_" + uuid.NewString()[:8]
	aliceUser := &tables.TableUser{
		ID:        "uid_alice",
		Username:  "alice",
		Role:      "admin",
		Status:    "approved",
		CreatedAt: time.Now(),
		UpdatedAt: time.Now(),
	}
	db.Create(aliceUser)
	db.Create(&tables.SessionsTable{
		Token:     adminToken,
		Username:  aliceUser.Username,
		Role:      "admin",
		CreatedAt: time.Now(),
		ExpiresAt: time.Now().Add(24 * time.Hour),
	})

	sess := &tables.TablePromptSession{
		PromptID:  "prompt_123",
		Name:      "Shared Playground",
		UserID:    aliceUser.ID,
		CreatedAt: time.Now(),
		UpdatedAt: time.Now().Add(5 * time.Second),
	}
	db.Create(sess)

	// Alice tries to update with stale ExpectedUpdatedAt (10 seconds ago)
	staleTime := time.Now().Add(-10 * time.Second)
	reqStale, _ := json.Marshal(UpdateSessionRequest{
		Name:              "Alice update",
		ExpectedUpdatedAt: &staleTime,
		Force:             false,
	})

	ctx := &fasthttp.RequestCtx{}
	ctx.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("127.0.0.1"), Port: 80}, nil)
	ctx.Request.Header.SetMethod("PUT")
	ctx.SetUserValue(schemas.GatewayContextKeySessionToken, adminToken)
	ctx.SetUserValue("id", "1")
	ctx.Request.SetBody(reqStale)

	h.updateSession(ctx)

	if ctx.Response.StatusCode() != fasthttp.StatusConflict {
		t.Fatalf("expected status 409 Conflict, got %d. Body: %s", ctx.Response.StatusCode(), string(ctx.Response.Body()))
	}
}
