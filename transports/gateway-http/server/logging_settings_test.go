package server

import (
	"context"
	"path/filepath"
	"testing"
	"time"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/logstore"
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
	s := &GatewayHTTPServer{Config: cfg, Client: client, TracingMiddleware: handlers.NewTracingMiddleware(nil)}
	for _, wantEnabled := range []bool{false, true, false, true} {
		enabled = wantEnabled
		if err := s.syncLoggingPlugin(ctx); err != nil {
			t.Fatal(err)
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
	cfg.LogsStoreConfig = &logstore.Config{Writer: &logstore.WriterConfig{MaxBatchSize: -1}}
	enabled = true
	if err := s.syncLoggingPlugin(ctx); err == nil {
		t.Fatal("expected invalid logging writer configuration to fail")
	}
}
