package handlers

import (
	"context"
	"encoding/json"
	"net/http"
	"slices"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/featureflags"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

func TestAuditRedactionAndRouteLabels(t *testing.T) {
	raw := map[string]any{
		"name": "PagerDuty Prod",
		"config": map[string]any{
			"routing_key": "pd-secret-1",
			"webhook_url": "https://hooks.slack.com/services/T0/B0/XYZ",
			"region":      "us",
			"nested_tokens": []any{
				map[string]any{"access_token": "tok-123", "label": "keep-me"},
			},
		},
		"hmac_key": "hmac-secret",
	}

	redacted, ok := redactAuditValue(raw).(map[string]any)
	if !ok {
		t.Fatalf("expected map, got %T", redacted)
	}
	if _, exists := redacted["hmac_key"]; exists {
		t.Fatal("top-level hmac_key should be stripped")
	}
	cfg := redacted["config"].(map[string]any)
	for _, secretKey := range []string{"routing_key", "webhook_url"} {
		if _, exists := cfg[secretKey]; exists {
			t.Fatalf("nested secret %q should be stripped", secretKey)
		}
	}
	if cfg["region"] != "us" {
		t.Fatalf("expected non-secret region preserved, got %#v", cfg["region"])
	}
	nestedSlice := cfg["nested_tokens"].([]any)
	nestedItem := nestedSlice[0].(map[string]any)
	if _, exists := nestedItem["access_token"]; exists || nestedItem["label"] != "keep-me" {
		t.Fatalf("nested slice redaction failed: %#v", nestedItem)
	}

	if act := auditActionForMethod("POST", "/api/connectors/datadog/test"); act != "update" {
		t.Fatalf("expected update action for connector test, got %q", act)
	}
	if act := auditActionForMethod("POST", "/api/logs/bulk-delete"); act != "delete" {
		t.Fatalf("expected delete action for bulk-delete, got %q", act)
	}
	if trg := auditTargetForRequest("/api/alert-channels/7", "PUT", nil); trg != "Alert Channel: #7" {
		t.Fatalf("unexpected alert-channels target: %q", trg)
	}
	if trg := auditTargetForRequest("/api/cluster", "PUT", nil); trg != "Cluster Config" {
		t.Fatalf("unexpected cluster target: %q", trg)
	}
}

type auditSettingsTestStore struct {
	*scimTestWorkspaceStore
	clearCalls int
}

func (s *auditSettingsTestStore) ClearAuditLogsInRange(_ context.Context, _, _ *time.Time) error {
	s.clearCalls++
	return nil
}

func TestAuditSettingsMasksHMACKeyAndSkipsSideEffectSweep(t *testing.T) {
	store := &auditSettingsTestStore{scimTestWorkspaceStore: newSCIMTestStore(t)}
	h := &WorkspaceHandler{store: &lib.Config{ConfigStore: store}, workspace: store}

	// Seed audit settings with a secret HMAC key and short retention.
	{
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod("PUT")
		ctx.Request.SetRequestURI("/api/audit-logs/settings")
		body, _ := json.Marshal(map[string]any{
			"disabled":         false,
			"auto_delete":      true,
			"retention_period": "1d",
			"hmac_key":         "super-secret-hmac",
		})
		ctx.Request.SetBody(body)
		h.updateAuditSettings(ctx)
		if ctx.Response.StatusCode() != http.StatusOK {
			t.Fatalf("updateAuditSettings status=%d body=%s", ctx.Response.StatusCode(), ctx.Response.Body())
		}
		if store.clearCalls != 1 {
			t.Fatalf("expected PUT updateAuditSettings with auto_delete=true to sweep once, got %d", store.clearCalls)
		}
		store.clearCalls = 0
	}

	// GET must never return plaintext hmac_key, must advertise has_hmac_key=true,
	// and must NOT trigger a retention cleanup sweep as a side effect.
	{
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod("GET")
		ctx.Request.SetRequestURI("/api/audit-logs/settings")
		h.getAuditSettings(ctx)
		if ctx.Response.StatusCode() != http.StatusOK {
			t.Fatalf("getAuditSettings status=%d", ctx.Response.StatusCode())
		}
		if store.clearCalls != 0 {
			t.Fatalf("GET /api/audit-logs/settings triggered ClearAuditLogsInRange (%d times)", store.clearCalls)
		}
		var out auditSettingsPayload
		if err := json.Unmarshal(ctx.Response.Body(), &out); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if out.HMACKey != "" || !out.HasHMACKey {
			t.Fatalf("expected masked hmac_key & has_hmac_key=true, got hmac=%q has=%v", out.HMACKey, out.HasHMACKey)
		}
	}

	// PUT without hmac_key must preserve the existing HMAC key in storage.
	{
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod("PUT")
		ctx.Request.SetRequestURI("/api/audit-logs/settings")
		ctx.Request.SetBodyString(`{"disabled":false,"auto_delete":false,"retention_period":"30d"}`)
		h.updateAuditSettings(ctx)
		if ctx.Response.StatusCode() != http.StatusOK {
			t.Fatalf("second updateAuditSettings status=%d", ctx.Response.StatusCode())
		}
		row, err := store.GetWorkspaceSetting(t.Context(), configstore.WorkspaceSettingAudit)
		if err != nil {
			t.Fatalf("GetWorkspaceSetting: %v", err)
		}
		var stored auditSettingsPayload
		_ = json.Unmarshal([]byte(row.Data), &stored)
		if stored.HMACKey != "super-secret-hmac" {
			t.Fatalf("expected stored hmac_key preserved, got %q", stored.HMACKey)
		}
	}
}

type ffTestConfigStore struct {
	configstore.ConfigStore
	flags map[string]bool
}

func (s *ffTestConfigStore) UpsertFeatureFlagDetails(_ context.Context, id string, enabled bool, _, _ string, _ int64) error {
	s.flags[id] = enabled
	return nil
}

func (s *ffTestConfigStore) DeleteFeatureFlag(_ context.Context, id string) error {
	delete(s.flags, id)
	return nil
}

func TestDeleteBuiltInFeatureFlagReturnsConflict(t *testing.T) {
	store := &ffTestConfigStore{flags: map[string]bool{}}
	ffStore, err := featureflags.New(featureflags.Config{})
	if err != nil {
		t.Fatalf("featureflags.New: %v", err)
	}
	h := NewFeatureFlagsHandler(ffStore, store)

	// Built-in section flag must return 409 Conflict.
	{
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod("DELETE")
		ctx.Request.SetRequestURI("/api/feature-flags/section.observability")
		ctx.SetUserValue("id", "section.observability")
		h.deleteFlag(ctx)
		if ctx.Response.StatusCode() != http.StatusConflict {
			t.Fatalf("expected 409 for built-in flag delete, got %d (%s)", ctx.Response.StatusCode(), ctx.Response.Body())
		}
	}

	// Custom dynamic flag can be created and deleted cleanly.
	{
		createCtx := &fasthttp.RequestCtx{}
		createCtx.Request.Header.SetMethod("POST")
		createCtx.Request.SetRequestURI("/api/feature-flags")
		createCtx.Request.SetBodyString(`{"id":"custom.e2e_flag","display_name":"Custom Flag","enabled":true}`)
		h.createFlag(createCtx)
		if createCtx.Response.StatusCode() != http.StatusCreated {
			t.Fatalf("expected 201 for custom flag create, got %d (%s)", createCtx.Response.StatusCode(), createCtx.Response.Body())
		}

		delCtx := &fasthttp.RequestCtx{}
		delCtx.Request.Header.SetMethod("DELETE")
		delCtx.Request.SetRequestURI("/api/feature-flags/custom.e2e_flag")
		delCtx.SetUserValue("id", "custom.e2e_flag")
		h.deleteFlag(delCtx)
		if delCtx.Response.StatusCode() != http.StatusOK {
			t.Fatalf("expected 200 deleting custom flag, got %d (%s)", delCtx.Response.StatusCode(), delCtx.Response.Body())
		}
	}
}

type configTestStore struct {
	*scimTestWorkspaceStore
	clientConfig    *configstore.ClientConfig
	frameworkConfig *configstoreTables.TableFrameworkConfig
	updateCalls     int
}

func (s *configTestStore) GetClientConfig(_ context.Context) (*configstore.ClientConfig, error) {
	if s.clientConfig == nil {
		return &configstore.ClientConfig{}, nil
	}
	cp := *s.clientConfig
	return &cp, nil
}

func (s *configTestStore) UpdateClientConfig(_ context.Context, cfg *configstore.ClientConfig) error {
	s.updateCalls++
	cp := *cfg
	s.clientConfig = &cp
	return nil
}

func (s *configTestStore) GetFrameworkConfig(_ context.Context) (*configstoreTables.TableFrameworkConfig, error) {
	if s.frameworkConfig == nil {
		return &configstoreTables.TableFrameworkConfig{}, nil
	}
	cp := *s.frameworkConfig
	return &cp, nil
}

func (s *configTestStore) UpdateFrameworkConfig(_ context.Context, cfg *configstoreTables.TableFrameworkConfig) error {
	cp := *cfg
	s.frameworkConfig = &cp
	return nil
}

func (s *configTestStore) GetRestartRequiredConfig(_ context.Context) (*configstoreTables.RestartRequiredConfig, error) {
	return nil, nil
}

func (s *configTestStore) SetRestartRequiredConfig(_ context.Context, _ *configstoreTables.RestartRequiredConfig) error {
	return nil
}

func (s *configTestStore) ClearRestartRequiredConfig(_ context.Context) error {
	return nil
}

type noopHandlersLogger struct{}

func (noopHandlersLogger) Debug(string, ...any)                   {}
func (noopHandlersLogger) Info(string, ...any)                    {}
func (noopHandlersLogger) Warn(string, ...any)                    {}
func (noopHandlersLogger) Error(string, ...any)                   {}
func (noopHandlersLogger) Fatal(string, ...any)                   {}
func (noopHandlersLogger) SetLevel(schemas.LogLevel)              {}
func (noopHandlersLogger) SetOutputType(schemas.LoggerOutputType) {}
func (noopHandlersLogger) LogHTTPRequest(schemas.LogLevel, string) schemas.LogEventBuilder {
	return schemas.NoopLogEvent
}

func TestUpdateConfigValidationIsTransactional(t *testing.T) {
	if logger == nil {
		SetLogger(noopHandlersLogger{})
	}
	store := &configTestStore{
		scimTestWorkspaceStore: newSCIMTestStore(t),
		clientConfig: &configstore.ClientConfig{
			DropExcessRequests: false,
			LogRetentionDays:   30,
		},
	}
	cfg := &lib.Config{
		ConfigStore: store,
		ClientConfig: &configstore.ClientConfig{
			DropExcessRequests: false,
			LogRetentionDays:   30,
		},
	}
	h := NewConfigHandler(nil, cfg)

	// Case 1: negative log_retention_days alongside drop_excess_requests=true
	// Case 2: security-blocked header in header_filter_config allowlist alongside drop_excess_requests=true
	// Case 3: invalid framework_config.pricing_sync_interval alongside drop_excess_requests=true
	for _, body := range []string{
		`{"client_config":{"drop_excess_requests":true,"log_retention_days":-5}}`,
		`{"client_config":{"drop_excess_requests":true,"header_filter_config":{"allowlist":["authorization"]}}}`,
		`{"client_config":{"drop_excess_requests":true},"framework_config":{"pricing_sync_interval":0}}`,
	} {
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod("PUT")
		ctx.Request.SetRequestURI("/api/config")
		ctx.Request.SetBodyString(body)
		h.updateConfig(ctx)

		if ctx.Response.StatusCode() != http.StatusBadRequest {
			t.Fatalf("expected 400 for %s, got %d (%s)", body, ctx.Response.StatusCode(), ctx.Response.Body())
		}
		if store.updateCalls != 0 {
			t.Fatalf("expected 0 DB writes on validation failure, got %d", store.updateCalls)
		}
		if cfg.ClientConfig.DropExcessRequests {
			t.Fatal("in-memory ClientConfig.DropExcessRequests was mutated despite validation error")
		}
		persisted, err := store.GetClientConfig(t.Context())
		if err != nil {
			t.Fatalf("GetClientConfig: %v", err)
		}
		if persisted.DropExcessRequests || persisted.LogRetentionDays != 30 {
			t.Fatalf("DB ClientConfig was mutated despite validation error: %+v", persisted)
		}
	}
}

type noopConfigManager struct {
	authUpdates int
	reloads     int
}

func (m *noopConfigManager) UpdateAuthConfig(_ context.Context, _ *configstore.AuthConfig) error {
	m.authUpdates++
	return nil
}
func (m *noopConfigManager) ReloadClientConfigFromConfigStore(_ context.Context) error {
	m.reloads++
	return nil
}
func (m *noopConfigManager) UpdateSyncConfig(_ context.Context) error              { return nil }
func (m *noopConfigManager) ForceReloadPricing(_ context.Context) error            { return nil }
func (m *noopConfigManager) UpdateDropExcessRequests(_ context.Context, _ bool)    {}
func (m *noopConfigManager) UpdateMCPToolManagerConfig(_ context.Context, _ int, _ int, _ string, _ bool) error {
	return nil
}
func (m *noopConfigManager) ReloadPlugin(_ context.Context, _ string, _ *string, _ any, _ *schemas.PluginPlacement, _ *int) error {
	return nil
}
func (m *noopConfigManager) RemovePlugin(_ context.Context, _ string) error { return nil }
func (m *noopConfigManager) ReloadProxyConfig(_ context.Context, _ *configstoreTables.GlobalProxyConfig) error {
	return nil
}
func (m *noopConfigManager) ReloadHeaderFilterConfig(_ context.Context, _ *configstoreTables.GlobalHeaderFilterConfig) error {
	return nil
}

func TestShouldHideDeletedVirtualKeysInFiltersNilSafe(t *testing.T) {
	if (&LoggingHandler{config: &lib.Config{}}).shouldHideDeletedVirtualKeysInFilters() {
		t.Fatal("expected false when ClientConfig is nil")
	}
	cfg := &lib.Config{
		ClientConfig: &configstore.ClientConfig{HideDeletedVirtualKeysInFilters: true},
	}
	cfg.SyncClientConfigSnapshot()
	if !(&LoggingHandler{config: cfg}).shouldHideDeletedVirtualKeysInFilters() {
		t.Fatal("expected true when HideDeletedVirtualKeysInFilters is enabled")
	}
}

func TestUpdateConfigLogsSettingsScopedRBAC(t *testing.T) {
	if logger == nil {
		SetLogger(noopHandlersLogger{})
	}
	memStore := &configTestStore{
		scimTestWorkspaceStore: newSCIMTestStore(t),
		clientConfig: &configstore.ClientConfig{
			EnableLogging:           schemas.Ptr(true),
			LogRetentionDays:        30,
			LoggingHeaders:          []string{"x-initial"},
			DropExcessRequests:      false,
			MCPCodeModeBindingLevel: "server",
			Compat: configstore.CompatConfig{
				ConvertTextToChat:      true,
				ConvertChatToResponses: true,
				ShouldDropParams:       true,
				ShouldConvertParams:    true,
			},
		},
	}
	now := time.Now()
	if err := memStore.CreateUser(t.Context(), &configstoreTables.TableUser{
		ID:              "u-logs-only",
		Username:        "logs_admin",
		Role:            "sub_admin",
		AllowedSections: "observability/logs-settings",
		CreatedAt:       now,
		UpdatedAt:       now,
	}); err != nil {
		t.Fatalf("CreateUser: %v", err)
	}
	if err := memStore.CreateSession(t.Context(), &configstoreTables.SessionsTable{
		Token:     "tok-logs-only",
		Username:  "logs_admin",
		Role:      "sub_admin",
		ExpiresAt: now.Add(time.Hour),
	}); err != nil {
		t.Fatalf("CreateSession: %v", err)
	}

	mgr := &noopConfigManager{}
	cfg := &lib.Config{
		ConfigStore: memStore,
		ClientConfig: &configstore.ClientConfig{
			EnableLogging:           schemas.Ptr(true),
			LogRetentionDays:        30,
			LoggingHeaders:          []string{"x-initial"},
			DropExcessRequests:      false,
			MCPCodeModeBindingLevel: "server",
			Compat: configstore.CompatConfig{
				ConvertTextToChat:      true,
				ConvertChatToResponses: true,
				ShouldDropParams:       true,
				ShouldConvertParams:    true,
			},
		},
	}
	h := NewConfigHandler(mgr, cfg)

	// Allowed: saving only logging fields (both partial and full-echo UI payload) succeeds.
	for _, body := range []string{
		`{"client_config":{"enable_logging":true,"disable_content_logging":true,"log_retention_days":90,"logging_headers":["x-tenant"],"mcp_code_mode_binding_level":"server"}}`,
		`{"client_config":{"enable_logging":false,"disable_content_logging":false,"allow_per_request_content_storage_override":true,"allow_per_request_raw_override":true,"hide_deleted_virtual_keys_in_filters":true,"log_retention_days":60,"logging_headers":["x-tenant","x-env"],"mcp_code_mode_binding_level":"server","compat":{"convert_text_to_chat":true,"convert_chat_to_responses":true,"should_drop_params":true,"should_convert_params":true}}}`,
	} {
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod("PUT")
		ctx.Request.SetRequestURI("/api/config")
		ctx.Request.Header.Set("Authorization", "Bearer tok-logs-only")
		ctx.Request.SetBodyString(body)
		h.updateConfig(ctx)
		if ctx.Response.StatusCode() != http.StatusOK {
			t.Fatalf("expected 200 saving LogsSettings (%s), got %d (%s)", body, ctx.Response.StatusCode(), ctx.Response.Body())
		}
	}
	if mgr.authUpdates != 0 {
		t.Fatalf("expected unchanged auth_config not to trigger UpdateAuthConfig, got %d", mgr.authUpdates)
	}
	if cfg.ClientConfig.EnableLogging == nil || *cfg.ClientConfig.EnableLogging || !cfg.ClientConfig.AllowPerRequestContentStorageOverride || !cfg.ClientConfig.AllowPerRequestRawOverride || !cfg.ClientConfig.HideDeletedVirtualKeysInFilters || cfg.ClientConfig.LogRetentionDays != 60 || !slices.Equal(cfg.ClientConfig.LoggingHeaders, []string{"x-tenant", "x-env"}) {
		t.Fatalf("logging settings not updated cleanly: %+v", cfg.ClientConfig)
	}

	// Forbidden: caller with only LogsSettings cannot modify unrelated sections.
	for _, body := range []string{
		`{"client_config":{"enable_logging":true,"log_retention_days":90,"logging_headers":["x-tenant"],"drop_excess_requests":true,"mcp_code_mode_binding_level":"server"}}`,
		`{"client_config":{"enable_logging":true,"log_retention_days":90,"logging_headers":["x-tenant"],"enforce_auth_on_inference":true,"mcp_code_mode_binding_level":"server"}}`,
		`{"client_config":{"enable_logging":true,"log_retention_days":90,"logging_headers":["x-tenant"],"compat":{"convert_text_to_chat":false},"mcp_code_mode_binding_level":"server"}}`,
		`{"client_config":{"enable_logging":true,"log_retention_days":90,"logging_headers":["x-tenant"],"mcp_code_mode_binding_level":"server"},"framework_config":{"pricing_sync_interval":7200}}`,
	} {
		beforeUpdates := memStore.updateCalls
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod("PUT")
		ctx.Request.SetRequestURI("/api/config")
		ctx.Request.Header.Set("Authorization", "Bearer tok-logs-only")
		ctx.Request.SetBodyString(body)
		h.updateConfig(ctx)
		if ctx.Response.StatusCode() != http.StatusForbidden {
			t.Fatalf("expected 403 for %s, got %d (%s)", body, ctx.Response.StatusCode(), ctx.Response.Body())
		}
		if memStore.updateCalls != beforeUpdates {
			t.Fatalf("expected 0 DB writes on 403, updateCalls went from %d to %d", beforeUpdates, memStore.updateCalls)
		}
	}
}
