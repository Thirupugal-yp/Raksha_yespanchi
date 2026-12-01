package logstore

import (
	"context"
	"errors"
	"fmt"
	"time"

	"gorm.io/gorm"
)

// BrowserAIUninstallLockout persists failed uninstall-key attempts per client IP so the
// 15-minute lockout survives restarts and is shared by every gateway node using the DB.
type BrowserAIUninstallLockout struct {
	ClientIP  string    `gorm:"primaryKey;type:varchar(100)" json:"client_ip"`
	Failures  int       `json:"failures"`
	LastFail  time.Time `gorm:"index" json:"last_fail"`
	UpdatedAt time.Time `json:"updated_at"`
}

func (BrowserAIUninstallLockout) TableName() string { return "browser_ai_uninstall_lockouts" }

var errUninstallLockoutNoDB = errors.New("browser AI database is not connected")

// IsUninstallLockedOut reports whether ip has reached maxFailures within period.
func (m *BrowserAIManager) IsUninstallLockedOut(ctx context.Context, ip string, maxFailures int, period time.Duration) (bool, error) {
	db := m.GetDB()
	if db == nil {
		return false, errUninstallLockoutNoDB
	}
	var row BrowserAIUninstallLockout
	err := db.WithContext(ctx).Where("client_ip = ?", ip).Limit(1).Find(&row).Error
	if err != nil {
		return false, err
	}
	if row.ClientIP == "" {
		return false, nil
	}
	return row.Failures >= maxFailures && time.Since(row.LastFail) <= period, nil
}

// RecordUninstallFailure increments the failure counter for ip (resetting it when the
// previous failure is older than period) and returns the new count.
func (m *BrowserAIManager) RecordUninstallFailure(ctx context.Context, ip string, period time.Duration) (int, error) {
	db := m.GetDB()
	if db == nil {
		return 0, errUninstallLockoutNoDB
	}
	count := 0
	err := db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var row BrowserAIUninstallLockout
		if err := tx.Where("client_ip = ?", ip).Limit(1).Find(&row).Error; err != nil {
			return err
		}
		now := time.Now().UTC()
		if row.ClientIP == "" || time.Since(row.LastFail) > period {
			row.Failures = 0
		}
		row.ClientIP = ip
		row.Failures++
		row.LastFail = now
		row.UpdatedAt = now
		count = row.Failures
		// delete+insert keeps this portable across all SQL dialects (no ON CONFLICT).
		if err := tx.Where("client_ip = ?", ip).Delete(&BrowserAIUninstallLockout{}).Error; err != nil {
			return err
		}
		return tx.Create(&row).Error
	})
	if err != nil {
		return 0, fmt.Errorf("record uninstall failure: %w", err)
	}
	return count, nil
}

// ClearUninstallLockout removes the failure record for ip after a successful verification.
func (m *BrowserAIManager) ClearUninstallLockout(ctx context.Context, ip string) error {
	db := m.GetDB()
	if db == nil {
		return errUninstallLockoutNoDB
	}
	return db.WithContext(ctx).Where("client_ip = ?", ip).Delete(&BrowserAIUninstallLockout{}).Error
}
