// Command multidb_smoke live-tests DB engines using project .env.
//
//	cd framework && go run ./cmd/multidb_smoke
//
// Always runs: AdaptSQL corpus + SQLite full configstore/logstore migrate+CRUD.
// Also runs round-trip against any reachable engine from env:
//
//	DB_* (postgres when DB_TYPE=postgres or always tries ping)
//	ORACLE_HOST / DB_SERVICE_NAME (oracle)
//	MYSQL_HOST or DB_* with SMOKE_MYSQL=1
//	MSSQL_HOST or DB_* with SMOKE_MSSQL=1
package main

import (
	"bufio"
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/dbdialect"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/framework/mysqlconn"
	"github.com/gateway/gateway/framework/oracleconn"
	"github.com/gateway/gateway/framework/sqlserverconn"
	oracle "github.com/godoes/gorm-oracle"
	"gorm.io/driver/mysql"
	"gorm.io/driver/postgres"
	"gorm.io/driver/sqlserver"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
	"gorm.io/gorm/schema"
)

type smokeLogger struct{}

func (smokeLogger) Debug(string, ...any)                   {}
func (smokeLogger) Info(msg string, args ...any)           { fmt.Printf("[info] "+msg+"\n", args...) }
func (smokeLogger) Warn(msg string, args ...any)           { fmt.Printf("[warn] "+msg+"\n", args...) }
func (smokeLogger) Error(msg string, args ...any)          { fmt.Printf("[error] "+msg+"\n", args...) }
func (smokeLogger) Fatal(msg string, args ...any)          { fmt.Printf("[fatal] "+msg+"\n", args...) }
func (smokeLogger) SetLevel(schemas.LogLevel)              {}
func (smokeLogger) SetOutputType(schemas.LoggerOutputType) {}
func (smokeLogger) LogHTTPRequest(schemas.LogLevel, string) schemas.LogEventBuilder {
	return schemas.NoopLogEvent
}

func main() {
	loadDotEnv()
	failed := 0

	fmt.Println("=== Multi-DB smoke test ===")
	fmt.Printf("DB_TYPE=%s DB_HOST=%s DB_PORT=%s\n", getenv("DB_TYPE"), getenv("DB_HOST"), getenv("DB_PORT"))

	if err := testDialectCorpus(); err != nil {
		fmt.Printf("DIALECT: FAIL — %v\n", err)
		failed++
	} else {
		fmt.Println("DIALECT: PASS — AdaptSQL corpus clean")
	}

	if err := testSQLiteStores(); err != nil {
		fmt.Printf("SQLITE_STORES: FAIL — %v\n", err)
		failed++
	} else {
		fmt.Println("SQLITE_STORES: PASS — migrate + session/provider/VK/browser-ai/log CRUD")
	}

	if err := testPostgres(); err != nil {
		fmt.Printf("POSTGRES: FAIL — %v\n", err)
		failed++
	} else {
		fmt.Println("POSTGRES: PASS — connect + create table + insert + select + drop")
	}
	if err := testPostgresStores(); err != nil {
		fmt.Printf("POSTGRES_STORES: FAIL — %v\n", err)
		failed++
	} else {
		fmt.Println("POSTGRES_STORES: PASS — migrate + CRUD")
	}

	if shouldTryOracle() {
		if err := testOracle(); err != nil {
			fmt.Printf("ORACLE: FAIL — %v\n", err)
			failed++
		} else {
			fmt.Println("ORACLE: PASS — connect + create table + insert + select + drop")
		}
		if err := testOracleStores(); err != nil {
			fmt.Printf("ORACLE_STORES: FAIL — %v\n", err)
			failed++
		} else {
			fmt.Println("ORACLE_STORES: PASS — migrate + CRUD")
		}
	} else {
		fmt.Println("ORACLE: SKIP — set ORACLE_HOST or DB_SERVICE_NAME to enable")
	}

	if shouldTryMySQL() {
		if err := testMySQL(); err != nil {
			fmt.Printf("MYSQL: FAIL — %v\n", err)
			failed++
		} else {
			fmt.Println("MYSQL: PASS — connect + round-trip")
		}
		if err := testMySQLStores(); err != nil {
			fmt.Printf("MYSQL_STORES: FAIL — %v\n", err)
			failed++
		} else {
			fmt.Println("MYSQL_STORES: PASS — migrate + CRUD")
		}
	} else {
		fmt.Println("MYSQL: SKIP — set SMOKE_MYSQL=1 or MYSQL_HOST")
	}

	if shouldTryMSSQL() {
		if err := testSQLServer(); err != nil {
			fmt.Printf("SQLSERVER: FAIL — %v\n", err)
			failed++
		} else {
			fmt.Println("SQLSERVER: PASS — connect + round-trip")
		}
		if err := testSQLServerStores(); err != nil {
			fmt.Printf("SQLSERVER_STORES: FAIL — %v\n", err)
			failed++
		} else {
			fmt.Println("SQLSERVER_STORES: PASS — migrate + CRUD")
		}
	} else {
		fmt.Println("SQLSERVER: SKIP — set SMOKE_MSSQL=1 or MSSQL_HOST")
	}

	if failed > 0 {
		fmt.Printf("\nRESULT: %d failure(s)\n", failed)
		os.Exit(1)
	}
	fmt.Println("\nRESULT: ALL PASS")
}

func shouldTryOracle() bool {
	return getenv("ORACLE_HOST") != "" || getenv("DB_SERVICE_NAME") != "" || strings.EqualFold(getenv("DB_TYPE"), "oracle")
}

func shouldTryMySQL() bool {
	return getenv("SMOKE_MYSQL") == "1" || getenv("MYSQL_HOST") != "" ||
		strings.EqualFold(getenv("DB_TYPE"), "mysql") || strings.EqualFold(getenv("DB_TYPE"), "mariadb")
}

func shouldTryMSSQL() bool {
	return getenv("SMOKE_MSSQL") == "1" || getenv("MSSQL_HOST") != "" ||
		strings.EqualFold(getenv("DB_TYPE"), "sqlserver") || strings.EqualFold(getenv("DB_TYPE"), "mssql")
}

func testSQLiteStores() error {
	ctx := context.Background()
	dir, err := os.MkdirTemp("", "multidb-smoke-sqlite-*")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	cfgPath := filepath.Join(dir, "config.db")
	logPath := filepath.Join(dir, "logs.db")
	cs, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeSQLite,
		Config:  &configstore.SQLiteConfig{Path: cfgPath},
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("configstore: %w", err)
	}
	defer cs.Close(ctx)
	ls, err := logstore.NewLogStore(ctx, &logstore.Config{
		Enabled: true,
		Type:    logstore.LogStoreTypeSQLite,
		Config:  &logstore.SQLiteConfig{Path: logPath},
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("logstore: %w", err)
	}
	defer ls.Close(ctx)
	return storeCRUD(ctx, cs, ls)
}

func testPostgresStores() error {
	pg := configstore.PostgresConfig{
		Host:     secret(getenv("DB_HOST")),
		Port:     secret(firstNonEmpty(getenv("DB_PORT"), "5432")),
		User:     secret(getenv("DB_USER")),
		Password: secret(getenv("DB_PASSWORD")),
		DBName:   secret(getenv("DB_NAME")),
		SSLMode:  secret(firstNonEmpty(getenv("DB_SSL_MODE"), "disable")),
	}
	ctx := context.Background()
	cs, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypePostgres,
		Config:  &pg,
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("configstore: %w", err)
	}
	defer cs.Close(ctx)
	ls, err := logstore.NewLogStore(ctx, &logstore.Config{
		Enabled: true,
		Type:    logstore.LogStoreTypePostgres,
		Config:  &logstore.PostgresConfig{Config: pg},
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("logstore: %w", err)
	}
	defer ls.Close(ctx)
	return storeCRUD(ctx, cs, ls)
}

func testOracleStores() error {
	cfg := oracleEnvConfig()
	if err := oracleconn.Validate(cfg); err != nil {
		return err
	}
	ctx := context.Background()
	cs, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeOracle,
		Config:  cfg,
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("configstore: %w", err)
	}
	defer cs.Close(ctx)
	ls, err := logstore.NewLogStore(ctx, &logstore.Config{
		Enabled: true,
		Type:    logstore.LogStoreTypeOracle,
		Config:  cfg,
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("logstore: %w", err)
	}
	defer ls.Close(ctx)
	return storeCRUD(ctx, cs, ls)
}

func testMySQLStores() error {
	cfg := mysqlEnvConfig()
	ctx := context.Background()
	cs, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeMySQL,
		Config:  cfg,
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("configstore: %w", err)
	}
	defer cs.Close(ctx)
	ls, err := logstore.NewLogStore(ctx, &logstore.Config{
		Enabled: true,
		Type:    logstore.LogStoreTypeMySQL,
		Config:  cfg,
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("logstore: %w", err)
	}
	defer ls.Close(ctx)
	return storeCRUD(ctx, cs, ls)
}

func testSQLServerStores() error {
	cfg := mssqlEnvConfig()
	ctx := context.Background()
	cs, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypeSQLServer,
		Config:  cfg,
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("configstore: %w", err)
	}
	defer cs.Close(ctx)
	ls, err := logstore.NewLogStore(ctx, &logstore.Config{
		Enabled: true,
		Type:    logstore.LogStoreTypeSQLServer,
		Config:  cfg,
	}, smokeLogger{})
	if err != nil {
		return fmt.Errorf("logstore: %w", err)
	}
	defer ls.Close(ctx)
	return storeCRUD(ctx, cs, ls)
}

func storeCRUD(ctx context.Context, cs configstore.ConfigStore, ls logstore.LogStore) error {
	sfx := strconv.FormatInt(time.Now().UnixNano()%1_000_000, 10)
	tok := "smoke-tok-" + sfx
	if err := cs.CreateSession(ctx, &tables.SessionsTable{
		Token:     tok,
		ExpiresAt: time.Now().UTC().Add(time.Hour),
		Username:  "smoke",
		Role:      "admin",
	}); err != nil {
		return fmt.Errorf("CreateSession: %w", err)
	}
	if _, err := cs.GetSession(ctx, tok); err != nil {
		return fmt.Errorf("GetSession: %w", err)
	}
	_ = cs.DeleteSession(ctx, tok)

	pname := schemas.ModelProvider("smoke_prov_" + sfx)
	if err := cs.AddProvider(ctx, pname, configstore.ProviderConfig{}); err != nil {
		return fmt.Errorf("AddProvider: %w", err)
	}
	_ = cs.DeleteProvider(ctx, pname)

	vkID := "vk-smoke-" + sfx
	exp := time.Now().UTC().Add(24 * time.Hour)
	if err := cs.CreateVirtualKey(ctx, &tables.TableVirtualKey{
		ID:        vkID,
		Name:      "smoke-vk-" + sfx,
		Value:     schemas.SecretVar{Val: "sk-smoke-" + sfx},
		ExpiresAt: &exp,
	}); err != nil {
		return fmt.Errorf("CreateVirtualKey: %w", err)
	}
	_ = cs.DeleteVirtualKey(ctx, vkID)

	rdb, ok := ls.(*logstore.RDBLogStore)
	if !ok {
		return fmt.Errorf("logstore is not RDBLogStore (got %T)", ls)
	}
	bam := logstore.NewBrowserAIManager(rdb.ScopedDB(ctx))
	targetID := "tgt-smoke-" + sfx
	if err := bam.CreateTarget(ctx, &logstore.BrowserTargetWebsite{
		ID:        targetID,
		Domain:    "smoke-" + sfx + ".example.com",
		Monitored: true,
		Status:    "MONITORED",
	}); err != nil {
		return fmt.Errorf("CreateTarget: %w", err)
	}
	_ = bam.DeleteTarget(ctx, targetID)

	ruleID := "rule-smoke-" + sfx
	if err := bam.CreateRule(ctx, &logstore.BrowserGuardRule{
		ID:      ruleID,
		Name:    "Smoke Rule " + sfx,
		Pattern: "secret",
		Action:  "BLOCK",
		Active:  true,
	}); err != nil {
		return fmt.Errorf("CreateRule: %w", err)
	}
	_ = bam.DeleteRule(ctx, ruleID)

	logID := "log-smoke-" + sfx
	entry := &logstore.Log{
		ID:        logID,
		Timestamp: time.Now().UTC(),
		Object:    "chat.completion",
		Status:    "success",
		Model:     "smoke-model",
		Provider:  "smoke",
	}
	if err := ls.Create(ctx, entry); err != nil {
		return fmt.Errorf("Log Create: %w", err)
	}
	if _, err := ls.FindByID(ctx, logID); err != nil {
		return fmt.Errorf("Log FindByID: %w", err)
	}
	_ = ls.DeleteLog(ctx, logID)
	return nil
}

func secret(v string) *schemas.SecretVar { return &schemas.SecretVar{Val: v} }

func oracleEnvConfig() *oracleconn.Config {
	cfg := &oracleconn.Config{
		Host:     secret(firstNonEmpty(getenv("ORACLE_HOST"), getenv("DB_HOST"))),
		Port:     secret(firstNonEmpty(getenv("ORACLE_PORT"), "1521")),
		User:     secret(firstNonEmpty(getenv("ORACLE_USER"), getenv("DB_USER"))),
		Password: secret(firstNonEmpty(getenv("ORACLE_PASSWORD"), getenv("DB_PASSWORD"))),
		DBName:   secret(firstNonEmpty(getenv("DB_NAME"), "ORCL")),
		SSLMode:  secret(firstNonEmpty(getenv("DB_SSL_MODE"), "disable")),
	}
	oracleconn.ApplyServiceNameFromEnv(cfg)
	if svc := firstNonEmpty(getenv("DB_SERVICE_NAME"), getenv("ORACLE_SERVICE")); svc != "" {
		cfg.ServiceName = secret(svc)
	}
	return cfg
}

func mysqlEnvConfig() *mysqlconn.Config {
	return &mysqlconn.Config{
		Host:     secret(firstNonEmpty(getenv("MYSQL_HOST"), getenv("DB_HOST"))),
		Port:     secret(firstNonEmpty(getenv("MYSQL_PORT"), "3306")),
		User:     secret(firstNonEmpty(getenv("MYSQL_USER"), getenv("DB_USER"))),
		Password: secret(firstNonEmpty(getenv("MYSQL_PASSWORD"), getenv("DB_PASSWORD"))),
		DBName:   secret(firstNonEmpty(getenv("MYSQL_DB"), getenv("DB_NAME"))),
		SSLMode:  secret(firstNonEmpty(getenv("DB_SSL_MODE"), "disable")),
	}
}

func mssqlEnvConfig() *sqlserverconn.Config {
	return &sqlserverconn.Config{
		Host:     secret(firstNonEmpty(getenv("MSSQL_HOST"), getenv("DB_HOST"))),
		Port:     secret(firstNonEmpty(getenv("MSSQL_PORT"), "1433")),
		User:     secret(firstNonEmpty(getenv("MSSQL_USER"), getenv("DB_USER"), "sa")),
		Password: secret(firstNonEmpty(getenv("MSSQL_PASSWORD"), getenv("DB_PASSWORD"))),
		DBName:   secret(firstNonEmpty(getenv("MSSQL_DB"), getenv("DB_NAME"), "gateway")),
		SSLMode:  secret(firstNonEmpty(getenv("DB_SSL_MODE"), "disable")),
	}
}

func testPostgres() error {
	host := getenv("DB_HOST")
	port := getenv("DB_PORT")
	if port == "" {
		port = "5432"
	}
	name := getenv("DB_NAME")
	user := getenv("DB_USER")
	pass := getenv("DB_PASSWORD")
	ssl := getenv("DB_SSL_MODE")
	if ssl == "" {
		ssl = "disable"
	}
	if host == "" || name == "" || user == "" {
		return fmt.Errorf("missing DB_HOST/DB_NAME/DB_USER")
	}
	dsn := fmt.Sprintf("host=%s port=%s user=%s password=%s dbname=%s sslmode=%s connect_timeout=10",
		host, port, user, pass, name, ssl)
	db, err := gorm.Open(postgres.Open(dsn), &gorm.Config{Logger: gormlogger.Default.LogMode(gormlogger.Silent)})
	if err != nil {
		return fmt.Errorf("open: %w", err)
	}
	sqlDB, err := db.DB()
	if err != nil {
		return err
	}
	defer sqlDB.Close()
	sqlDB.SetConnMaxLifetime(30 * time.Second)
	if err := sqlDB.Ping(); err != nil {
		return fmt.Errorf("ping: %w", err)
	}
	return roundTrip(db, "gateway_multidb_smoke_pg")
}

func testOracle() error {
	cfg := oracleEnvConfig()
	if err := oracleconn.Validate(cfg); err != nil {
		return err
	}
	fmt.Printf("ORACLE: connecting %s:%s/%s as %s\n",
		cfg.Host.GetValue(), cfg.Port.GetValue(), oracleconn.ServiceName(cfg), cfg.User.GetValue())
	dsn := oracleconn.BuildDSN(cfg)
	dialector := oracle.New(oracle.Config{
		DSN:                     dsn,
		IgnoreCase:              true,
		NamingCaseSensitive:     false,
		VarcharSizeIsCharLength: true,
	})
	db, err := gorm.Open(dialector, &gorm.Config{
		Logger:                                   gormlogger.Default.LogMode(gormlogger.Silent),
		SkipDefaultTransaction:                   true,
		DisableForeignKeyConstraintWhenMigrating: true,
		PrepareStmt:                              false,
		NamingStrategy:                           schema.NamingStrategy{IdentifierMaxLength: 128},
	})
	if err != nil {
		return fmt.Errorf("open: %w", err)
	}
	sqlDB, err := db.DB()
	if err != nil {
		return err
	}
	defer sqlDB.Close()
	sqlDB.SetConnMaxLifetime(30 * time.Second)
	if err := sqlDB.Ping(); err != nil {
		return fmt.Errorf("ping: %w", err)
	}
	return roundTrip(db, "GW_MULTIDB_SMOKE_ORA")
}

func testMySQL() error {
	cfg := mysqlEnvConfig()
	if err := mysqlconn.Validate(cfg); err != nil {
		return err
	}
	dsn := mysqlconn.BuildDSN(cfg)
	db, err := gorm.Open(mysql.Open(dsn), &gorm.Config{Logger: gormlogger.Default.LogMode(gormlogger.Silent)})
	if err != nil {
		return fmt.Errorf("open: %w", err)
	}
	sqlDB, err := db.DB()
	if err != nil {
		return err
	}
	defer sqlDB.Close()
	if err := sqlDB.Ping(); err != nil {
		return fmt.Errorf("ping: %w", err)
	}
	return roundTrip(db, "gateway_multidb_smoke_my")
}

func testSQLServer() error {
	cfg := mssqlEnvConfig()
	if err := sqlserverconn.Validate(cfg); err != nil {
		return err
	}
	dsn := sqlserverconn.BuildDSN(cfg)
	db, err := gorm.Open(sqlserver.Open(dsn), &gorm.Config{
		Logger:                                   gormlogger.Default.LogMode(gormlogger.Silent),
		DisableForeignKeyConstraintWhenMigrating: true,
	})
	if err != nil {
		return fmt.Errorf("open: %w", err)
	}
	sqlDB, err := db.DB()
	if err != nil {
		return err
	}
	defer sqlDB.Close()
	if err := sqlDB.Ping(); err != nil {
		return fmt.Errorf("ping: %w", err)
	}
	return roundTrip(db, "gateway_multidb_smoke_ms")
}

func roundTrip(db *gorm.DB, table string) error {
	create := `CREATE TABLE IF NOT EXISTS ` + table + ` (
		id VARCHAR(64) PRIMARY KEY,
		payload TEXT,
		flag BOOLEAN DEFAULT FALSE,
		created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
	)`
	if err := dbdialect.SafeExec(db, create).Error; err != nil {
		return fmt.Errorf("create: %w", err)
	}
	id := "smoke-" + time.Now().UTC().Format("150405.000")
	if err := dbdialect.SafeExec(db, `INSERT INTO `+table+` (id, payload, flag) VALUES (?, ?, ?)`, id, "hello-store", true).Error; err != nil {
		return fmt.Errorf("insert: %w", err)
	}
	var got string
	if err := db.Raw(`SELECT payload FROM `+table+` WHERE id = ?`, id).Scan(&got).Error; err != nil {
		return fmt.Errorf("select: %w", err)
	}
	if got != "hello-store" {
		return fmt.Errorf("payload mismatch: %q", got)
	}
	_ = dbdialect.SafeExec(db, `DROP TABLE IF EXISTS `+table)
	return nil
}

func testDialectCorpus() error {
	samples := []string{
		"ALTER TABLE config_client ADD COLUMN allow_direct_keys BOOLEAN DEFAULT FALSE",
		"CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON logs(timestamp)",
		"CREATE SEQUENCE IF NOT EXISTS logs_inc_number_seq",
		"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx ON logs USING gin ((metadata::jsonb))",
		"PRAGMA foreign_keys = OFF",
		"DROP INDEX IF EXISTS idx_logs_status",
	}
	for _, dial := range []string{"oracle", "sqlserver", "mysql"} {
		for _, sql := range samples {
			out, skip := dbdialect.AdaptSQL(dial, sql)
			if skip {
				continue
			}
			u := strings.ToUpper(out)
			if dial == "oracle" && (strings.Contains(u, "BOOLEAN") || strings.Contains(u, "IF NOT EXISTS")) {
				return fmt.Errorf("%s unsafe rewrite for %q → %q", dial, sql, out)
			}
		}
	}
	return nil
}

func loadDotEnv() {
	candidates := []string{".env", "../.env", "../../.env"}
	for _, c := range candidates {
		f, err := os.Open(c)
		if err != nil {
			continue
		}
		defer f.Close()
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			line := strings.TrimSpace(sc.Text())
			if line == "" || strings.HasPrefix(line, "#") {
				continue
			}
			k, v, ok := strings.Cut(line, "=")
			if !ok {
				continue
			}
			k = strings.TrimSpace(k)
			v = strings.TrimSpace(v)
			if os.Getenv(k) == "" {
				_ = os.Setenv(k, v)
			}
		}
		fmt.Printf("loaded env from %s\n", filepath.Clean(c))
		return
	}
}

func getenv(k string) string { return strings.TrimSpace(os.Getenv(k)) }

func firstNonEmpty(vals ...string) string {
	for _, v := range vals {
		if strings.TrimSpace(v) != "" {
			return strings.TrimSpace(v)
		}
	}
	return ""
}
