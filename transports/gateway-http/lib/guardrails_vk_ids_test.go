package lib

import (
	"context"
	"testing"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
)

type guardrailVKStore struct {
	configstore.ConfigStore
}

func (guardrailVKStore) GetVirtualKeyByValue(_ context.Context, v string) (*tables.TableVirtualKey, error) {
	if v == "sk-uf-known" {
		return &tables.TableVirtualKey{ID: "vk-1"}, nil
	}
	return nil, configstore.ErrNotFound
}

func TestNormalizeGuardrailRuleVKs(t *testing.T) {
	cfg := &Config{ConfigStore: guardrailVKStore{}}
	payload := &GuardrailsConfig{GuardrailRules: []GuardrailRule{
		{Name: "r", VirtualKeyIDs: []string{"sk-uf-known", "vk-1", " vk-2 ", ""}},
	}}
	if _, err := NormalizeGuardrailRuleVKs(context.Background(), cfg, payload, true); err != nil {
		t.Fatal(err)
	}
	got := payload.GuardrailRules[0].VirtualKeyIDs
	if len(got) != 2 || got[0] != "vk-1" || got[1] != "vk-2" {
		t.Fatalf("got %v, want [vk-1 vk-2]", got)
	}
	bad := &GuardrailsConfig{GuardrailRules: []GuardrailRule{{Name: "r", VirtualKeyIDs: []string{"sk-uf-nope"}}}}
	if _, err := NormalizeGuardrailRuleVKs(context.Background(), cfg, bad, true); err == nil {
		t.Fatal("unknown secret must be rejected")
	}
	// Startup migration keeps an unresolvable entry so the rule never widens to all keys.
	legacy := &GuardrailsConfig{GuardrailRules: []GuardrailRule{{Name: "r", VirtualKeyIDs: []string{"sk-uf-nope"}}}}
	if _, err := NormalizeGuardrailRuleVKs(context.Background(), cfg, legacy, false); err != nil || len(legacy.GuardrailRules[0].VirtualKeyIDs) != 1 {
		t.Fatalf("legacy entry must stay scoped: %v %v", err, legacy.GuardrailRules[0].VirtualKeyIDs)
	}
}
