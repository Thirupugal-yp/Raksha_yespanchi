package configstore

import (
	"strings"

	"gorm.io/gorm"
)

// dialectNeedsManualUpsert reports engines where GORM OnConflict/MERGE only
// matches primary keys (not unique secondary columns), so callers must
// First+Save or Create by unique business key.
func dialectNeedsManualUpsert(db *gorm.DB) bool {
	if db == nil || db.Dialector == nil {
		return false
	}
	switch strings.ToLower(db.Dialector.Name()) {
	case "oracle", "sqlserver":
		return true
	default:
		return false
	}
}
