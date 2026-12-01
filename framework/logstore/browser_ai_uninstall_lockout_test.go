package logstore

import (
	"context"
	"testing"
	"time"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestBrowserAIUninstallLockoutPersistsInDB(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file:uninstall_lockout?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()
	period := 15 * time.Minute

	for i := 1; i <= 5; i++ {
		locked, err := m.IsUninstallLockedOut(ctx, "10.0.0.9", 5, period)
		if err != nil || locked {
			t.Fatalf("attempt %d: should not be locked yet (locked=%v err=%v)", i, locked, err)
		}
		n, err := m.RecordUninstallFailure(ctx, "10.0.0.9", period)
		if err != nil || n != i {
			t.Fatalf("attempt %d: count=%d err=%v", i, n, err)
		}
	}
	// A brand-new manager on the same DB (i.e. after a restart) still sees the lockout.
	m2 := NewBrowserAIManager(db)
	if locked, err := m2.IsUninstallLockedOut(ctx, "10.0.0.9", 5, period); err != nil || !locked {
		t.Fatalf("lockout must survive restart (locked=%v err=%v)", locked, err)
	}
	if locked, _ := m2.IsUninstallLockedOut(ctx, "10.0.0.10", 5, period); locked {
		t.Fatal("other IPs must not be locked")
	}
	if err := m2.ClearUninstallLockout(ctx, "10.0.0.9"); err != nil {
		t.Fatal(err)
	}
	if locked, _ := m2.IsUninstallLockedOut(ctx, "10.0.0.9", 5, period); locked {
		t.Fatal("lockout must clear after success")
	}
}
