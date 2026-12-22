package configstore

import (
	"context"
	"path/filepath"
	"reflect"
	"testing"
)

func TestClientConfigLoggingSettingsPersistAndLoad(t *testing.T) {
	ctx := context.Background()
	store, err := NewConfigStore(ctx, &Config{
		Enabled: true,
		Type:    ConfigStoreTypeSQLite,
		Config:  &SQLiteConfig{Path: filepath.Join(t.TempDir(), "config.db")},
	}, schemaTestLogger{})
	if err != nil {
		t.Fatalf("NewConfigStore failed: %v", err)
	}
	defer func() { _ = store.Close(ctx) }()

	enabled := false
	want := &ClientConfig{
		EnableLogging:                         &enabled,
		DisableContentLogging:                 true,
		AllowPerRequestContentStorageOverride: true,
		AllowPerRequestRawOverride:            true,
		LogRetentionDays:                      0,
		LoggingHeaders:                        []string{"X-Tenant-ID", "x-custom-*"},
		HideDeletedVirtualKeysInFilters:       true,
	}
	if err := store.UpdateClientConfig(ctx, want); err != nil {
		t.Fatalf("UpdateClientConfig failed: %v", err)
	}

	got, err := store.GetClientConfig(ctx)
	if err != nil {
		t.Fatalf("GetClientConfig failed: %v", err)
	}
	if got == nil {
		t.Fatal("GetClientConfig returned nil after save")
	}
	if got.EnableLogging == nil || *got.EnableLogging {
		t.Fatalf("enable_logging = %v, want false", got.EnableLogging)
	}
	if got.DisableContentLogging != want.DisableContentLogging ||
		got.AllowPerRequestContentStorageOverride != want.AllowPerRequestContentStorageOverride ||
		got.AllowPerRequestRawOverride != want.AllowPerRequestRawOverride ||
		got.LogRetentionDays != want.LogRetentionDays ||
		got.HideDeletedVirtualKeysInFilters != want.HideDeletedVirtualKeysInFilters ||
		!reflect.DeepEqual(got.LoggingHeaders, want.LoggingHeaders) {
		t.Fatalf("logging settings did not round-trip: got=%+v want=%+v", got, want)
	}

	enabled = true
	want.EnableLogging = &enabled
	want.DisableContentLogging = false
	want.AllowPerRequestContentStorageOverride = false
	want.AllowPerRequestRawOverride = false
	want.LogRetentionDays = 30
	want.LoggingHeaders = []string{}
	want.HideDeletedVirtualKeysInFilters = false
	if err := store.UpdateClientConfig(ctx, want); err != nil {
		t.Fatalf("UpdateClientConfig second save failed: %v", err)
	}

	got, err = store.GetClientConfig(ctx)
	if err != nil {
		t.Fatalf("GetClientConfig after second save failed: %v", err)
	}
	if got == nil || got.EnableLogging == nil || !*got.EnableLogging {
		t.Fatalf("enable_logging = %v, want true", got)
	}
	if got.DisableContentLogging != want.DisableContentLogging ||
		got.AllowPerRequestContentStorageOverride != want.AllowPerRequestContentStorageOverride ||
		got.AllowPerRequestRawOverride != want.AllowPerRequestRawOverride ||
		got.LogRetentionDays != want.LogRetentionDays ||
		got.HideDeletedVirtualKeysInFilters != want.HideDeletedVirtualKeysInFilters ||
		len(got.LoggingHeaders) != 0 {
		t.Fatalf("logging settings did not round-trip after toggle: got=%+v want=%+v", got, want)
	}
}
