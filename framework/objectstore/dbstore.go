package objectstore

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"sync"
	"time"

	"gorm.io/gorm"
)

// DBObject is the table row behind DBStore. Data is []byte, which GORM maps to bytea
// (Postgres), longblob (MySQL/MariaDB), BLOB (SQLite/Oracle) and varbinary(max) (SQL Server).
type DBObject struct {
	// Key is capped at 450 chars so the primary key stays under SQL Server's 900-byte index limit.
	Key       string    `gorm:"column:object_key;primaryKey;type:varchar(450)"`
	Data      []byte    `gorm:"column:data"`
	Tags      string    `gorm:"column:tags;type:text"`
	CreatedAt time.Time `gorm:"column:created_at;index"`
	UpdatedAt time.Time `gorm:"column:updated_at"`
}

// TableName pins the table name across dialects.
func (DBObject) TableName() string { return "gateway_object_store" }

// DBStore is an ObjectStore backed by the SQL database. It is the fallback used when no
// S3/GCS store is configured, so files are never kept only on local disk.
type DBStore struct {
	db      *gorm.DB
	once    sync.Once
	initErr error
}

// NewDBStore returns an ObjectStore that keeps objects in the given database.
func NewDBStore(db *gorm.DB) *DBStore { return &DBStore{db: db} }

func (s *DBStore) ready(ctx context.Context) error {
	s.once.Do(func() {
		s.initErr = s.db.WithContext(ctx).AutoMigrate(&DBObject{})
	})
	return s.initErr
}

// Put stores (or replaces) an object.
func (s *DBStore) Put(ctx context.Context, key string, data []byte, tags map[string]string) error {
	if len(key) == 0 || len(key) > 450 {
		return fmt.Errorf("object key length must be 1..450, got %d", len(key))
	}
	if err := s.ready(ctx); err != nil {
		return err
	}
	tagJSON := ""
	if len(tags) > 0 {
		if b, err := json.Marshal(tags); err == nil {
			tagJSON = string(b)
		}
	}
	now := time.Now().UTC()
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if err := tx.Where("object_key = ?", key).Delete(&DBObject{}).Error; err != nil {
			return err
		}
		return tx.Create(&DBObject{Key: key, Data: data, Tags: tagJSON, CreatedAt: now, UpdatedAt: now}).Error
	})
}

// Get returns the object bytes, or an error if it does not exist.
func (s *DBStore) Get(ctx context.Context, key string) ([]byte, error) {
	if err := s.ready(ctx); err != nil {
		return nil, err
	}
	var obj DBObject
	res := s.db.WithContext(ctx).Where("object_key = ?", key).Limit(1).Find(&obj)
	if res.Error != nil {
		return nil, res.Error
	}
	if res.RowsAffected == 0 {
		return nil, fmt.Errorf("object %q not found", key)
	}
	return obj.Data, nil
}

// likeEscape escapes LIKE wildcards using '!' (supported by ESCAPE on every dialect).
func likeEscape(s string) string {
	r := strings.NewReplacer("!", "!!", "%", "!%", "_", "!_", "[", "![")
	return r.Replace(s)
}

// ListByPrefix lists objects whose key starts with prefix (metadata only).
func (s *DBStore) ListByPrefix(ctx context.Context, prefix string) ([]ObjectInfo, error) {
	if err := s.ready(ctx); err != nil {
		return nil, err
	}
	var rows []DBObject
	q := s.db.WithContext(ctx).Select("object_key", "created_at", "updated_at")
	if prefix != "" {
		q = q.Where("object_key LIKE ? ESCAPE '!'", likeEscape(prefix)+"%")
	}
	if err := q.Order("object_key").Find(&rows).Error; err != nil {
		return nil, err
	}
	out := make([]ObjectInfo, 0, len(rows))
	for _, r := range rows {
		mod := r.UpdatedAt
		if mod.IsZero() {
			mod = r.CreatedAt
		}
		out = append(out, ObjectInfo{Key: r.Key, LastModified: mod})
	}
	return out, nil
}

// Delete removes one object.
func (s *DBStore) Delete(ctx context.Context, key string) error {
	return s.DeleteBatch(ctx, []string{key})
}

// DeleteBatch removes several objects.
func (s *DBStore) DeleteBatch(ctx context.Context, keys []string) error {
	if len(keys) == 0 {
		return nil
	}
	if err := s.ready(ctx); err != nil {
		return err
	}
	const chunk = 500
	for i := 0; i < len(keys); i += chunk {
		end := min(i+chunk, len(keys))
		if err := s.db.WithContext(ctx).Where("object_key IN ?", keys[i:end]).Delete(&DBObject{}).Error; err != nil {
			return err
		}
	}
	return nil
}

// Ping verifies the database is reachable.
func (s *DBStore) Ping(ctx context.Context) error {
	sqlDB, err := s.db.DB()
	if err != nil {
		return err
	}
	return sqlDB.PingContext(ctx)
}

// Close is a no-op: the database connection is owned by the config store.
func (s *DBStore) Close() error { return nil }

var _ ObjectStore = (*DBStore)(nil)
