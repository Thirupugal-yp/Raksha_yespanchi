package logstore

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"

	"gorm.io/gorm"
)

// BrowserAIAttachmentBlob keeps the bytes of an intercepted upload in the database so they
// survive container restarts and are visible to every gateway node. The on-disk copy under
// APP_DIR/attachments is only a cache; this table is the source of truth until the
// attachment retention window expires.
//
// Data is a []byte, which GORM maps to bytea (Postgres), longblob (MySQL/MariaDB), BLOB
// (SQLite/Oracle) and varbinary(max) (SQL Server).
type BrowserAIAttachmentBlob struct {
	StoredName  string    `gorm:"primaryKey;type:varchar(255)" json:"stored_name"`
	ContentType string    `gorm:"type:varchar(191)" json:"content_type"`
	SizeBytes   int64     `json:"size_bytes"`
	Data        []byte    `json:"-"`
	CreatedAt   time.Time `gorm:"index" json:"created_at"`
}

// TableName pins the table name across dialects.
func (BrowserAIAttachmentBlob) TableName() string { return "browser_ai_attachment_blobs" }

// ErrAttachmentBlobNotFound is returned when no blob is stored under the given name.
var ErrAttachmentBlobNotFound = errors.New("attachment blob not found")

// SaveAttachmentBlob upserts the attachment bytes under storedName.
func (m *BrowserAIManager) SaveAttachmentBlob(ctx context.Context, storedName, contentType string, data []byte) error {
	storedName = strings.TrimSpace(storedName)
	if storedName == "" {
		return fmt.Errorf("stored name is required")
	}
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("browser AI database is not connected")
	}
	if err := m.AutoMigrate(ctx); err != nil {
		return err
	}
	rec := BrowserAIAttachmentBlob{
		StoredName:  storedName,
		ContentType: contentType,
		SizeBytes:   int64(len(data)),
		Data:        data,
		CreatedAt:   time.Now().UTC(),
	}
	return db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if err := tx.Where("stored_name = ?", storedName).Delete(&BrowserAIAttachmentBlob{}).Error; err != nil {
			return err
		}
		return tx.Create(&rec).Error
	})
}

// GetAttachmentBlob returns the stored bytes, content type and creation time.
func (m *BrowserAIManager) GetAttachmentBlob(ctx context.Context, storedName string) ([]byte, string, time.Time, error) {
	db := m.GetDB()
	if db == nil {
		return nil, "", time.Time{}, fmt.Errorf("browser AI database is not connected")
	}
	var rec BrowserAIAttachmentBlob
	res := db.WithContext(ctx).Where("stored_name = ?", strings.TrimSpace(storedName)).Limit(1).Find(&rec)
	if res.Error != nil {
		return nil, "", time.Time{}, res.Error
	}
	if res.RowsAffected == 0 {
		return nil, "", time.Time{}, ErrAttachmentBlobNotFound
	}
	return rec.Data, rec.ContentType, rec.CreatedAt, nil
}

// PurgeAttachmentBlobsBefore deletes blobs created before cutoff and returns their names so
// callers can clear the matching log references.
func (m *BrowserAIManager) PurgeAttachmentBlobsBefore(ctx context.Context, cutoff time.Time) ([]string, error) {
	db := m.GetDB()
	if db == nil {
		return nil, nil
	}
	var names []string
	if err := db.WithContext(ctx).Model(&BrowserAIAttachmentBlob{}).
		Where("created_at < ?", cutoff).Pluck("stored_name", &names).Error; err != nil {
		return nil, err
	}
	if len(names) == 0 {
		return nil, nil
	}
	if err := db.WithContext(ctx).Where("created_at < ?", cutoff).Delete(&BrowserAIAttachmentBlob{}).Error; err != nil {
		return nil, err
	}
	return names, nil
}
