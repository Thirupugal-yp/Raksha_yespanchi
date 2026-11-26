package dbdialect

import (
	"errors"
	"strings"
	"testing"
)

func TestAdaptSQLOracleBooleanAndIFNotExists(t *testing.T) {
	out, skip := AdaptSQL("oracle", "ALTER TABLE config_client ADD COLUMN allow_direct_keys BOOLEAN DEFAULT FALSE")
	if skip {
		t.Fatal("should not skip")
	}
	upper := strings.ToUpper(out)
	if strings.Contains(upper, "BOOLEAN") || strings.Contains(upper, "FALSE") {
		t.Fatalf("bool not rewritten: %s", out)
	}
	if !strings.Contains(upper, "NUMBER(1)") || !strings.Contains(out, "DEFAULT 0") {
		t.Fatalf("expected NUMBER(1) DEFAULT 0, got %s", out)
	}
}

func TestAdaptSQLOracleCreateIndex(t *testing.T) {
	out, skip := AdaptSQL("oracle", "CREATE INDEX IF NOT EXISTS idx_logs_status ON logs(status)")
	if skip {
		t.Fatal("should not skip")
	}
	if strings.Contains(strings.ToUpper(out), "IF NOT EXISTS") {
		t.Fatalf("IF NOT EXISTS not stripped: %s", out)
	}
	if !strings.Contains(strings.ToUpper(out), "CREATE INDEX") {
		t.Fatalf("expected CREATE INDEX: %s", out)
	}
}

func TestAdaptSQLSkipGin(t *testing.T) {
	_, skip := AdaptSQL("oracle", "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx ON logs USING gin (metadata)")
	if !skip {
		t.Fatal("GIN index should be skipped")
	}
}

func TestAdaptSQLOracleAlterSetNotNull(t *testing.T) {
	out, skip := AdaptSQL("oracle", "ALTER TABLE config_mcp_clients ALTER COLUMN client_id SET NOT NULL")
	if skip {
		t.Fatal("should not skip")
	}
	if out != "ALTER TABLE config_mcp_clients MODIFY client_id NOT NULL" {
		t.Fatalf("got %q", out)
	}
}

func TestIsIgnorableOracle(t *testing.T) {
	if !IsIgnorableDDLError("oracle", errors.New("ORA-00955: name is already used by an existing object")) {
		t.Fatal("expected ignorable")
	}
	if IsIgnorableDDLError("oracle", errors.New("ORA-00933: SQL command not properly ended")) {
		t.Fatal("syntax error must not be ignored")
	}
}

func TestAdaptSQLSkipsPostgresOnly(t *testing.T) {
	samples := []string{
		"CREATE SEQUENCE IF NOT EXISTS logs_inc_number_seq",
		"ALTER SEQUENCE logs_inc_number_seq OWNED BY logs.inc_number",
		"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx ON logs USING gin (metadata)",
		"DROP MATERIALIZED VIEW IF EXISTS mv_logs_filterdata CASCADE",
		"DROP FUNCTION IF EXISTS gateway_safe_jsonb(text)",
		"PRAGMA foreign_keys = OFF",
		"ALTER TABLE logs ALTER COLUMN inc_number SET DEFAULT nextval('logs_inc_number_seq')",
	}
	for _, s := range samples {
		if _, skip := AdaptSQL("oracle", s); !skip {
			t.Fatalf("expected skip for %q", s)
		}
		if _, skip := AdaptSQL("sqlserver", s); !skip {
			t.Fatalf("expected skip for sqlserver %q", s)
		}
	}
}

func TestAdaptSQLOracleCreateTable(t *testing.T) {
	in := `CREATE TABLE IF NOT EXISTS distributed_locks (
					lock_key VARCHAR(255) PRIMARY KEY,
					holder_id VARCHAR(255) NOT NULL,
					expires_at TIMESTAMP NOT NULL,
					created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
				)`
	out, skip := AdaptSQL("oracle", in)
	if skip {
		t.Fatal("should not skip create table")
	}
	if strings.Contains(strings.ToUpper(out), "IF NOT EXISTS") {
		t.Fatalf("IF NOT EXISTS left in: %s", out)
	}
	if !strings.Contains(strings.ToUpper(out), "CREATE TABLE") {
		t.Fatalf("expected CREATE TABLE: %s", out)
	}
}

func TestAdaptSQLServerDropsBareIndex(t *testing.T) {
	_, skip := AdaptSQL("sqlserver", "DROP INDEX IF EXISTS idx_logs_status")
	if !skip {
		t.Fatal("bare DROP INDEX must skip on sqlserver")
	}
}

func TestAdaptSQLAddColumnAndMySQLAndOracleEmptyChecks(t *testing.T) {
	for _, dial := range []string{"oracle", "sqlserver"} {
		out, skip := AdaptSQL(dial, "ALTER TABLE config_client ADD COLUMN allow_direct_keys BOOLEAN DEFAULT FALSE")
		if skip {
			t.Fatalf("%s should not skip ADD COLUMN", dial)
		}
		if strings.Contains(strings.ToUpper(out), "ADD COLUMN") {
			t.Fatalf("%s left ADD COLUMN keyword: %s", dial, out)
		}
	}

	out, skip := AdaptSQL("mysql", "CREATE INDEX IF NOT EXISTS idx_logs_status ON logs(status)")
	if skip || strings.Contains(strings.ToUpper(out), "IF NOT EXISTS") {
		t.Fatalf("mysql CREATE INDEX rewrite invalid: skip=%v out=%s", skip, out)
	}
	if _, skip := AdaptSQL("mysql", "CREATE UNIQUE INDEX IF NOT EXISTS idx_u ON governance_users (LOWER(email)) WHERE email IS NOT NULL"); !skip {
		t.Fatal("mysql must skip partial unique indexes")
	}
	if _, skip := AdaptSQL("mysql", "DROP INDEX IF EXISTS idx_logs_status"); !skip {
		t.Fatal("mysql must skip bare DROP INDEX without ON")
	}

	out, skip = AdaptSQL("sqlserver", "ALTER TABLE oauth2_refresh_tokens RENAME COLUMN bf_mode TO uf_mode")
	if skip || !strings.Contains(out, "sp_rename 'oauth2_refresh_tokens.bf_mode', 'uf_mode', 'COLUMN'") {
		t.Fatalf("unexpected sqlserver rename rewrite: skip=%v out=%s", skip, out)
	}

	out, skip = AdaptSQL("oracle", "SELECT id FROM governance_virtual_keys WHERE team_id != '' OR status = ''")
	if skip || strings.Contains(out, "!= ''") || strings.Contains(out, "= ''") {
		t.Fatalf("oracle empty string comparison not rewritten: %s", out)
	}
	setOut, _ := AdaptSQL("oracle", "UPDATE browser_control_settings SET scope_id = '' WHERE scope_id = ''")
	if !strings.Contains(setOut, "SET scope_id = ''") || !strings.Contains(setOut, "WHERE scope_id IS NULL") {
		t.Fatalf("oracle SET should remain untouched while WHERE rewritten: %s", setOut)
	}
}
