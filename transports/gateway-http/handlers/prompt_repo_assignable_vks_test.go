package handlers

import (
	"context"
	"encoding/json"
	"strings"
	"testing"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
)

type assignableResp struct {
	VirtualKeys []assignableVirtualKey `json:"virtual_keys"`
}

func callAssignable(t *testing.T, h *PromptsHandler, token, query string) (int, string, assignableResp) {
	t.Helper()
	req := newRegHTTPCtx("GET", "/api/prompt-repo/assignable-virtual-keys"+query, nil)
	req.Request.Header.SetCookie("token", token)
	h.getAssignableVirtualKeys(req)
	var resp assignableResp
	body := string(req.Response.Body())
	_ = json.Unmarshal(req.Response.Body(), &resp)
	return req.Response.StatusCode(), body, resp
}

func idsOf(keys []assignableVirtualKey) map[string]string {
	out := map[string]string{}
	for _, k := range keys {
		out[k.ID] = k.Source
	}
	return out
}

func TestAssignableVirtualKeys_InheritRestrictAndExtraGrant(t *testing.T) {
	e := newVKTestEnv(t)
	e.customer("c1")
	e.team("t1", "c1", "")
	alice, aliceTok := seedApprovedUserAndSession(t, e.store, "alice", "user", "")
	bob, bobTok := seedApprovedUserAndSession(t, e.store, "bob", "user", "")
	_, adminTok := seedApprovedUserAndSession(t, e.store, "root_admin", "admin", "")
	e.member("t1", alice.ID)

	e.vk("vk-team")
	e.vk("vk-cust")
	e.vk("vk-outside") // not reachable by alice, granted to the prompt by an admin
	e.vk("vk-private") // reachable by nobody
	e.assign(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-team", TeamID: "t1", CreatedAt: e.now, UpdatedAt: e.now})
	e.assign(&tables.TableVirtualKeyCustomer{VirtualKeyID: "vk-cust", CustomerID: "c1", CreatedAt: e.now, UpdatedAt: e.now})

	ctx := context.Background()
	promptID := "prompt-assign-1"
	prompt := &tables.TablePrompt{ID: promptID, Name: "P", UserIDs: alice.ID + "," + bob.ID, CreatedAt: e.now, UpdatedAt: e.now}
	if err := e.store.CreatePrompt(ctx, prompt); err != nil {
		t.Fatalf("CreatePrompt: %v", err)
	}
	version := &tables.TablePromptVersion{
		PromptID: promptID, VersionNumber: 1, Provider: "openai", Model: "gpt-4o", IsLatest: true, CreatedAt: e.now,
		ModelParams: tables.ModelParams{promptExtraVirtualKeysParam: []any{"vk-outside"}},
	}
	if err := e.store.CreatePromptVersion(ctx, version); err != nil {
		t.Fatalf("CreatePromptVersion: %v", err)
	}
	h := NewPromptsHandler(e.store, nil)

	t.Run("member inherits team + customer keys and sees admin extra grant", func(t *testing.T) {
		status, body, resp := callAssignable(t, h, aliceTok, "?prompt_id="+promptID)
		if status != fasthttp.StatusOK {
			t.Fatalf("status %d body %s", status, body)
		}
		assertReach(t, idsOf(resp.VirtualKeys), map[string]string{
			"vk-team": VKReachTeam, "vk-cust": VKReachCustomer, "vk-outside": VKReachPromptGrant,
		})
		if strings.Contains(body, "sk-uf-") {
			t.Fatalf("response leaked a VK secret: %s", body)
		}
	})

	t.Run("member without any assignment only gets the explicit prompt grant", func(t *testing.T) {
		_, body, resp := callAssignable(t, h, bobTok, "?prompt_id="+promptID)
		assertReach(t, idsOf(resp.VirtualKeys), map[string]string{"vk-outside": VKReachPromptGrant})
		if strings.Contains(body, "sk-uf-") {
			t.Fatalf("response leaked a VK secret: %s", body)
		}
	})

	t.Run("prompt VK list narrows the result", func(t *testing.T) {
		narrow := &tables.TablePromptVersion{
			PromptID: promptID, VersionNumber: 2, Provider: "openai", Model: "gpt-4o", IsLatest: true, CreatedAt: e.now,
			ModelParams: tables.ModelParams{
				promptExtraVirtualKeysParam:   []any{"vk-outside"},
				"prompt_allowed_virtual_keys": []any{"vk-team", "vk-outside"},
			},
		}
		if err := e.store.CreatePromptVersion(ctx, narrow); err != nil {
			t.Fatalf("CreatePromptVersion v2: %v", err)
		}
		_, _, resp := callAssignable(t, h, aliceTok, "?prompt_id="+promptID)
		assertReach(t, idsOf(resp.VirtualKeys), map[string]string{"vk-team": VKReachTeam, "vk-outside": VKReachPromptGrant})
	})

	t.Run("admin sees every usable key", func(t *testing.T) {
		_, _, resp := callAssignable(t, h, adminTok, "")
		if len(resp.VirtualKeys) != 4 {
			t.Fatalf("admin expected 4 keys, got %d", len(resp.VirtualKeys))
		}
	})

	t.Run("IDOR: member cannot read a prompt they cannot access", func(t *testing.T) {
		other := &tables.TablePrompt{ID: "prompt-other", Name: "Other", UserIDs: "someone-else", CreatedAt: e.now, UpdatedAt: e.now}
		if err := e.store.CreatePrompt(ctx, other); err != nil {
			t.Fatalf("CreatePrompt: %v", err)
		}
		status, _, _ := callAssignable(t, h, aliceTok, "?prompt_id=prompt-other")
		if status != fasthttp.StatusForbidden {
			t.Fatalf("expected 403, got %d", status)
		}
	})

	t.Run("no session is rejected", func(t *testing.T) {
		status, _, _ := callAssignable(t, h, "", "")
		if status != fasthttp.StatusUnauthorized {
			t.Fatalf("expected 401, got %d", status)
		}
	})

	t.Run("member sees the VK dollar budget stored on the model config", func(t *testing.T) {
		mcID := "mc-vk-team"
		vkID := "vk-team"
		if err := e.store.CreateModelConfig(ctx, &tables.TableModelConfig{
			ID:        mcID,
			ModelName: tables.ModelConfigAllModels,
			Scope:     tables.ModelConfigScopeVirtualKey,
			ScopeID:   &vkID,
			Budgets: []tables.TableBudget{{
				ID:            "b-vk-team",
				MaxLimit:      3,
				CurrentUsage:  0.25,
				ResetDuration: "1d",
				LastReset:     e.now,
				ModelConfigID: &mcID,
			}},
		}); err != nil {
			t.Fatalf("CreateModelConfig: %v", err)
		}
		status, body, resp := callAssignable(t, h, aliceTok, "")
		if status != fasthttp.StatusOK {
			t.Fatalf("status %d body %s", status, body)
		}
		var found *assignableVirtualKey
		for i := range resp.VirtualKeys {
			if resp.VirtualKeys[i].ID == vkID {
				found = &resp.VirtualKeys[i]
				break
			}
		}
		if found == nil {
			t.Fatalf("vk-team missing from assignable keys: %s", body)
		}
		if len(found.Budgets) != 1 || found.Budgets[0].MaxLimit != 3 || found.Budgets[0].CurrentUsage != 0.25 {
			t.Fatalf("vk-team budgets = %+v, want max 3 usage 0.25", found.Budgets)
		}
	})
}
