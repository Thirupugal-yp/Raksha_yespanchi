package handlers

import (
	"context"
	"errors"
	"fmt"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/logstore"
	"gorm.io/gorm"
)

// userModelConfigEvicter is implemented by governance managers that cache user-scoped
// model configs; called after a user is deleted.
type userModelConfigEvicter interface {
	DeleteUserModelConfigs(ctx context.Context, userID string)
}

// purgeUserRelations archives the user's prompts and removes the user's persisted relations and
// user row in one transaction: if any step fails, the user, their prompts and their teammates'
// access stay exactly as they were. Any failure is returned so callers never report a successful
// deletion with stale links or sessions.
func purgeUserRelations(ctx context.Context, cs configstore.ConfigStore, lifecycle *PromptLifecycleManager, user *tables.TableUser) error {
	if cs == nil || user == nil || user.ID == "" {
		return errors.New("config store and user are required to delete user relations")
	}
	removedFolderID, err := lifecycle.prepareUserPromptArchive(ctx)
	if err != nil {
		return fmt.Errorf("prepare Removed Users folder: %w", err)
	}

	if err := cs.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		if tx == nil {
			return errors.New("database transaction is unavailable")
		}
		if removedFolderID != "" {
			if err := lifecycle.inTransaction(tx).archiveUserPrompts(ctx, user, removedFolderID); err != nil {
				return fmt.Errorf("move user's prompt to Removed Users: %w", err)
			}
		}
		if user.BudgetID != nil && *user.BudgetID != "" {
			if err := cs.DeleteBudget(ctx, *user.BudgetID, tx); err != nil && !errors.Is(err, configstore.ErrNotFound) {
				return fmt.Errorf("delete user budget %s: %w", *user.BudgetID, err)
			}
		}
		if user.RateLimitID != nil && *user.RateLimitID != "" {
			if err := cs.DeleteRateLimit(ctx, *user.RateLimitID, tx); err != nil && !errors.Is(err, configstore.ErrNotFound) {
				return fmt.Errorf("delete user rate limit %s: %w", *user.RateLimitID, err)
			}
		}
		if tx.Migrator().HasTable(&tables.TableVirtualKeyUser{}) {
			if err := tx.WithContext(ctx).Where("user_id = ?", user.ID).Delete(&tables.TableVirtualKeyUser{}).Error; err != nil {
				return fmt.Errorf("delete user's virtual-key assignments: %w", err)
			}
		}
		if tx.Migrator().HasTable(&tables.TableTeamMember{}) {
			if err := tx.WithContext(ctx).Where("user_id = ?", user.ID).Delete(&tables.TableTeamMember{}).Error; err != nil {
				return fmt.Errorf("delete user's team memberships: %w", err)
			}
		}
		if err := cs.DeleteModelConfigsForScope(ctx, tx, tables.ModelConfigScopeUser, user.ID); err != nil {
			return fmt.Errorf("delete user-scoped model configs: %w", err)
		}
		// Browser AI Target Domains / Guard Rules / Browser Settings assigned to this user.
		if _, err := logstore.PurgeBrowserAIGovernanceScope(ctx, tx, logstore.ScopeUser,
			logstore.UserScopePurgeIDs(user.ID, user.Email, user.Username)...); err != nil {
			return fmt.Errorf("delete user's browser AI assignments: %w", err)
		}
		if err := cs.DeleteSessionsByUsername(ctx, user.Username, tx); err != nil {
			return fmt.Errorf("revoke user's sessions: %w", err)
		}
		if err := cs.DeleteUser(ctx, user.ID, tx); err != nil {
			return fmt.Errorf("delete user row: %w", err)
		}
		return nil
	}); err != nil {
		return err
	}
	GetAuthCache().InvalidateUserSessions(user.Username)
	return nil
}
