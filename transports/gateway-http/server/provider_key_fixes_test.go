package server

import (
	"context"
	"path/filepath"
	"testing"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/modelcatalog"
	"github.com/gateway/gateway/transports/gateway-http/lib"
)

func TestAddProviderKeyRollsBackDBOnClientUpdateFailure(t *testing.T) {
	ctx := context.Background()
	log := gateway.NewNoOpLogger()
	SetLogger(log)
	lib.SetLogger(log)

	store, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeSQLite,
		Config:  &configstore.SQLiteConfig{Path: filepath.Join(t.TempDir(), "providers.db")},
	}, log)
	if err != nil {
		t.Fatalf("NewConfigStore: %v", err)
	}
	defer store.Close(ctx)

	cfg := &lib.Config{
		ConfigStore: store,
		Providers:   make(map[schemas.ModelProvider]configstore.ProviderConfig),
	}
	client, err := gateway.Init(ctx, schemas.GatewayConfig{Account: lib.NewBaseAccount(cfg), Logger: log})
	if err != nil {
		t.Fatalf("gateway.Init: %v", err)
	}
	defer client.Shutdown()
	cfg.SetGatewayClient(client)

	// Invalid CA cert PEM causes createBaseProvider (inside UpdateProvider) to fail on key add.
	badNetwork := &schemas.NetworkConfig{
		DefaultRequestTimeoutInSeconds: schemas.DefaultRequestTimeoutInSeconds,
		CACertPEM:                      schemas.NewSecretVar("NOT-A-VALID-PEM"),
	}
	if err := cfg.AddProvider(ctx, schemas.Bedrock, configstore.ProviderConfig{
		NetworkConfig:            badNetwork,
		ConcurrencyAndBufferSize: &schemas.DefaultConcurrencyAndBufferSize,
	}); err != nil {
		t.Fatalf("AddProvider: %v", err)
	}

	key := schemas.Key{
		ID:     "key-1",
		Name:   "prod-bedrock-key",
		Models: schemas.WhiteList{"*"},
		Weight: 1.0,
		BedrockKeyConfig: &schemas.BedrockKeyConfig{
			Region: schemas.NewSecretVar("us-east-1"),
		},
	}
	if err := cfg.AddProviderKey(ctx, schemas.Bedrock, key); err == nil {
		t.Fatal("expected AddProviderKey to fail when provider initialization rejects invalid CACertPEM")
	}

	// Ensure DB key row was rolled back so retrying with the same name does not hit 409 Conflict.
	dbKeys, err := store.GetProviderKeys(ctx, schemas.Bedrock)
	if err != nil {
		t.Fatalf("GetProviderKeys: %v", err)
	}
	if len(dbKeys) != 0 {
		t.Fatalf("expected DB keys to be rolled back after client UpdateProvider error, got %d keys", len(dbKeys))
	}

	// Fix network config and verify retrying with the same key name succeeds cleanly.
	if err := cfg.UpdateProviderConfig(ctx, schemas.Bedrock, configstore.ProviderConfig{
		NetworkConfig:            &schemas.DefaultNetworkConfig,
		ConcurrencyAndBufferSize: &schemas.DefaultConcurrencyAndBufferSize,
	}); err != nil {
		t.Fatalf("UpdateProviderConfig: %v", err)
	}
	if err := cfg.AddProviderKey(ctx, schemas.Bedrock, key); err != nil {
		t.Fatalf("retry AddProviderKey with same name failed: %v", err)
	}
	dbKeys, err = store.GetProviderKeys(ctx, schemas.Bedrock)
	if err != nil || len(dbKeys) != 1 || dbKeys[0].Name != "prod-bedrock-key" {
		t.Fatalf("expected 1 persisted key after retry, got err=%v keys=%+v", err, dbKeys)
	}
}

func TestReloadProviderWithoutConfigStoreSucceeds(t *testing.T) {
	ctx := context.Background()
	log := gateway.NewNoOpLogger()
	SetLogger(log)
	lib.SetLogger(log)

	catalog := modelcatalog.NewTestCatalog(nil)

	cfg := &lib.Config{
		ModelCatalog: catalog,
		Providers: map[schemas.ModelProvider]configstore.ProviderConfig{
			"custom-openai": {
				CustomProviderConfig: &schemas.CustomProviderConfig{BaseProviderType: schemas.OpenAI},
				NetworkConfig:        &schemas.DefaultNetworkConfig,
			},
		},
	}
	client, err := gateway.Init(ctx, schemas.GatewayConfig{Account: lib.NewBaseAccount(cfg), Logger: log})
	if err != nil {
		t.Fatalf("gateway.Init: %v", err)
	}
	defer client.Shutdown()

	s := &GatewayHTTPServer{Config: cfg, Client: client}
	tp, err := s.ReloadProvider(ctx, "custom-openai")
	if err != nil {
		t.Fatalf("expected ReloadProvider without ConfigStore to succeed, got: %v", err)
	}
	if tp == nil || tp.Name != "custom-openai" {
		t.Fatalf("unexpected TableProvider returned: %+v", tp)
	}
}
