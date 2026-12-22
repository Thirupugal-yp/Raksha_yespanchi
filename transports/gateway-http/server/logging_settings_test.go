package server

import (
	"context"
	"fmt"
	"path/filepath"
	"sync"
	"testing"
	"time"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/framework/tracing"
	"github.com/gateway/gateway/plugins/logging"
	"github.com/gateway/gateway/transports/gateway-http/handlers"
	"github.com/gateway/gateway/transports/gateway-http/lib"
)

func TestSyncLoggingPluginTogglesGatewayHooks(t *testing.T) {
	ctx := context.Background()
	log := gateway.NewNoOpLogger()
	SetLogger(log)
	store, err := logstore.NewLogStore(ctx, &logstore.Config{
		Type:   logstore.LogStoreTypeSQLite,
		Config: &logstore.SQLiteConfig{Path: filepath.Join(t.TempDir(), "logs.db")},
	}, log)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close(ctx)
	enabled := false
	cfg := &lib.Config{LogsStore: store, ClientConfig: &configstore.ClientConfig{EnableLogging: &enabled}}
	client, err := gateway.Init(ctx, schemas.GatewayConfig{Account: lib.NewBaseAccount(cfg), Logger: log})
	if err != nil {
		t.Fatal(err)
	}
	defer client.Shutdown()
	tracer := tracing.NewTracer(tracing.NewTraceStore(time.Minute, log), nil, log)
	defer tracer.Stop()
	s := &GatewayHTTPServer{Config: cfg, Client: client, TracingMiddleware: handlers.NewTracingMiddleware(tracer)}
	for _, wantEnabled := range []bool{false, true, false, true} {
		enabled = wantEnabled
		if err := s.syncLoggingPlugin(ctx); err != nil {
			t.Fatal(err)
		}
		if wantEnabled {
			if status := cfg.GetPluginStatus()[logging.PluginName].Status; status != schemas.PluginStatusActive {
				t.Fatalf("plugin status = %q, want %q", status, schemas.PluginStatusActive)
			}
			if obs := tracer.ObservabilityPlugins(); len(obs) != 1 || obs[0].GetName() != logging.PluginName {
				t.Fatalf("tracer observability plugins = %v, want [%s]", obs, logging.PluginName)
			}
		} else if _, err := cfg.FindPluginByName(logging.PluginName); err == nil {
			t.Fatal("expected logging plugin to be unregistered when disabled")
		} else if len(tracer.ObservabilityPlugins()) != 0 {
			t.Fatalf("expected tracer observability plugins to be cleared when disabled, got %d", len(tracer.ObservabilityPlugins()))
		}
		called := false
		if wantEnabled {
			plugin, err := lib.FindPluginAs[*logging.LoggerPlugin](cfg, logging.PluginName)
			if err != nil {
				t.Fatal(err)
			}
			plugin.SetLogCallback(func(context.Context, *logstore.Log) { called = true })
		}
		gc := schemas.NewGatewayContext(ctx, time.Time{})
		req := &schemas.GatewayRequest{
			RequestType: schemas.ChatCompletionStreamRequest,
			ChatRequest: &schemas.GatewayChatRequest{Provider: "test", Model: "test", Params: &schemas.ChatParameters{}},
		}
		hooks, gatewayErr := client.RunStreamPreHooks(gc, req)
		if gatewayErr != nil {
			t.Fatalf("pre hooks: %v", gatewayErr)
		}
		if hooks != nil {
			hooks.Cleanup()
		}
		gc.Cancel()
		if called != wantEnabled {
			t.Fatalf("logging hook called = %v, want %v", called, wantEnabled)
		}
	}
	enabled = false
	if err := s.syncLoggingPlugin(ctx); err != nil {
		t.Fatal(err)
	}
	if status := cfg.GetPluginStatus()[logging.PluginName].Status; status != schemas.PluginStatusDisabled {
		t.Fatalf("disabled plugin status = %q, want %q", status, schemas.PluginStatusDisabled)
	}
	if obs := tracer.ObservabilityPlugins(); len(obs) != 0 {
		t.Fatalf("expected tracer observability plugins to be empty after disable, got %d", len(obs))
	}
	cfg.LogsStoreConfig = &logstore.Config{Writer: &logstore.WriterConfig{MaxBatchSize: -1}}
	enabled = true
	if err := s.syncLoggingPlugin(ctx); err == nil {
		t.Fatal("expected invalid logging writer configuration to fail")
	}
}

func TestSyncLoggingPluginLiveConfigRace(t *testing.T) {
	ctx := context.Background()
	log := gateway.NewNoOpLogger()
	SetLogger(log)
	store, err := logstore.NewLogStore(ctx, &logstore.Config{
		Type:   logstore.LogStoreTypeSQLite,
		Config: &logstore.SQLiteConfig{Path: filepath.Join(t.TempDir(), "logs.db")},
	}, log)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close(ctx)

	enabled := true
	cfg := &lib.Config{
		LogsStore: store,
		ClientConfig: &configstore.ClientConfig{
			EnableLogging:  &enabled,
			LoggingHeaders: []string{"x-tenant-id"},
		},
	}
	cfg.SyncClientConfigSnapshot()
	client, err := gateway.Init(ctx, schemas.GatewayConfig{Account: lib.NewBaseAccount(cfg), Logger: log})
	if err != nil {
		t.Fatal(err)
	}
	defer client.Shutdown()

	s := &GatewayHTTPServer{Config: cfg, Client: client, TracingMiddleware: handlers.NewTracingMiddleware(nil)}
	if err := s.syncLoggingPlugin(ctx); err != nil {
		t.Fatal(err)
	}

	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		for i := 0; i < 100; i++ {
			cfg.ClientConfig.DisableContentLogging = i%2 == 0
			cfg.ClientConfig.AllowPerRequestContentStorageOverride = i%2 == 1
			cfg.ClientConfig.AllowPerRequestRawOverride = i%2 == 0
			cfg.ClientConfig.LoggingHeaders = []string{fmt.Sprintf("x-custom-%d", i), "x-tenant-id"}
			cfg.SyncClientConfigSnapshot()
			if err := s.syncLoggingPlugin(ctx); err != nil {
				t.Errorf("syncLoggingPlugin: %v", err)
				return
			}
		}
	}()

	for r := 0; r < 4; r++ {
		wg.Add(1)
		go func(worker int) {
			defer wg.Done()
			for i := 0; i < 100; i++ {
				_ = cfg.ShouldAllowPerRequestStorageOverride()
				_ = cfg.ShouldAllowPerRequestRawOverride()
				gc := schemas.NewGatewayContext(ctx, time.Time{})
				gc.SetValue(schemas.GatewayContextKeyRequestID, fmt.Sprintf("req-%d-%d", worker, i))
				gc.SetValue(schemas.GatewayContextKeyRequestHeaders, map[string]string{
					"x-tenant-id": "acme",
					"x-custom-1":  "val",
				})
				req := &schemas.GatewayRequest{
					RequestType: schemas.ChatCompletionStreamRequest,
					ChatRequest: &schemas.GatewayChatRequest{
						Provider: "test",
						Model:    "test",
						Params:   &schemas.ChatParameters{},
					},
				}
				hooks, gatewayErr := client.RunStreamPreHooks(gc, req)
				if gatewayErr != nil {
					t.Errorf("pre hooks: %v", gatewayErr)
					gc.Cancel()
					return
				}
				if hooks != nil {
					hooks.Cleanup()
				}
				gc.Cancel()
			}
		}(r)
	}

	wg.Wait()
}
