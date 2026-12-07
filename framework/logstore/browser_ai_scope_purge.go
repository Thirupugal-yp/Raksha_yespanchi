package logstore

import (
	"context"
	"fmt"
	"strings"

	"gorm.io/gorm"
)

// PurgeGovernanceScope removes Browser AI Target Websites, Guard Rules, and
// Browser Settings rows assigned to the given governance entity (user / team /
// business_unit / customer). Never deletes Common scope rows.
//
// For scope_type=user, pass every stored identity that may appear in scope_id
// (governance user UUID, email, username) because the UI historically stamped
// email/username into scope_id.
func (m *BrowserAIManager) PurgeGovernanceScope(ctx context.Context, scopeType string, scopeIDs ...string) (int64, error) {
	db := m.GetDB()
	if db == nil {
		return 0, nil
	}
	return PurgeBrowserAIGovernanceScope(ctx, db, scopeType, scopeIDs...)
}

// PurgeBrowserAIGovernanceScope is the DB-level helper used by governance /
// session delete paths that already hold a *gorm.DB (optionally a transaction).
func PurgeBrowserAIGovernanceScope(ctx context.Context, db *gorm.DB, scopeType string, scopeIDs ...string) (int64, error) {
	if db == nil {
		return 0, nil
	}
	st, _ := NormalizeGovernanceScope(scopeType, "x")
	if st == ScopeCommon || st == "" {
		return 0, fmt.Errorf("refusing to purge common/global Browser AI scope")
	}
	ids := uniqueNonEmptyScopeIDs(scopeIDs)
	if len(ids) == 0 {
		return 0, nil
	}

	// Use the caller's handle as-is (may already be a transaction). Nested
	// Transaction() would create a savepoint and hide partial failures from the
	// outer governance delete.
	tx := db.WithContext(ctx)
	var total int64
	if tx.Migrator().HasTable(&BrowserTargetWebsite{}) {
		res := tx.Where("scope_type = ? AND scope_id IN ?", st, ids).Delete(&BrowserTargetWebsite{})
		if res.Error != nil {
			return total, fmt.Errorf("purge browser targets for %s: %w", st, res.Error)
		}
		total += res.RowsAffected
	}
	if tx.Migrator().HasTable(&BrowserTargetApp{}) {
		res := tx.Where("scope_type = ? AND scope_id IN ?", st, ids).Delete(&BrowserTargetApp{})
		if res.Error != nil {
			return total, fmt.Errorf("purge browser target apps for %s: %w", st, res.Error)
		}
		total += res.RowsAffected
	}
	if tx.Migrator().HasTable(&BrowserGuardRule{}) {
		res := tx.Where("scope_type = ? AND scope_id IN ?", st, ids).Delete(&BrowserGuardRule{})
		if res.Error != nil {
			return total, fmt.Errorf("purge browser rules for %s: %w", st, res.Error)
		}
		total += res.RowsAffected
	}
	if tx.Migrator().HasTable(&BrowserControlSettings{}) {
		controlIDs := make([]string, 0, len(ids))
		for _, id := range ids {
			controlIDs = append(controlIDs, ControlsIDForScope(st, id))
		}
		res := tx.Where(
			"(scope_type = ? AND scope_id IN ?) OR id IN ?",
			st, ids, controlIDs,
		).Where("id <> ?", BrowserControlSettingsID).Delete(&BrowserControlSettings{})
		if res.Error != nil {
			return total, fmt.Errorf("purge browser controls for %s: %w", st, res.Error)
		}
		total += res.RowsAffected
	}
	return total, nil
}

func uniqueNonEmptyScopeIDs(raw []string) []string {
	seen := make(map[string]struct{}, len(raw))
	out := make([]string, 0, len(raw))
	for _, id := range raw {
		id = strings.TrimSpace(id)
		if id == "" {
			continue
		}
		// Keep original case for UUID matches, and also a lower-case form for
		// email/username scope_ids stamped by the UI sidebar.
		candidates := []string{id, strings.ToLower(id)}
		for _, c := range candidates {
			if _, ok := seen[c]; ok {
				continue
			}
			seen[c] = struct{}{}
			out = append(out, c)
		}
	}
	return out
}

// UserScopePurgeIDs returns every scope_id value that may have been stored for a user.
func UserScopePurgeIDs(userID, email, username string) []string {
	return uniqueNonEmptyScopeIDs([]string{userID, email, username})
}
