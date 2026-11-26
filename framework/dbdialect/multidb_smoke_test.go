package dbdialect

import (
	"os"
	"strings"
	"testing"
	"time"

	"gorm.io/driver/postgres"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
)

// migrationSQLCorpus covers the Postgres-flavored statements that historically
// broke Oracle / SQL Server startups. Every entry must AdaptSQL without panic
// and either rewrite cleanly or skip.
var migrationSQLCorpus = []string{
	"ALTER TABLE config_client ADD COLUMN allow_direct_keys BOOLEAN DEFAULT FALSE",
	"CREATE UNIQUE INDEX IF NOT EXISTS idx_key_name ON config_keys (name)",
	"CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON logs(timestamp)",
	"CREATE TABLE IF NOT EXISTS distributed_locks (lock_key VARCHAR(255) PRIMARY KEY, holder_id VARCHAR(255) NOT NULL, expires_at TIMESTAMP NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
	"ALTER TABLE config_mcp_clients ALTER COLUMN client_id SET NOT NULL",
	"ALTER TABLE config_keys ALTER COLUMN azure_api_version TYPE TEXT",
	"UPDATE config_keys SET enabled = TRUE WHERE enabled IS NULL",
	"UPDATE config_client SET compat_should_convert_params = FALSE",
	"DROP INDEX IF EXISTS idx_logs_histogram_cover",
	"DROP TABLE IF EXISTS distributed_locks",
	"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_governance_customers_name ON governance_customers (name)",
	"CREATE SEQUENCE IF NOT EXISTS logs_inc_number_seq",
	"ALTER SEQUENCE logs_inc_number_seq OWNED BY logs.inc_number",
	"ALTER TABLE logs ALTER COLUMN inc_number SET DEFAULT nextval('logs_inc_number_seq')",
	"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_logs_metadata_gin ON logs USING gin ((metadata::jsonb) jsonb_path_ops)",
	"DROP MATERIALIZED VIEW IF EXISTS mv_logs_filterdata CASCADE",
	"DROP FUNCTION IF EXISTS gateway_safe_jsonb(text)",
	"PRAGMA foreign_keys = OFF",
	"CREATE UNIQUE INDEX idx_governance_users_email_unique ON governance_users (email) WHERE email IS NOT NULL AND email <> ''",
}

func TestAdaptSQLCorpusOracleAndSQLServer(t *testing.T) {
	for _, dial := range []string{"oracle", "sqlserver"} {
		for _, sql := range migrationSQLCorpus {
			out, skip := AdaptSQL(dial, sql)
			if skip {
				continue
			}
			u := strings.ToUpper(out)
			if dial == "oracle" {
				if strings.Contains(u, "BOOLEAN") || strings.Contains(u, "IF NOT EXISTS") || strings.Contains(u, " CONCURRENTLY") {
					t.Fatalf("%s left unsafe tokens in: %s → %s", dial, sql, out)
				}
				if strings.Contains(u, "DEFAULT FALSE") || strings.Contains(u, "DEFAULT TRUE") {
					t.Fatalf("%s left bool defaults: %s → %s", dial, sql, out)
				}
			}
			if dial == "sqlserver" && strings.Contains(u, "BOOLEAN") {
				t.Fatalf("sqlserver left BOOLEAN: %s → %s", sql, out)
			}
		}
	}
}

// TestLivePostgresSmoke connects using DB_* env (or defaults from project .env
// conventions) and creates/drops a tiny smoke table via SafeExec.
// Skips when DB is unreachable.
func TestLivePostgresSmoke(t *testing.T) {
	host := envOr("DB_HOST", "")
	port := envOr("DB_PORT", "5432")
	name := envOr("DB_NAME", "")
	user := envOr("DB_USER", "")
	pass := envOr("DB_PASSWORD", "")
	ssl := envOr("DB_SSL_MODE", "disable")
	if host == "" || name == "" || user == "" {
		t.Skip("DB_HOST/DB_NAME/DB_USER not set — skip live postgres smoke")
	}
	// Only run when explicitly requested or DB_TYPE is postgres.
	dbType := strings.ToLower(envOr("DB_TYPE", "postgres"))
	if dbType != "postgres" && dbType != "postgresql" && envOr("RUN_PG_SMOKE", "") != "1" {
		// Still allow when caller set RUN_PG_SMOKE=1
		if envOr("RUN_PG_SMOKE", "") != "1" {
			t.Skip("set RUN_PG_SMOKE=1 to force postgres smoke against DB_*")
		}
	}

	dsn := "host=" + host + " port=" + port + " user=" + user + " password=" + pass + " dbname=" + name + " sslmode=" + ssl + " connect_timeout=8"
	db, err := gorm.Open(postgres.Open(dsn), &gorm.Config{Logger: gormlogger.Default.LogMode(gormlogger.Silent)})
	if err != nil {
		t.Skipf("postgres unreachable: %v", err)
	}
	sqlDB, err := db.DB()
	if err != nil {
		t.Fatalf("sql.DB: %v", err)
	}
	defer sqlDB.Close()
	sqlDB.SetConnMaxLifetime(30 * time.Second)

	if err := sqlDB.Ping(); err != nil {
		t.Skipf("postgres ping failed: %v", err)
	}

	table := "gateway_multidb_smoke_pg"
	if err := SafeExec(db, `CREATE TABLE IF NOT EXISTS `+table+` (
		id VARCHAR(64) PRIMARY KEY,
		payload TEXT,
		flag BOOLEAN DEFAULT FALSE,
		created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
	)`).Error; err != nil {
		t.Fatalf("create smoke table: %v", err)
	}
	id := "smoke-" + time.Now().UTC().Format("150405")
	if err := SafeExec(db, `INSERT INTO `+table+` (id, payload, flag) VALUES (?, ?, ?)`, id, "hello-postgres", true).Error; err != nil {
		t.Fatalf("insert: %v", err)
	}
	var got string
	if err := db.Raw(`SELECT payload FROM `+table+` WHERE id = ?`, id).Scan(&got).Error; err != nil {
		t.Fatalf("select: %v", err)
	}
	if got != "hello-postgres" {
		t.Fatalf("got payload %q", got)
	}
	_ = SafeExec(db, `DROP TABLE IF EXISTS `+table)
	t.Log("postgres smoke OK: create + insert + select + drop")
}

func envOr(k, def string) string {
	if v := strings.TrimSpace(os.Getenv(k)); v != "" {
		return v
	}
	return def
}
