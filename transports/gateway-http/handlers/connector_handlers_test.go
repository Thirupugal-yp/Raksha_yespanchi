package handlers

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/connectors"
	"github.com/gateway/gateway/framework/plugins"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

type pluginTestStore struct {
	configstore.ConfigStore
	plugins map[string]*configstoreTables.TablePlugin
}

func (s *pluginTestStore) CreatePlugin(_ context.Context, plugin *configstoreTables.TablePlugin, _ ...*gorm.DB) error {
	s.plugins[plugin.Name] = plugin
	return nil
}

func (s *pluginTestStore) DeletePlugin(_ context.Context, name string, _ ...*gorm.DB) error {
	if _, ok := s.plugins[name]; !ok {
		return configstore.ErrNotFound
	}
	delete(s.plugins, name)
	return nil
}

type stubPluginsLoader struct {
	removed []string
}

func (s *stubPluginsLoader) GetPluginStatus(context.Context) map[string]schemas.PluginStatus {
	return map[string]schemas.PluginStatus{}
}
func (s *stubPluginsLoader) GetLoadedPluginNames() []string { return nil }
func (s *stubPluginsLoader) ReloadPlugin(context.Context, string, *string, any, *schemas.PluginPlacement, *int) error {
	return nil
}
func (s *stubPluginsLoader) RemovePlugin(_ context.Context, name string) error {
	s.removed = append(s.removed, name)
	return plugins.ErrPluginNotFound
}
func (s *stubPluginsLoader) NormalizePluginConfig(string, map[string]any) (map[string]any, error) {
	return nil, nil
}
func (s *stubPluginsLoader) ExpandPluginConfigForAPI(string, map[string]any) (map[string]any, error) {
	return nil, nil
}

type handlerHTTPTransport func(*http.Request) (*http.Response, error)

func (f handlerHTTPTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	return f(req)
}

func TestDeletePluginAllowsOptionalObservabilityPluginsAndBlocksCritical(t *testing.T) {
	store := &pluginTestStore{plugins: map[string]*configstoreTables.TablePlugin{}}
	loader := &stubPluginsLoader{}
	h := NewPluginsHandler(loader, store)

	for _, name := range []string{"otel", "telemetry"} {
		if err := store.CreatePlugin(t.Context(), &configstoreTables.TablePlugin{
			Name: name, Enabled: false, Config: map[string]any{},
		}); err != nil {
			t.Fatalf("CreatePlugin(%s): %v", name, err)
		}
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod(fasthttp.MethodDelete)
		ctx.SetUserValue("name", name)
		h.deletePlugin(ctx)
		if ctx.Response.StatusCode() != fasthttp.StatusOK {
			t.Fatalf("expected 200 deleting %s, got %d (%s)", name, ctx.Response.StatusCode(), ctx.Response.Body())
		}
		if _, exists := store.plugins[name]; exists {
			t.Fatalf("expected %s to be deleted from store", name)
		}
	}

	for _, critical := range []string{"connectors", "logging", "governance"} {
		ctx := &fasthttp.RequestCtx{}
		ctx.Request.Header.SetMethod(fasthttp.MethodDelete)
		ctx.SetUserValue("name", critical)
		h.deletePlugin(ctx)
		if ctx.Response.StatusCode() != fasthttp.StatusBadRequest {
			t.Fatalf("expected 400 deleting critical plugin %s, got %d", critical, ctx.Response.StatusCode())
		}
	}
}

func TestConnectorRedactPreservesEnvAndTestUsesUnsavedBody(t *testing.T) {
	view := map[string]any{
		"config": map[string]any{
			"api_key": "env.DATADOG_API_KEY",
			"site":    "datadoghq.com",
		},
	}
	redactConnectorPayload(view)
	cfg := view["config"].(map[string]any)
	if cfg["api_key"] != "env.DATADOG_API_KEY" {
		t.Fatalf("env reference must not be redacted, got %#v", cfg["api_key"])
	}

	previous := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = previous })
	var gotKey, gotHost string
	http.DefaultTransport = handlerHTTPTransport(func(req *http.Request) (*http.Response, error) {
		gotKey = req.Header.Get("DD-API-KEY")
		gotHost = req.URL.Host
		return &http.Response{StatusCode: http.StatusAccepted, Body: io.NopCloser(strings.NewReader("")), Header: make(http.Header)}, nil
	})

	store := newSCIMTestStore(t)
	h := &WorkspaceHandler{store: &lib.Config{ConfigStore: store}, workspace: store}
	t.Cleanup(func() { connectors.Default.Remove("datadog") })

	// Unsaved connector can still be tested directly with form config in POST body
	ctx := &fasthttp.RequestCtx{}
	ctx.Request.Header.SetMethod(fasthttp.MethodPost)
	ctx.SetUserValue("name", "datadog")
	ctx.Request.SetBodyString(`{"config":{"api_key":"unsaved-key","site":"us5.datadoghq.com"}}`)
	h.testConnector(ctx)
	if ctx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("testConnector with unsaved body status=%d body=%s", ctx.Response.StatusCode(), ctx.Response.Body())
	}
	if gotKey != "unsaved-key" || gotHost != "http-intake.logs.us5.datadoghq.com" {
		t.Fatalf("expected unsaved body tested, got key=%q host=%q", gotKey, gotHost)
	}

	// Save connector, then test with redacted placeholder + edited site
	putCtx := &fasthttp.RequestCtx{}
	putCtx.Request.Header.SetMethod(fasthttp.MethodPut)
	putCtx.SetUserValue("name", "datadog")
	putCtx.Request.SetBodyString(`{"enabled":false,"config":{"api_key":"saved-secret","site":"datadoghq.com"}}`)
	h.updateConnector(putCtx)
	if putCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("updateConnector status=%d", putCtx.Response.StatusCode())
	}

	testRedactedCtx := &fasthttp.RequestCtx{}
	testRedactedCtx.Request.Header.SetMethod(fasthttp.MethodPost)
	testRedactedCtx.SetUserValue("name", "datadog")
	testRedactedCtx.Request.SetBodyString(`{"config":{"api_key":"<redacted>","site":"datadoghq.eu"}}`)
	h.testConnector(testRedactedCtx)
	if testRedactedCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("testConnector redacted status=%d body=%s", testRedactedCtx.Response.StatusCode(), testRedactedCtx.Response.Body())
	}
	if gotKey != "saved-secret" || gotHost != "http-intake.logs.datadoghq.eu" {
		t.Fatalf("expected restored secret + updated site, got key=%q host=%q", gotKey, gotHost)
	}

	// Partial update omitting config must preserve saved config instead of wiping it
	partialCtx := &fasthttp.RequestCtx{}
	partialCtx.Request.Header.SetMethod(fasthttp.MethodPut)
	partialCtx.SetUserValue("name", "datadog")
	partialCtx.Request.SetBodyString(`{"enabled":true}`)
	h.updateConnector(partialCtx)
	if partialCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("partial updateConnector status=%d", partialCtx.Response.StatusCode())
	}
	var out map[string]any
	if err := json.Unmarshal(partialCtx.Response.Body(), &out); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if outCfg, _ := out["config"].(map[string]any); outCfg["site"] != "datadoghq.com" {
		t.Fatalf("expected existing config preserved on partial update, got %#v", out["config"])
	}
}
