package configstore

import (
	"context"
	"fmt"
	"strings"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/dbdialect"
	"github.com/gateway/gateway/framework/migrator"
	"gorm.io/gorm"
)

// widenEncryptedColumnStmts returns dialect-specific ALTER statements that widen
// encrypted SecretVar columns so ciphertext is not truncated.
func widenEncryptedColumnStmts(dialect string, cols []struct{ table, column string }) []string {
	out := make([]string, 0, len(cols))
	for _, c := range cols {
		switch dialect {
		case "postgres":
			out = append(out, fmt.Sprintf("ALTER TABLE %s ALTER COLUMN %s TYPE TEXT", c.table, c.column))
		case "oracle":
			// SafeExec rewrites TEXT→CLOB and ADD COLUMN; MODIFY is native Oracle.
			out = append(out, fmt.Sprintf("ALTER TABLE %s MODIFY %s CLOB", c.table, c.column))
		case "mysql":
			out = append(out, fmt.Sprintf("ALTER TABLE %s MODIFY %s TEXT", c.table, c.column))
		case "sqlserver":
			out = append(out, fmt.Sprintf("ALTER TABLE %s ALTER COLUMN %s NVARCHAR(MAX)", c.table, c.column))
		}
	}
	return out
}

// setColumnNotNull enforces NOT NULL on engines that support it. SQLite is a no-op
// (enforced in app BeforeSave hooks).
func setColumnNotNull(tx *gorm.DB, table, column, mysqlType string) error {
	if tx == nil || tx.Dialector == nil {
		return nil
	}
	dial := strings.ToLower(tx.Dialector.Name())
	switch dial {
	case "sqlite":
		return nil
	case "postgres", "oracle":
		// Oracle SafeExec rewrites ALTER COLUMN … SET NOT NULL → MODIFY … NOT NULL.
		return dbdialect.SafeExec(tx, fmt.Sprintf("ALTER TABLE %s ALTER COLUMN %s SET NOT NULL", table, column)).Error
	case "mysql":
		if strings.TrimSpace(mysqlType) == "" {
			mysqlType = "VARCHAR(255)"
		}
		return dbdialect.SafeExec(tx, fmt.Sprintf("ALTER TABLE %s MODIFY %s %s NOT NULL", table, column, mysqlType)).Error
	case "sqlserver":
		typ := "NVARCHAR(255)"
		if strings.Contains(strings.ToUpper(mysqlType), "32") {
			typ = "NVARCHAR(32)"
		}
		return dbdialect.SafeExec(tx, fmt.Sprintf("ALTER TABLE %s ALTER COLUMN %s %s NOT NULL", table, column, typ)).Error
	default:
		return nil
	}
}

// ensureOauthUserTokenUniqueFallbacks creates non-partial unique indexes on
// Oracle/MySQL where CREATE UNIQUE INDEX … WHERE is skipped by SafeExec.
func ensureOauthUserTokenUniqueFallbacks(tx *gorm.DB, sessionCol string) error {
	if tx == nil || tx.Dialector == nil {
		return nil
	}
	switch strings.ToLower(tx.Dialector.Name()) {
	case "oracle", "mysql":
	default:
		return nil
	}
	fallbacks := []string{
		`CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_user_tokens_user_mcp_np ON oauth_user_tokens (user_id, mcp_client_id)`,
		`CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_user_tokens_vk_mcp_np ON oauth_user_tokens (virtual_key_id, mcp_client_id)`,
	}
	if sessionCol != "" {
		fallbacks = append(fallbacks,
			fmt.Sprintf(`CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_user_tokens_session_mcp_np ON oauth_user_tokens (%s, mcp_client_id)`, sessionCol),
		)
	}
	for _, stmt := range fallbacks {
		if err := dbdialect.SafeExec(tx, stmt).Error; err != nil {
			return fmt.Errorf("create oauth unique fallback index: %w", err)
		}
	}
	return nil
}

func migrationWidenEncryptedVarcharColumnsMultiDB(ctx context.Context, db *gorm.DB, logger schemas.Logger) error {
	migrationName := "widen_encrypted_varchar_columns_multidb_v2"
	logger.Info("[configstore] starting migration %s", migrationName)
	defer logger.Info("[configstore] finished migration %s", migrationName)
	m := migrator.New(db, migrator.DefaultOptions, []*migrator.Migration{{
		ID: migrationName,
		Migrate: func(tx *gorm.DB) error {
			tx = tx.WithContext(ctx)
			dial := strings.ToLower(tx.Dialector.Name())
			if dial == "sqlite" || dial == "postgres" {
				// Postgres already widened in widen_encrypted_varchar_columns; SQLite unbounded.
				return nil
			}
			cols := []struct{ table, column string }{
				{"config_keys", "azure_client_id"},
				{"config_keys", "azure_tenant_id"},
				{"config_keys", "vertex_project_id"},
				{"config_keys", "vertex_project_number"},
				{"config_keys", "vertex_region"},
				{"config_keys", "bedrock_access_key"},
				{"config_keys", "bedrock_region"},
				{"sessions", "token"},
				{"governance_virtual_keys", "value"},
				{"oauth_configs", "code_verifier"},
			}
			if tx.Migrator().HasColumn(&tables.TableKey{}, "azure_api_version") {
				cols = append([]struct{ table, column string }{{"config_keys", "azure_api_version"}}, cols...)
			}
			for _, stmt := range widenEncryptedColumnStmts(dial, cols) {
				if err := dbdialect.SafeExec(tx, stmt).Error; err != nil {
					return fmt.Errorf("widen column (%s): %w", stmt, err)
				}
			}
			return nil
		},
	}})
	return m.Migrate()
}

func migrationEnforceMCPClientIDNotNullMultiDB(ctx context.Context, db *gorm.DB, logger schemas.Logger) error {
	migrationName := "enforce_mcp_client_id_not_null_multidb"
	logger.Info("[configstore] starting migration %s", migrationName)
	defer logger.Info("[configstore] finished migration %s", migrationName)
	m := migrator.New(db, migrator.DefaultOptions, []*migrator.Migration{{
		ID: migrationName,
		Migrate: func(tx *gorm.DB) error {
			tx = tx.WithContext(ctx)
			if !tx.Migrator().HasTable(&tables.TableMCPClient{}) {
				return nil
			}
			if !tx.Migrator().HasColumn(&tables.TableMCPClient{}, "client_id") {
				return nil
			}
			return setColumnNotNull(tx, "config_mcp_clients", "client_id", "VARCHAR(255)")
		},
	}})
	return m.Migrate()
}

func migrationEnforceOauthAuthModeNotNullMultiDB(ctx context.Context, db *gorm.DB, logger schemas.Logger) error {
	migrationName := "enforce_oauth_auth_mode_not_null_multidb"
	logger.Info("[configstore] starting migration %s", migrationName)
	defer logger.Info("[configstore] finished migration %s", migrationName)
	m := migrator.New(db, migrator.DefaultOptions, []*migrator.Migration{{
		ID: migrationName,
		Migrate: func(tx *gorm.DB) error {
			tx = tx.WithContext(ctx)
			if !tx.Migrator().HasTable(&tables.TableOauthUserToken{}) {
				return nil
			}
			if !tx.Migrator().HasColumn(&tables.TableOauthUserToken{}, "auth_mode") {
				return nil
			}
			_ = dbdialect.SafeExec(tx, `DELETE FROM oauth_user_tokens WHERE auth_mode IS NULL OR auth_mode = ''`)
			return setColumnNotNull(tx, "oauth_user_tokens", "auth_mode", "VARCHAR(32)")
		},
	}})
	return m.Migrate()
}

func migrationOauthUserTokenUniqueFallbacksMultiDB(ctx context.Context, db *gorm.DB, logger schemas.Logger) error {
	migrationName := "oauth_user_tokens_unique_fallbacks_multidb"
	logger.Info("[configstore] starting migration %s", migrationName)
	defer logger.Info("[configstore] finished migration %s", migrationName)
	m := migrator.New(db, migrator.DefaultOptions, []*migrator.Migration{{
		ID: migrationName,
		Migrate: func(tx *gorm.DB) error {
			tx = tx.WithContext(ctx)
			if !tx.Migrator().HasTable(&tables.TableOauthUserToken{}) {
				return nil
			}
			sessionCol := "session_id"
			if !tx.Migrator().HasColumn(&tables.TableOauthUserToken{}, "session_id") {
				if tx.Migrator().HasColumn(&tables.TableOauthUserToken{}, "session_token_hash") {
					sessionCol = "session_token_hash"
				} else {
					sessionCol = ""
				}
			}
			return ensureOauthUserTokenUniqueFallbacks(tx, sessionCol)
		},
	}})
	return m.Migrate()
}
