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
// user row in one transaction. Prompt-repository teammate revoke issues are logged and do not
// block deleting the account (otherwise Users → Delete returns 500 whenever one teammate update
// fails). Budget/rate-limit FKs are cleared before the owned rows are removed so Postgres FK
// checks cannot abort the delete.
func purgeUserRelations(ctx context.Context, cs configstore.ConfigStore, lifecycle *PromptLifecycleManager, user *tables.TableUser) error {
	if cs == nil || user == nil || user.ID == "" {
		return errors.New("config store and user are required to delete user relations")
	}
	removedFolderID := ""
	if lifecycle != nil {
		id, err := lifecycle.prepareUserPromptArchive(ctx)
		if err != nil {
			// Folder prep must not block governance user delete — continue without archive.
			logLifecycleError("prepare Removed Users folder for user %s: %v (continuing delete)", user.ID, err)
		} else {
			removedFolderID = id
		}
	}

	if err := cs.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		if tx == nil {
			return errors.New("database transaction is unavailable")
		}
		if removedFolderID != "" && lifecycle != nil {
			if err := lifecycle.inTransaction(tx).archiveUserPrompts(ctx, user, removedFolderID); err != nil {
				// Still force-move prompts so teammates do not keep a live folder link.
				logLifecycleError("archive prompts for deleted user %s: %v (force-moving folder)", user.ID, err)
				if moveErr := lifecycle.inTransaction(tx).forceMoveUserPrompts(ctx, user, removedFolderID); moveErr != nil {
					logLifecycleError("force-move prompts for deleted user %s: %v (continuing delete)", user.ID, moveErr)
				}
			}
		}

		budgetID := ""
		if user.BudgetID != nil {
			budgetID = *user.BudgetID
		}
		rateLimitID := ""
		if user.RateLimitID != nil {
			rateLimitID = *user.RateLimitID
		}
		// Clear FK pointers on the user row before deleting owned budget/rate-limit rows.
		if budgetID != "" || rateLimitID != "" {
			if err := tx.WithContext(ctx).Model(&tables.TableUser{}).Where("id = ?", user.ID).
				Updates(map[string]any{"budget_id": nil, "rate_limit_id": nil}).Error; err != nil {
				return fmt.Errorf("clear user budget/rate-limit refs: %w", err)
			}
		}
		if budgetID != "" {
			if err := cs.DeleteBudget(ctx, budgetID, tx); err != nil && !errors.Is(err, configstore.ErrNotFound) {
				return fmt.Errorf("delete user budget %s: %w", budgetID, err)
			}
		}
		if rateLimitID != "" {
			if err := cs.DeleteRateLimit(ctx, rateLimitID, tx); err != nil && !errors.Is(err, configstore.ErrNotFound) {
				return fmt.Errorf("delete user rate limit %s: %w", rateLimitID, err)
			}
		}
		// Any leftover budgets owned via governance_budgets.user_id (not only BudgetID).
		if tx.Migrator().HasTable(&tables.TableBudget{}) {
			if err := tx.WithContext(ctx).Where("user_id = ?", user.ID).Delete(&tables.TableBudget{}).Error; err != nil {
				return fmt.Errorf("delete budgets owned by user: %w", err)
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
			// Missing tables / partial schema must not block Governance → Users delete.
			logLifecycleError("delete user's browser AI assignments for %s: %v (continuing delete)", user.ID, err)
		}
		if err := purgeUserAuthArtifacts(ctx, tx, user.ID); err != nil {
			return err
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

// purgeUserAuthArtifacts removes OAuth / MCP per-user rows keyed by governance user id.
func purgeUserAuthArtifacts(ctx context.Context, tx *gorm.DB, userID string) error {
	if tx == nil || userID == "" {
		return nil
	}
	if tx.Migrator().HasTable(&tables.TableOauthUserToken{}) {
		if err := tx.WithContext(ctx).Where("user_id = ?", userID).Delete(&tables.TableOauthUserToken{}).Error; err != nil {
			return fmt.Errorf("delete user's oauth tokens: %w", err)
		}
	}
	if tx.Migrator().HasTable(&tables.TableOauthUserSession{}) {
		if err := tx.WithContext(ctx).Where("user_id = ?", userID).Delete(&tables.TableOauthUserSession{}).Error; err != nil {
			return fmt.Errorf("delete user's oauth sessions: %w", err)
		}
	}
	if tx.Migrator().HasTable(&tables.TableMCPPerUserHeaderCredential{}) {
		if err := tx.WithContext(ctx).Where("user_id = ?", userID).Delete(&tables.TableMCPPerUserHeaderCredential{}).Error; err != nil {
			return fmt.Errorf("delete user's MCP header credentials: %w", err)
		}
	}
	if tx.Migrator().HasTable(&tables.TableMCPPerUserHeaderFlow{}) {
		if err := tx.WithContext(ctx).Where("user_id = ?", userID).Delete(&tables.TableMCPPerUserHeaderFlow{}).Error; err != nil {
			return fmt.Errorf("delete user's MCP header flows: %w", err)
		}
	}
	return nil
}
