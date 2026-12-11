package handlers

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/google/uuid"
)

func TestNormalizePromptModelParams(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()
	now := time.Now().UTC()
	active := true
	mk := func(id string) (*tables.TableVirtualKey, string) {
		secret := "sk-uf-" + id + "-" + uuid.NewString()[:6]
		vk := &tables.TableVirtualKey{ID: id, Name: id, Value: *schemas.NewSecretVar(secret), IsActive: &active, CreatedAt: now, UpdatedAt: now}
		if err := store.CreateVirtualKey(ctx, vk); err != nil {
			t.Fatal(err)
		}
		return vk, secret
	}
	own, ownSecret := mk("vk-own")
	other, _ := mk("vk-other")
	granted, _ := mk("vk-granted")
	member, _ := seedApprovedUserAndSession(t, store, "norm_member", "user", own.ID)

	t.Run("direct key fields are stripped", func(t *testing.T) {
		out, err := normalizePromptModelParams(ctx, store, member.ID, false,
			tables.ModelParams{"api_key_id": "k1", "prompt_allowed_api_keys": []any{"k1"}, "temperature": 0.5}, nil)
		if err != nil {
			t.Fatal(err)
		}
		if _, ok := out["api_key_id"]; ok {
			t.Fatal("api_key_id survived")
		}
		if _, ok := out["prompt_allowed_api_keys"]; ok {
			t.Fatal("prompt_allowed_api_keys survived")
		}
		if out["temperature"] != 0.5 {
			t.Fatal("unrelated params must be preserved")
		}
	})

	t.Run("VK secret becomes an id and never persists", func(t *testing.T) {
		out, err := normalizePromptModelParams(ctx, store, member.ID, false,
			tables.ModelParams{"virtual_key_id": ownSecret, "prompt_allowed_virtual_keys": []any{ownSecret}}, nil)
		if err != nil {
			t.Fatal(err)
		}
		raw, _ := json.Marshal(out)
		if strings.Contains(string(raw), "sk-uf-") || out["virtual_key_id"] != own.ID {
			t.Fatalf("secret leaked into saved config: %s", raw)
		}
	})

	t.Run("member cannot select a key they cannot reach", func(t *testing.T) {
		_, err := normalizePromptModelParams(ctx, store, member.ID, false, tables.ModelParams{"virtual_key_id": other.ID}, nil)
		if _, ok := err.(*promptParamsError); !ok {
			t.Fatalf("expected client error, got %v", err)
		}
		// carried over unchanged from the stored config: allowed (runtime still re-checks)
		if _, err := normalizePromptModelParams(ctx, store, member.ID, false,
			tables.ModelParams{"virtual_key_id": other.ID}, tables.ModelParams{"virtual_key_id": other.ID}); err != nil {
			t.Fatalf("unchanged selection must pass: %v", err)
		}
	})

	t.Run("extra grants are admin-only", func(t *testing.T) {
		// member tries to grant themselves a key
		out, err := normalizePromptModelParams(ctx, store, member.ID, false,
			tables.ModelParams{promptExtraVirtualKeysParam: []any{granted.ID}}, nil)
		if err != nil {
			t.Fatal(err)
		}
		if _, ok := out[promptExtraVirtualKeysParam]; ok {
			t.Fatal("member must not be able to add extra grants")
		}
		// member cannot widen or wipe what the admin stored
		out, _ = normalizePromptModelParams(ctx, store, member.ID, false,
			tables.ModelParams{promptExtraVirtualKeysParam: []any{granted.ID, other.ID}},
			tables.ModelParams{promptExtraVirtualKeysParam: []any{granted.ID}})
		if list, _ := json.Marshal(out[promptExtraVirtualKeysParam]); string(list) != `["vk-granted"]` {
			t.Fatalf("member edit must keep admin baseline, got %s", list)
		}
		// the stored grant makes the key selectable for the member
		if _, err := normalizePromptModelParams(ctx, store, member.ID, false,
			tables.ModelParams{"virtual_key_id": granted.ID},
			tables.ModelParams{promptExtraVirtualKeysParam: []any{granted.ID}}); err != nil {
			t.Fatalf("granted key must be selectable: %v", err)
		}
		// admin may grant; unknown ids and wildcards are rejected/dropped
		out, err = normalizePromptModelParams(ctx, store, "admin-id", true,
			tables.ModelParams{promptExtraVirtualKeysParam: []any{granted.ID, "vk-missing"}}, nil)
		if err != nil {
			t.Fatal(err)
		}
		if list, _ := json.Marshal(out[promptExtraVirtualKeysParam]); string(list) != `["vk-granted"]` {
			t.Fatalf("admin grant should drop unknown ids, got %s", list)
		}
		if _, err := normalizePromptModelParams(ctx, store, "admin-id", true,
			tables.ModelParams{promptExtraVirtualKeysParam: []any{"*"}}, nil); err == nil {
			t.Fatal("wildcard extra grant must be rejected")
		}
	})

	t.Run("size cap", func(t *testing.T) {
		big := tables.ModelParams{"blob": strings.Repeat("x", maxPromptModelParamsBytes+10)}
		if _, err := normalizePromptModelParams(ctx, store, member.ID, false, big, nil); err == nil {
			t.Fatal("oversized params must be rejected")
		}
	})
}
