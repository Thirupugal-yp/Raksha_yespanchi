package dbdialect

import (
	"context"
	"testing"
	"time"

	"github.com/glebarez/sqlite"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
)

func TestTableMigrationLockRoundTrip(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file::memory:?cache=shared"), &gorm.Config{
		Logger: gormlogger.Default.LogMode(gormlogger.Silent),
	})
	if err != nil {
		t.Fatalf("open sqlite: %v", err)
	}
	ctx := context.Background()
	lock, err := AcquireTableMigrationLock(ctx, db, "test-lock", 5*time.Second, 50*time.Millisecond, nil)
	if err != nil {
		t.Fatalf("acquire: %v", err)
	}
	// Second acquire should block/fail within short timeout while first held.
	_, err2 := AcquireTableMigrationLock(ctx, db, "test-lock", 200*time.Millisecond, 50*time.Millisecond, nil)
	if err2 == nil {
		t.Fatal("expected second acquire to fail while lock held")
	}
	lock.Release(ctx)
	lock2, err := AcquireTableMigrationLock(ctx, db, "test-lock", 2*time.Second, 50*time.Millisecond, nil)
	if err != nil {
		t.Fatalf("re-acquire after release: %v", err)
	}
	lock2.Release(ctx)
}

func TestLowerColumnOracle(t *testing.T) {
	got := LowerColumn("oracle", "user_prompt_full")
	if got != "LOWER(DBMS_LOB.SUBSTR(user_prompt_full, 4000, 1))" {
		t.Fatalf("got %s", got)
	}
	if LowerColumn("postgres", "x") != "LOWER(x)" {
		t.Fatal("postgres LowerColumn")
	}
}
