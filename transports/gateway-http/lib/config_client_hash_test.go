package lib

import (
	"context"
	"path/filepath"
	"testing"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
)

// Regression: on a brand-new DB the first startup stored a hash computed AFTER defaults had
// mutated the file section; the next startup hashed the pristine file, saw a mismatch, and
// silently reverted UI-saved client settings (e.g. log_retention_days) to config.json values.
func TestLoadClientConfigKeepsUISettingsAcrossFirstRestart(t *testing.T) {
	SetLogger(gateway.NewDefaultLogger(schemas.LogLevelError))
	ctx := context.Background()
	store, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeSQLite,
		Config:  &configstore.SQLiteConfig{Path: filepath.Join(t.TempDir(), "config.db")},
	}, logger)
	if err != nil {
		t.Fatal(err)
	}

	newFile := func() *ConfigData {
		return &ConfigData{Client: &configstore.ClientConfig{LogRetentionDays: 365}}
	}

	// First startup: DB empty, file wins.
	cfg1 := &Config{ConfigStore: store}
	loadClientConfig(ctx, cfg1, newFile())
	if cfg1.ClientConfig.LogRetentionDays != 365 {
		t.Fatalf("first start: got %d", cfg1.ClientConfig.LogRetentionDays)
	}

	// UI edit (UpdateClientConfig keeps the stored hash, like the PUT /config handler).
	edited := *cfg1.ClientConfig
	edited.LogRetentionDays = 222
	if err := store.UpdateClientConfig(ctx, &edited); err != nil {
		t.Fatal(err)
	}

	// Restart #1 with the unchanged file must keep the UI value.
	cfg2 := &Config{ConfigStore: store}
	loadClientConfig(ctx, cfg2, newFile())
	if cfg2.ClientConfig.LogRetentionDays != 222 {
		t.Fatalf("restart #1 reverted UI setting: got %d, want 222", cfg2.ClientConfig.LogRetentionDays)
	}
}

// Regression: GORM column default:365 used to replace an explicit 0 on INSERT, so
// Dashboard Auto-delete OFF (log_retention_days=0) flipped back ON after reboot.
func TestLoadClientConfigKeepsAutoDeleteOffAcrossRestart(t *testing.T) {
	SetLogger(gateway.NewDefaultLogger(schemas.LogLevelError))
	ctx := context.Background()
	store, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeSQLite,
		Config:  &configstore.SQLiteConfig{Path: filepath.Join(t.TempDir(), "config.db")},
	}, logger)
	if err != nil {
		t.Fatal(err)
	}

	newFile := func() *ConfigData {
		return &ConfigData{Client: &configstore.ClientConfig{LogRetentionDays: 365}}
	}

	cfg1 := &Config{ConfigStore: store}
	loadClientConfig(ctx, cfg1, newFile())

	edited := *cfg1.ClientConfig
	edited.LogRetentionDays = 0 // Auto-delete OFF
	if err := store.UpdateClientConfig(ctx, &edited); err != nil {
		t.Fatal(err)
	}

	got, err := store.GetClientConfig(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if got == nil || got.LogRetentionDays != 0 {
		t.Fatalf("DB did not keep Auto-delete OFF: got %+v", got)
	}

	cfg2 := &Config{ConfigStore: store}
	loadClientConfig(ctx, cfg2, newFile())
	if cfg2.ClientConfig.LogRetentionDays != 0 {
		t.Fatalf("restart re-enabled Auto-delete: got %d, want 0", cfg2.ClientConfig.LogRetentionDays)
	}
}
