package handlers

import (
	"context"
	"sync"

	"github.com/gateway/gateway/framework/logstore"
	"gorm.io/gorm"
)

// browserAIScopePurger removes Browser AI rows scoped to a deleted governance entity.
// Registered once when BrowserAIHandler boots (same configstore DB).
type browserAIScopePurger func(ctx context.Context, db *gorm.DB, scopeType string, scopeIDs ...string) error

var (
	browserAIScopePurgerMu sync.RWMutex
	browserAIScopePurgerFn browserAIScopePurger
)

func registerBrowserAIScopePurger(fn browserAIScopePurger) {
	browserAIScopePurgerMu.Lock()
	browserAIScopePurgerFn = fn
	browserAIScopePurgerMu.Unlock()
}

// purgeBrowserAIGovernanceScope best-effort cleans Target Domains / Guard Rules /
// Browser Settings for a deleted user, team, customer, or business unit.
// Safe when Browser AI was never initialized (no-op).
func purgeBrowserAIGovernanceScope(ctx context.Context, db *gorm.DB, scopeType string, scopeIDs ...string) {
	browserAIScopePurgerMu.RLock()
	fn := browserAIScopePurgerFn
	browserAIScopePurgerMu.RUnlock()
	if fn == nil {
		// Fallback: call logstore helper directly when the handler hasn't registered yet
		// (unit tests / early deletes). Tables missing → no-op via HasTable checks.
		_, _ = logstore.PurgeBrowserAIGovernanceScope(ctx, db, scopeType, scopeIDs...)
		return
	}
	_ = fn(ctx, db, scopeType, scopeIDs...)
}
