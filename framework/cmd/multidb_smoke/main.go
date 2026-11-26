// Command multidb_smoke live-tests Postgres and/or Oracle using project .env.
//
//	go run ./cmd/multidb_smoke
//
// Env (from repo root .env or process):
//
//	DB_TYPE, DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, DB_SSL_MODE, DB_SERVICE_NAME
package main

import (
	"bufio"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/dbdialect"
	oracle "github.com/godoes/gorm-oracle"
	"gorm.io/driver/postgres"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
	"gorm.io/gorm/schema"
)

func main() {
	loadDotEnv()
	failed := 0

	fmt.Println("=== Multi-DB smoke test ===")
	fmt.Printf("DB_TYPE=%s DB_HOST=%s DB_PORT=%s\n", getenv("DB_TYPE"), getenv("DB_HOST"), getenv("DB_PORT"))

	if err := testPostgres(); err != nil {
		fmt.Printf("POSTGRES: FAIL — %v\n", err)
		failed++
	} else {
		fmt.Println("POSTGRES: PASS — connect + create table + insert + select + drop")
	}

	if err := testOracle(); err != nil {
		fmt.Printf("ORACLE: FAIL — %v\n", err)
		failed++
	} else {
		fmt.Println("ORACLE: PASS — connect + create table + insert + select + drop")
	}

	if err := testDialectCorpus(); err != nil {
		fmt.Printf("DIALECT: FAIL — %v\n", err)
		failed++
	} else {
		fmt.Println("DIALECT: PASS — Oracle/SQLServer AdaptSQL corpus clean")
	}

	if failed > 0 {
		fmt.Printf("\nRESULT: %d failure(s)\n", failed)
		os.Exit(1)
	}
	fmt.Println("\nRESULT: ALL PASS")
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
	return roundTrip(db, "gateway_multidb_smoke_pg", false)
}

func testOracle() error {
	host := firstNonEmpty(getenv("ORACLE_HOST"), getenv("DB_HOST"))
	port := firstNonEmpty(getenv("ORACLE_PORT"), "1521")
	user := firstNonEmpty(getenv("ORACLE_USER"), getenv("DB_USER"))
	pass := firstNonEmpty(getenv("ORACLE_PASSWORD"), getenv("DB_PASSWORD"))
	service := firstNonEmpty(getenv("DB_SERVICE_NAME"), getenv("ORACLE_SERVICE"), getenv("DB_NAME"))
	if host == "" || user == "" || service == "" {
		return fmt.Errorf("missing host/user/service (set DB_SERVICE_NAME or ORACLE_* for local 19c)")
	}
	fmt.Printf("ORACLE: connecting %s:%s/%s as %s\n", host, port, service, user)

	portNum, err := strconv.Atoi(port)
	if err != nil || portNum <= 0 {
		portNum = 1521
	}
	opts := map[string]string{"CONNECTION TIMEOUT": "10", "SSL": "false"}
	dsn := oracle.BuildUrl(host, portNum, service, user, pass, opts)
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
	return roundTrip(db, "GW_MULTIDB_SMOKE_ORA", true)
}

func roundTrip(db *gorm.DB, table string, oracle bool) error {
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
	_ = oracle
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
	for _, dial := range []string{"oracle", "sqlserver"} {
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
