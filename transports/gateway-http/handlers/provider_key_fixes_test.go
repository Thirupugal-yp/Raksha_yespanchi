package handlers

import (
	"context"
	"net/http"
	"path/filepath"
	"testing"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

type noopModelsManager struct {
	reloadCalls int
}

func (m *noopModelsManager) ReloadProvider(_ context.Context, _ schemas.ModelProvider) (*tables.TableProvider, error) {
	m.reloadCalls++
	return nil, nil
}
func (m *noopModelsManager) RemoveProvider(_ context.Context, _ schemas.ModelProvider) error {
	return nil
}
func (m *noopModelsManager) GetModelsForProvider(_ schemas.ModelProvider) []string           { return nil }
func (m *noopModelsManager) GetUnfilteredModelsForProvider(_ schemas.ModelProvider) []string { return nil }
func (m *noopModelsManager) UpsertModelPricingAttributes(_ context.Context, _ []ModelPricingAttributesEntry) error {
	return nil
}
func (m *noopModelsManager) OnKeyAdded(_ context.Context, _ schemas.ModelProvider, _ schemas.Key) error {
	return nil
}
func (m *noopModelsManager) OnKeyUpdated(_ context.Context, _ schemas.ModelProvider, _ schemas.Key) error {
	return nil
}
func (m *noopModelsManager) OnKeyDeleted(_ context.Context, _ schemas.ModelProvider, _ string) error {
	return nil
}

func newProviderTestConfig(t *testing.T, withDB bool) (*ProviderHandler, *lib.Config, *noopModelsManager) {
	t.Helper()
	SetLogger(&testMockLogger{})
	lib.SetLogger(&testMockLogger{})
	var cs configstore.ConfigStore
	if withDB {
		ctx := context.Background()
		store, err := configstore.NewConfigStore(ctx, &configstore.Config{
			Enabled: true,
			Type:    configstore.ConfigStoreTypeSQLite,
			Config:  &configstore.SQLiteConfig{Path: filepath.Join(t.TempDir(), "providers.db")},
		}, &testMockLogger{})
		if err != nil {
			t.Fatalf("NewConfigStore: %v", err)
		}
		t.Cleanup(func() { _ = store.Close(ctx) })
		cs = store
	}
	cfg := &lib.Config{
		ConfigStore: cs,
		Providers:   make(map[schemas.ModelProvider]configstore.ProviderConfig),
	}
	mgr := &noopModelsManager{}
	h := NewProviderHandler(mgr, cfg, nil)
	return h, cfg, mgr
}

func TestCreateProviderKeyValidationAndSecretRefs(t *testing.T) {
	ctx := context.Background()
	h, cfg, _ := newProviderTestConfig(t, true)

	for _, p := range []struct {
		name   schemas.ModelProvider
		custom *schemas.CustomProviderConfig
	}{
		{name: schemas.OpenAI},
		{name: schemas.Azure},
		{name: schemas.Vertex},
		{name: schemas.VLLM},
		{name: schemas.Bedrock},
		{name: schemas.Ollama},
		{name: "custom-bedrock", custom: &schemas.CustomProviderConfig{BaseProviderType: schemas.Bedrock}},
	} {
		if err := cfg.AddProvider(ctx, p.name, configstore.ProviderConfig{CustomProviderConfig: p.custom}); err != nil {
			t.Fatalf("AddProvider(%s): %v", p.name, err)
		}
	}

	callCreate := func(provider, body string) *fasthttp.RequestCtx {
		rc := &fasthttp.RequestCtx{}
		rc.Init(&fasthttp.Request{}, nil, nil)
		rc.Request.Header.SetMethod("POST")
		rc.Request.SetRequestURI("/api/providers/" + provider + "/keys")
		rc.SetUserValue("provider", provider)
		rc.Request.SetBodyString(body)
		h.createProviderKey(rc)
		return rc
	}

	// Whitespace-only name must be rejected
	if rc := callCreate("openai", `{"name":"   ","value":{"value":"sk-123"},"weight":1}`); rc.Response.StatusCode() != http.StatusBadRequest {
		t.Fatalf("expected 400 for whitespace key name, got %d (%s)", rc.Response.StatusCode(), rc.Response.Body())
	}

	// Plaintext whitespace value must be rejected
	if rc := callCreate("openai", `{"name":"k-blank","value":{"value":"   "},"weight":1}`); rc.Response.StatusCode() != http.StatusBadRequest {
		t.Fatalf("expected 400 for whitespace key value, got %d (%s)", rc.Response.StatusCode(), rc.Response.Body())
	}

	// Unresolved env/vault ref should be allowed to save
	t.Setenv("UNSET_PROVIDER_KEY_TEST", "")
	if rc := callCreate("openai", `{"name":"k-env","value":{"value":"env.UNSET_PROVIDER_KEY_TEST"},"weight":1}`); rc.Response.StatusCode() != http.StatusOK {
		t.Fatalf("expected 200 for env ref key, got %d (%s)", rc.Response.StatusCode(), rc.Response.Body())
	}
	keys, err := cfg.ConfigStore.GetProviderKeys(ctx, schemas.OpenAI)
	if err != nil || len(keys) != 1 || !keys[0].Value.IsFromSecret() || keys[0].Value.GetRawRef() != "env.UNSET_PROVIDER_KEY_TEST" {
		t.Fatalf("expected env ref key persisted in DB, got err=%v keys=%+v", err, keys)
	}

	// Provider-specific validations
	invalidCases := []struct {
		provider string
		body     string
	}{
		{"azure", `{"name":"az1","value":{"value":"sk"},"weight":1}`},
		{"vllm", `{"name":"v1","vllm_key_config":{"url":{"value":"http://localhost:8000"},"model_name":"  "},"weight":1}`},
		{"vertex", `{"name":"vx1","vertex_key_config":{"project_id":{"value":"proj"}},"weight":1}`},
		{"bedrock", `{"name":"br1","bedrock_key_config":{"access_key":{"value":"AKIA"},"region":{"value":"us-east-1"}},"weight":1}`},
		{"ollama", `{"name":"ol1","value":{"value":"sk"},"weight":1}`},
		{"custom-bedrock", `{"name":"cbr1","bedrock_key_config":{"access_key":{"value":"AKIA"},"region":{"value":"us-east-1"}},"weight":1}`},
	}
	for _, tc := range invalidCases {
		rc := callCreate(tc.provider, tc.body)
		if rc.Response.StatusCode() != http.StatusBadRequest {
			t.Fatalf("expected 400 for %s (%s), got %d (%s)", tc.provider, tc.body, rc.Response.StatusCode(), rc.Response.Body())
		}
	}
}

func TestAddProviderValidation(t *testing.T) {
	h, _, _ := newProviderTestConfig(t, false)

	cases := []struct {
		name string
		body string
		want int
	}{
		{
			name: "uppercase standard name collision blocked",
			body: `{"provider":"OpenAI","custom_provider_config":{"base_provider_type":"openai"},"network_config":{"base_url":"https://203.0.113.10"}}`,
			want: http.StatusBadRequest,
		},
		{
			name: "slash in provider name blocked",
			body: `{"provider":"my/provider","custom_provider_config":{"base_provider_type":"openai"},"network_config":{"base_url":"https://203.0.113.10"}}`,
			want: http.StatusBadRequest,
		},
		{
			name: "valid custom provider works in no-DB mode",
			body: `{"provider":"my-custom","custom_provider_config":{"base_provider_type":"openai"},"network_config":{"base_url":"https://203.0.113.10"}}`,
			want: http.StatusOK,
		},
	}
	for _, tc := range cases {
		rc := &fasthttp.RequestCtx{}
		rc.Init(&fasthttp.Request{}, nil, nil)
		rc.Request.Header.SetMethod("POST")
		rc.Request.SetRequestURI("/api/providers")
		rc.Request.SetBodyString(tc.body)
		h.addProvider(rc)
		if rc.Response.StatusCode() != tc.want {
			t.Fatalf("%s: status=%d, want %d (body=%s)", tc.name, rc.Response.StatusCode(), tc.want, rc.Response.Body())
		}
	}
}
