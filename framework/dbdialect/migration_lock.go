package dbdialect

import (
	"context"
	"fmt"
	"strings"
	"time"

	"gorm.io/gorm"
)

const (
	migrationLockTable = "gateway_migration_locks"
	// Default lock TTL; stale rows from crashed pods are stolen after this.
	migrationLockTTL = 15 * time.Minute
)

// TableMigrationLock is a cross-engine migration serialization lock using a
// single-row table. Used when Postgres advisory locks are unavailable
// (Oracle / MySQL / SQL Server / SQLite).
type TableMigrationLock struct {
	db      *gorm.DB
	lockKey string
}

// AcquireTableMigrationLock creates the lock table if needed and inserts a
// unique lock row, retrying until timeout. Stale locks past TTL are deleted.
func AcquireTableMigrationLock(ctx context.Context, db *gorm.DB, lockKey string, timeout, retryInterval time.Duration, logf func(string, ...any)) (*TableMigrationLock, error) {
	if db == nil {
		return nil, fmt.Errorf("db is required")
	}
	if strings.TrimSpace(lockKey) == "" {
		lockKey = "default"
	}
	if logf == nil {
		logf = func(string, ...any) {}
	}

	createSQL := fmt.Sprintf(
		`CREATE TABLE IF NOT EXISTS %s (
			lock_key VARCHAR(128) NOT NULL PRIMARY KEY,
			holder VARCHAR(255) NOT NULL,
			acquired_at TIMESTAMP NOT NULL
		)`, migrationLockTable)
	if err := SafeExec(db.WithContext(ctx), createSQL).Error; err != nil {
		// Table may already exist with slightly different DDL — continue and try insert.
		logf("dbdialect: ensure %s: %v (continuing)", migrationLockTable, err)
	}

	deadline := time.Now().Add(timeout)
	holder := fmt.Sprintf("pid-%d", time.Now().UnixNano())
	attempt := 0
	for {
		attempt++
		// Steal expired locks so a crashed pod cannot block forever.
		cutoff := time.Now().UTC().Add(-migrationLockTTL)
		_ = db.WithContext(ctx).Exec(
			fmt.Sprintf("DELETE FROM %s WHERE lock_key = ? AND acquired_at < ?", migrationLockTable),
			lockKey, cutoff,
		)

		err := db.WithContext(ctx).Exec(
			fmt.Sprintf("INSERT INTO %s (lock_key, holder, acquired_at) VALUES (?, ?, ?)", migrationLockTable),
			lockKey, holder, time.Now().UTC(),
		).Error
		if err == nil {
			if attempt > 1 {
				logf("dbdialect: table migration lock %q acquired after %d attempts", lockKey, attempt)
			}
			return &TableMigrationLock{db: db, lockKey: lockKey}, nil
		}

		if time.Now().After(deadline) {
			return nil, fmt.Errorf(
				"failed to acquire table migration lock %q after %d attempts over %s (last error: %v); "+
					"another Gateway node may be migrating — wait or DELETE FROM %s WHERE lock_key='%s'",
				lockKey, attempt, timeout, err, migrationLockTable, lockKey,
			)
		}
		logf("dbdialect: waiting for table migration lock %q (attempt %d) — retrying in %s", lockKey, attempt, retryInterval)
		select {
		case <-ctx.Done():
			return nil, fmt.Errorf("context cancelled while waiting for migration lock: %w", ctx.Err())
		case <-time.After(retryInterval):
		}
	}
}

// Release deletes the lock row.
func (l *TableMigrationLock) Release(ctx context.Context) {
	if l == nil || l.db == nil {
		return
	}
	_ = l.db.WithContext(ctx).Exec(
		fmt.Sprintf("DELETE FROM %s WHERE lock_key = ?", migrationLockTable),
		l.lockKey,
	)
}
