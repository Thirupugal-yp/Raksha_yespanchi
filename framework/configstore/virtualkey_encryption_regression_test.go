package configstore

import (
	"context"
	"testing"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestUpdateVirtualKeyTwiceWithEncryptionPreservesPlaintextAndHash(t *testing.T) {
	encrypt.Init("test-encryption-passphrase-for-vk-regression", nil)
	t.Cleanup(func() {
		encrypt.Init("", nil)
	})

	db, err := gorm.Open(sqlite.Open(":memory:"), &gorm.Config{})
	if err != nil {
		t.Fatalf("open sqlite failed: %v", err)
	}
	if err := db.AutoMigrate(allConfigstoreModels()...); err != nil {
		t.Fatalf("AutoMigrate failed: %v", err)
	}

	store := &RDBConfigStore{logger: schemaTestLogger{}}
	store.db.Store(db)
	ctx := context.Background()

	const rawVK = "sk-uf-e2e-regression-secret-1234"
	vk := &tables.TableVirtualKey{
		ID:       "vk-enc-reg-1",
		Name:     "vk-enc-reg",
		Value:    *schemas.NewSecretVar(rawVK),
		IsActive: new(true),
	}
	if err := store.CreateVirtualKey(ctx, vk); err != nil {
		t.Fatalf("CreateVirtualKey failed: %v", err)
	}
	if got := vk.Value.GetValue(); got != rawVK {
		t.Fatalf("CreateVirtualKey mutated in-memory Value to %q, want %q", got, rawVK)
	}

	loaded, err := store.GetVirtualKey(ctx, vk.ID)
	if err != nil {
		t.Fatalf("GetVirtualKey failed: %v", err)
	}
	// Simulate consecutive UpdateVirtualKey calls on the same loaded struct
	// (e.g., propagateAccessProfile updating rate_limit_id then calendar_aligned).
	loaded.CalendarAligned = true
	if err := store.UpdateVirtualKey(ctx, loaded); err != nil {
		t.Fatalf("first UpdateVirtualKey failed: %v", err)
	}
	if got := loaded.Value.GetValue(); got != rawVK {
		t.Fatalf("first UpdateVirtualKey mutated Value to %q, want %q", got, rawVK)
	}
	loaded.Description = "updated description"
	if err := store.UpdateVirtualKey(ctx, loaded); err != nil {
		t.Fatalf("second UpdateVirtualKey failed: %v", err)
	}
	if got := loaded.Value.GetValue(); got != rawVK {
		t.Fatalf("second UpdateVirtualKey mutated Value to %q, want %q", got, rawVK)
	}

	reloadedByID, err := store.GetVirtualKey(ctx, vk.ID)
	if err != nil {
		t.Fatalf("GetVirtualKey after double update failed: %v", err)
	}
	if got := reloadedByID.Value.GetValue(); got != rawVK {
		t.Fatalf("GetVirtualKey after double update returned %q, want %q (double-encrypted!)", got, rawVK)
	}
	reloadedByVal, err := store.GetVirtualKeyByValue(ctx, rawVK)
	if err != nil {
		t.Fatalf("GetVirtualKeyByValue after double update failed (ValueHash corrupted): %v", err)
	}
	if reloadedByVal.ID != vk.ID || reloadedByVal.Value.GetValue() != rawVK {
		t.Fatalf("GetVirtualKeyByValue mismatch: id=%s val=%q", reloadedByVal.ID, reloadedByVal.Value.GetValue())
	}
}
