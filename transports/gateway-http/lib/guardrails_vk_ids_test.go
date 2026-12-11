package handlers

import (
	"context"
	"testing"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/transports/gateway-http/lib"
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
	cfg := &lib.Config{ConfigStore: guardrailVKStore{}}
	payload := &lib.GuardrailsConfig{GuardrailRules: []lib.GuardrailRule{
		{Name: "r", VirtualKeyIDs: []string{"sk-uf-known", "vk-1", " vk-2 ", ""}},
	}}
	if err := normalizeGuardrailRuleVKs(context.Background(), cfg, payload); err != nil {
		t.Fatal(err)
	}
	got := payload.GuardrailRules[0].VirtualKeyIDs
	if len(got) != 2 || got[0] != "vk-1" || got[1] != "vk-2" {
		t.Fatalf("got %v, want [vk-1 vk-2]", got)
	}
	bad := &lib.GuardrailsConfig{GuardrailRules: []lib.GuardrailRule{{Name: "r", VirtualKeyIDs: []string{"sk-uf-nope"}}}}
	if err := normalizeGuardrailRuleVKs(context.Background(), cfg, bad); err == nil {
		t.Fatal("unknown secret must be rejected")
	}
}
