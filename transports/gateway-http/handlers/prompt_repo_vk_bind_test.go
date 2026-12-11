package handlers

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/google/uuid"
)

func TestBindMemberVirtualKey_ExtraGrantRestrictAndNoKey(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	now := time.Now().UTC()
	active := true

	mkVK := func(name string) (*tables.TableVirtualKey, string) {
		secret := "sk-uf-" + name + "-" + uuid.NewString()[:8]
		vk := &tables.TableVirtualKey{
			ID: "vk-" + name, Name: name, Value: *schemas.NewSecretVar(secret),
			IsActive: &active, CreatedAt: now, UpdatedAt: now,
		}
		if err := store.CreateVirtualKey(ctx, vk); err != nil {
			t.Fatalf("CreateVirtualKey %s: %v", name, err)
		}
		return vk, secret
	}
	own, ownSecret := mkVK("own")
	extra, extraSecret := mkVK("extra")
	_, _ = mkVK("stranger")

	member, memberTok := seedApprovedUserAndSession(t, store, "bind_member", "user", own.ID)
	noKey, noKeyTok := seedApprovedUserAndSession(t, store, "bind_nokey", "user", "")

	promptID := "prompt-" + uuid.NewString()[:8]
	if err := store.CreatePrompt(ctx, &tables.TablePrompt{
		ID: promptID, Name: "P", UserIDs: member.ID + "," + noKey.ID, CreatedAt: now, UpdatedAt: now,
	}); err != nil {
		t.Fatalf("CreatePrompt: %v", err)
	}
	if err := store.CreatePromptVersion(ctx, &tables.TablePromptVersion{
		PromptID: promptID, VersionNumber: 1, Provider: "openai", Model: "gpt-4o", IsLatest: true,
		ModelParams: tables.ModelParams{
			// Restrict list only names "own"; "extra" is an admin grant and stays usable.
			"prompt_allowed_virtual_keys": []any{own.ID},
			promptExtraVirtualKeysParam:   []any{extra.ID},
		},
		CreatedAt: now,
	}); err != nil {
		t.Fatalf("CreatePromptVersion: %v", err)
	}

	am, err := InitAuthMiddleware(store, nil, nil)
	if err != nil {
		t.Fatalf("InitAuthMiddleware: %v", err)
	}
	body := []byte(`{"prompt_id":"` + promptID + `","model":"openai/gpt-4o"}`)
	run := func(tok, vkID string) (string, string) {
		req := newRegHTTPCtx("POST", "/v1/chat/completions", body)
		req.Request.Header.SetCookie("token", tok)
		if vkID != "" {
			req.Request.Header.Set(headerVirtualKeyID, vkID)
		}
		msg := am.enrichInferenceFromDashboardSession(req)
		return msg, string(req.Request.Header.Peek("Authorization"))
	}

	if msg, auth := run(memberTok, own.ID); msg != "" || auth != "Bearer "+ownSecret {
		t.Fatalf("inherited key: msg=%q auth=%q", msg, auth)
	}
	if msg, auth := run(memberTok, extra.ID); msg != "" || auth != "Bearer "+extraSecret {
		t.Fatalf("admin-granted extra key must be usable: msg=%q auth=%q", msg, auth)
	}
	if msg, _ := run(memberTok, "vk-stranger"); msg == "" {
		t.Fatalf("a key that is neither inherited nor granted must be rejected")
	}
	// A member with no inherited key still gets the prompt's extra grant, but only by choosing it.
	if msg, auth := run(noKeyTok, extra.ID); msg != "" || auth != "Bearer "+extraSecret {
		t.Fatalf("extra grant for member without own key: msg=%q auth=%q", msg, auth)
	}
	// Without a key and without a grant on a prompt that has none: blocked (VK-only, no fallback).
	bare := newRegHTTPCtx("POST", "/v1/chat/completions", []byte(`{"model":"openai/gpt-4o"}`))
	bare.Request.Header.SetCookie("token", noKeyTok)
	if msg := am.enrichInferenceFromDashboardSession(bare); msg == "" {
		t.Fatalf("a member with no Virtual Key must be blocked")
	}

	// Gateway-side re-validation of the injected key (enforceCommittedPromptModelForMember).
	enforce := newRegHTTPCtx("POST", "/v1/chat/completions", body)
	enforce.Request.Header.SetCookie("token", noKeyTok)
	enforce.Request.Header.Set("Authorization", "Bearer "+extraSecret)
	if msg := am.enforceCommittedPromptModelForMember(enforce); msg != "" {
		t.Fatalf("granted extra key must pass committed-prompt enforcement, got %q", msg)
	}
	enforceBad := newRegHTTPCtx("POST", "/v1/chat/completions", body)
	enforceBad.Request.Header.SetCookie("token", noKeyTok)
	enforceBad.Request.Header.Set("Authorization", "Bearer "+ownSecret)
	if msg := am.enforceCommittedPromptModelForMember(enforceBad); msg == "" {
		t.Fatalf("a key the member does not inherit must be rejected")
	}
}
