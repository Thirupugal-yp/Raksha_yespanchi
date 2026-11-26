package prompts

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

type fakePinStore struct {
	prompts     []configstoreTables.TablePrompt
	versions    []configstoreTables.TablePromptVersion
	virtualKeys map[string]*configstoreTables.TableVirtualKey
}

func (f *fakePinStore) GetPrompts(_ context.Context, _ *string) ([]configstoreTables.TablePrompt, error) {
	return f.prompts, nil
}

func (f *fakePinStore) GetAllPromptVersions(_ context.Context) ([]configstoreTables.TablePromptVersion, error) {
	return f.versions, nil
}

func (f *fakePinStore) GetVirtualKey(_ context.Context, id string) (*configstoreTables.TableVirtualKey, error) {
	return f.virtualKeys[id], nil
}

func newActiveVK(id, secret string, active bool) *configstoreTables.TableVirtualKey {
	return &configstoreTables.TableVirtualKey{
		ID:       id,
		Name:     id,
		Value:    *schemas.NewSecretVar(secret),
		IsActive: &active,
	}
}

func TestPreRequestHook_ResolvesPromptVirtualKeyUUIDNonDestructively(t *testing.T) {
	store := &fakePinStore{
		prompts: []configstoreTables.TablePrompt{
			{ID: "p1", Name: "Pinned Prompt"},
		},
		versions: []configstoreTables.TablePromptVersion{
			{
				PromptID:      "p1",
				VersionNumber: 1,
				Model:         "gpt-4o",
				ModelParams: configstoreTables.ModelParams{
					"virtual_key_id": "vk-uuid-1",
					"temperature":    0.25,
				},
				Messages: []configstoreTables.TablePromptVersionMessage{
					{Message: []byte(`{"role":"system","content":"You are helpful."}`)},
				},
			},
		},
		virtualKeys: map[string]*configstoreTables.TableVirtualKey{
			"vk-uuid-1": newActiveVK("vk-uuid-1", "sk-uf-secret-vk", true),
		},
	}

	rawPlugin, err := Init(context.Background(), store, nil)
	if err != nil {
		t.Fatalf("Init: %v", err)
	}
	plugin := rawPlugin.(*Plugin)

	ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
	ctx.BlockRestrictedWrites()
	req := &schemas.GatewayRequest{
		RequestType: schemas.ChatCompletionRequest,
		ChatRequest: &schemas.GatewayChatRequest{
			Model: "gpt-4o",
			Input: []schemas.ChatMessage{{Role: schemas.ChatMessageRoleUser}},
			Params: &schemas.ChatParameters{
				ExtraParams: map[string]any{
					"prompt_id":      "p1",
					"prompt_version": 1,
				},
			},
		},
	}

	if err := plugin.PreRequestHook(ctx, req); err != nil {
		t.Fatalf("PreRequestHook: %v", err)
	}

	if got, _ := ctx.Value(schemas.GatewayContextKeyPromptPinnedVirtualKey).(string); got != "sk-uf-secret-vk" {
		t.Fatalf("PromptPinnedVirtualKey = %q, want sk-uf-secret-vk", got)
	}
	if req.ChatRequest.Params.ExtraParams["prompt_id"] != "p1" || req.ChatRequest.Params.ExtraParams["prompt_version"] != 1 {
		t.Fatalf("PreRequestHook must not consume ExtraParams before PreLLMHook: %#v", req.ChatRequest.Params.ExtraParams)
	}

	ctx.UnblockRestrictedWrites()
	outReq, _, err := plugin.PreLLMHook(ctx, req)
	if err != nil {
		t.Fatalf("PreLLMHook: %v", err)
	}
	if len(outReq.ChatRequest.Input) != 2 || outReq.ChatRequest.Input[0].Role != schemas.ChatMessageRoleSystem {
		t.Fatalf("expected PreLLMHook to prepend prompt system message using preserved ExtraParams, got %#v", outReq.ChatRequest.Input)
	}
}

func TestPreRequestHook_FiltersSentinelsInactiveVKsAndPinsAPIKey(t *testing.T) {
	vSentinel := configstoreTables.TablePromptVersion{
		PromptID:      "p-sentinel",
		VersionNumber: 1,
		ModelParams: configstoreTables.ModelParams{
			"virtual_key_id": "__auto__",
			"api_key_id":     "key-uuid-1",
		},
	}
	vInactive := configstoreTables.TablePromptVersion{
		PromptID:      "p-inactive",
		VersionNumber: 1,
		ModelParams: configstoreTables.ModelParams{
			"virtual_key_id": "vk-off",
			"api_key_id":     "__none__",
		},
	}
	vDirect := configstoreTables.TablePromptVersion{
		PromptID:      "p-direct",
		VersionNumber: 1,
		ModelParams: configstoreTables.ModelParams{
			"virtual_key_id": "sk-uf-inline-secret",
			"api_key_id":     "key-should-not-win",
		},
	}
	store := &fakePinStore{
		prompts: []configstoreTables.TablePrompt{
			{ID: "p-sentinel", Name: "Sentinel", LatestVersion: &vSentinel},
			{ID: "p-inactive", Name: "InactiveVK", LatestVersion: &vInactive},
			{ID: "p-direct", Name: "DirectSecret", LatestVersion: &vDirect},
		},
		versions: []configstoreTables.TablePromptVersion{vSentinel, vInactive, vDirect},
		virtualKeys: map[string]*configstoreTables.TableVirtualKey{
			"vk-off": newActiveVK("vk-off", "sk-uf-off", false),
		},
	}

	rawPlugin, err := Init(context.Background(), store, nil)
	if err != nil {
		t.Fatalf("Init: %v", err)
	}
	plugin := rawPlugin.(*Plugin)

	t.Run("sentinel VK falls back to valid api_key_id", func(t *testing.T) {
		ctx := newResolverCtx(map[schemas.GatewayContextKey]any{PromptIDKey: "p-sentinel"})
		_ = plugin.PreRequestHook(ctx, &schemas.GatewayRequest{})
		if vk, _ := ctx.Value(schemas.GatewayContextKeyPromptPinnedVirtualKey).(string); vk != "" {
			t.Fatalf("expected no VK pin for __auto__, got %q", vk)
		}
		if keyID, _ := ctx.Value(schemas.GatewayContextKeyPromptPinnedAPIKeyID).(string); keyID != "key-uuid-1" {
			t.Fatalf("expected PromptPinnedAPIKeyID = key-uuid-1, got %q", keyID)
		}
	})

	t.Run("inactive VK and __none__ api_key_id leave both unset", func(t *testing.T) {
		ctx := newResolverCtx(map[schemas.GatewayContextKey]any{PromptIDKey: "p-inactive"})
		_ = plugin.PreRequestHook(ctx, &schemas.GatewayRequest{})
		if vk, _ := ctx.Value(schemas.GatewayContextKeyPromptPinnedVirtualKey).(string); vk != "" {
			t.Fatalf("expected inactive VK ignored, got %q", vk)
		}
		if keyID, _ := ctx.Value(schemas.GatewayContextKeyPromptPinnedAPIKeyID).(string); keyID != "" {
			t.Fatalf("expected __none__ api_key_id ignored, got %q", keyID)
		}
	})

	t.Run("direct sk-uf secret wins without DB lookup and skips api_key_id", func(t *testing.T) {
		ctx := newResolverCtx(map[schemas.GatewayContextKey]any{PromptIDKey: "p-direct"})
		_ = plugin.PreRequestHook(ctx, &schemas.GatewayRequest{})
		if vk, _ := ctx.Value(schemas.GatewayContextKeyPromptPinnedVirtualKey).(string); vk != "sk-uf-inline-secret" {
			t.Fatalf("PromptPinnedVirtualKey = %q, want sk-uf-inline-secret", gotVK(vk))
		}
		if keyID, _ := ctx.Value(schemas.GatewayContextKeyPromptPinnedAPIKeyID).(string); keyID != "" {
			t.Fatalf("expected api_key_id skipped when VK pinned, got %q", keyID)
		}
	})
}

func gotVK(s string) string { return s }
