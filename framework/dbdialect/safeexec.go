// Package dbdialect adapts DDL/DML for Oracle 19c / SQL Server so the shared
// GORM migrators can run from env DB_TYPE without Postgres-only SQL failing.
package dbdialect

import (
	"regexp"
	"strings"

	"gorm.io/gorm"
)

var (
	reIFNotExists       = regexp.MustCompile(`(?i)\s+IF\s+NOT\s+EXISTS`)
	reIFExists          = regexp.MustCompile(`(?i)\s+IF\s+EXISTS`)
	reBooleanType       = regexp.MustCompile(`(?i)\bBOOLEAN\b`)
	reDefaultFalse      = regexp.MustCompile(`(?i)\bDEFAULT\s+FALSE\b`)
	reDefaultTrue       = regexp.MustCompile(`(?i)\bDEFAULT\s+TRUE\b`)
	reEqFalse           = regexp.MustCompile(`(?i)=\s*FALSE\b`)
	reEqTrue            = regexp.MustCompile(`(?i)=\s*TRUE\b`)
	reIsFalse           = regexp.MustCompile(`(?i)\bIS\s+FALSE\b`)
	reIsTrue            = regexp.MustCompile(`(?i)\bIS\s+TRUE\b`)
	reBareFalse         = regexp.MustCompile(`(?i)\bFALSE\b`)
	reBareTrue          = regexp.MustCompile(`(?i)\bTRUE\b`)
	reConcurrently      = regexp.MustCompile(`(?i)\s+CONCURRENTLY\b`)
	reAlterSetNotNull   = regexp.MustCompile(`(?i)ALTER\s+TABLE\s+(\S+)\s+ALTER\s+COLUMN\s+(\S+)\s+SET\s+NOT\s+NULL`)
	reAlterDropNotNull  = regexp.MustCompile(`(?i)ALTER\s+TABLE\s+(\S+)\s+ALTER\s+COLUMN\s+(\S+)\s+DROP\s+NOT\s+NULL`)
	reAlterSetDefault   = regexp.MustCompile(`(?i)ALTER\s+TABLE\s+(\S+)\s+ALTER\s+COLUMN\s+(\S+)\s+SET\s+DEFAULT\s+(.+)$`)
	reAlterType         = regexp.MustCompile(`(?i)ALTER\s+TABLE\s+(\S+)\s+ALTER\s+COLUMN\s+(\S+)\s+TYPE\s+(\w+)`)
	reDropIndexIFExists = regexp.MustCompile(`(?i)^DROP\s+INDEX\s+IF\s+EXISTS\s+`)
	reCurrentTS         = regexp.MustCompile(`(?i)DEFAULT\s+CURRENT_TIMESTAMP`)
)

// SafeExec runs SQL with dialect rewrites for Oracle/SQL Server.
// Postgres-only features (GIN, jsonb casts, matviews, custom functions) are
// skipped. "Already exists" / "does not exist" DDL races are treated as success.
func SafeExec(db *gorm.DB, sql string, values ...interface{}) *gorm.DB {
	if db == nil {
		return db
	}
	dial := ""
	if db.Dialector != nil {
		dial = db.Dialector.Name()
	}
	switch dial {
	case "oracle", "sqlserver":
		adapted, skip := AdaptSQL(dial, sql)
		if skip {
			return clearError(db)
		}
		sql = adapted
	}
	result := db.Exec(sql, values...)
	if result.Error != nil && IsIgnorableDDLError(dial, result.Error) {
		result.Error = nil
		result.RowsAffected = 0
	}
	return result
}

func clearError(db *gorm.DB) *gorm.DB {
	// Return a session that reports success without executing Postgres-only DDL.
	out := db.Session(&gorm.Session{NewDB: true, Initialized: true})
	out.Error = nil
	out.RowsAffected = 0
	return out
}

// AdaptSQL rewrites Postgres-flavored SQL for oracle/sqlserver.
// skip=true means the statement is Postgres-only and should be ignored.
func AdaptSQL(dialect, sql string) (string, bool) {
	trimmed := strings.TrimSpace(sql)
	upper := strings.ToUpper(trimmed)

	// Postgres/SQLite-only features — safe to skip; core tables come from GORM CreateTable.
	if strings.Contains(upper, " USING GIN") ||
		strings.Contains(upper, " USING gin") ||
		strings.Contains(upper, "::JSONB") ||
		strings.Contains(upper, "::JSON") ||
		strings.Contains(upper, "JSON PATH") ||
		strings.Contains(upper, "TO_TSVECTOR") ||
		strings.Contains(upper, "MATERIALIZED VIEW") ||
		strings.Contains(upper, "CREATE FUNCTION") ||
		strings.Contains(upper, "CREATE OR REPLACE FUNCTION") ||
		strings.Contains(upper, "DROP FUNCTION") ||
		strings.Contains(upper, "CREATE SEQUENCE") ||
		strings.Contains(upper, "ALTER SEQUENCE") ||
		strings.Contains(upper, "DROP SEQUENCE") ||
		strings.Contains(upper, "NEXTVAL(") ||
		strings.Contains(upper, "OWNED BY") ||
		strings.Contains(upper, "JSONB_") ||
		strings.Contains(upper, "PG_TRY_ADVISORY") ||
		strings.HasPrefix(upper, "PRAGMA ") ||
		(strings.Contains(upper, "CASCADE") && strings.Contains(upper, "DROP MATERIALIZED")) {
		return "", true
	}

	out := trimmed

	// Strip CONCURRENTLY (Postgres-only); keep the underlying CREATE INDEX.
	out = reConcurrently.ReplaceAllString(out, "")

	// Postgres-style ALTER COLUMN … SET NOT NULL / TYPE without full type info
	// is unsafe on SQL Server — skip (GORM AutoMigrate covers schema drift).
	if dialect == "sqlserver" && (reAlterSetNotNull.MatchString(out) || reAlterDropNotNull.MatchString(out) || reAlterType.MatchString(out) || reAlterSetDefault.MatchString(out)) {
		return "", true
	}

	// Oracle 19c has no partial indexes (CREATE INDEX … WHERE …).
	if dialect == "oracle" && strings.Contains(upper, "INDEX") && strings.Contains(upper, " WHERE ") &&
		(strings.Contains(upper, "CREATE INDEX") || strings.Contains(upper, "CREATE UNIQUE INDEX")) {
		return "", true
	}

	// SQL Server: Postgres-style DROP INDEX name (no ON <table>) cannot run.
	if dialect == "sqlserver" {
		u2 := strings.ToUpper(strings.TrimSpace(out))
		if strings.HasPrefix(u2, "DROP INDEX") && !strings.Contains(u2, " ON ") {
			return "", true
		}
	}

	switch dialect {
	case "oracle":
		out = adaptOracle(out)
	case "sqlserver":
		out = adaptSQLServer(out)
	}
	return out, false
}

func adaptOracle(sql string) string {
	out := sql
	upper := strings.ToUpper(strings.TrimSpace(out))

	// DROP INDEX IF EXISTS name → DROP INDEX name
	if reDropIndexIFExists.MatchString(out) {
		out = reDropIndexIFExists.ReplaceAllString(out, "DROP INDEX ")
	}

	// ALTER COLUMN … SET/DROP NOT NULL / SET DEFAULT / TYPE → Oracle MODIFY
	if m := reAlterSetNotNull.FindStringSubmatch(out); len(m) == 3 {
		return "ALTER TABLE " + m[1] + " MODIFY " + m[2] + " NOT NULL"
	}
	if m := reAlterDropNotNull.FindStringSubmatch(out); len(m) == 3 {
		return "ALTER TABLE " + m[1] + " MODIFY " + m[2] + " NULL"
	}
	if m := reAlterSetDefault.FindStringSubmatch(out); len(m) == 4 {
		def := rewriteBoolLiterals(strings.TrimSpace(m[3]))
		return "ALTER TABLE " + m[1] + " MODIFY " + m[2] + " DEFAULT " + def
	}
	if m := reAlterType.FindStringSubmatch(out); len(m) == 4 {
		typ := strings.ToUpper(m[3])
		if typ == "TEXT" {
			typ = "CLOB"
		}
		return "ALTER TABLE " + m[1] + " MODIFY " + m[2] + " " + typ
	}

	// IF NOT EXISTS / IF EXISTS — strip; ignorable errors cover races.
	out = reIFNotExists.ReplaceAllString(out, "")
	out = reIFExists.ReplaceAllString(out, "")

	// BOOLEAN → NUMBER(1); unbounded TEXT → CLOB
	out = reBooleanType.ReplaceAllString(out, "NUMBER(1)")
	out = regexp.MustCompile(`(?i)\bTEXT\b`).ReplaceAllString(out, "CLOB")
	out = rewriteBoolLiterals(out)

	// CURRENT_TIMESTAMP is fine; keep it.
	_ = upper
	_ = reCurrentTS
	return out
}

func adaptSQLServer(sql string) string {
	out := sql
	upper := strings.ToUpper(strings.TrimSpace(out))

	// Postgres-style "DROP INDEX IF EXISTS name" (no ON table) is invalid on SQL Server.
	// Call sites already guard creates with HasIndex; treat bare drops as no-ops via skip
	// by returning empty CREATE-equivalent — handled below as empty → skip in caller? 
	// Instead rewrite is not possible without table name; mark via a sentinel skip in AdaptSQL.
	_ = upper

	if reDropIndexIFExists.MatchString(out) && !strings.Contains(upper, " ON ") {
		// Leave as-is; IsIgnorableDDLError will clear the failure. Prefer stripping IF EXISTS.
		out = reDropIndexIFExists.ReplaceAllString(out, "DROP INDEX ")
	}
	out = reIFNotExists.ReplaceAllString(out, "")
	out = reIFExists.ReplaceAllString(out, "")
	out = reBooleanType.ReplaceAllString(out, "BIT")
	out = rewriteBoolLiterals(out)
	return out
}

func rewriteBoolLiterals(sql string) string {
	out := sql
	out = reDefaultFalse.ReplaceAllString(out, "DEFAULT 0")
	out = reDefaultTrue.ReplaceAllString(out, "DEFAULT 1")
	out = reEqFalse.ReplaceAllString(out, "= 0")
	out = reEqTrue.ReplaceAllString(out, "= 1")
	out = reIsFalse.ReplaceAllString(out, "= 0")
	out = reIsTrue.ReplaceAllString(out, "= 1")
	// Remaining bare TRUE/FALSE in expressions (COALESCE(..., FALSE), etc.)
	out = reBareFalse.ReplaceAllString(out, "0")
	out = reBareTrue.ReplaceAllString(out, "1")
	return out
}

// IsIgnorableDDLError reports whether err is a benign DDL race / missing-object
// error for the given dialect (object already exists or does not exist).
func IsIgnorableDDLError(dialect string, err error) bool {
	if err == nil {
		return false
	}
	msg := strings.ToUpper(err.Error())
	switch dialect {
	case "oracle":
		// ORA-00955 name already used; ORA-01430 column being added already exists;
		// ORA-01442 column already NOT NULL; ORA-01451 column already NULL-able;
		// ORA-00942 table or view does not exist; ORA-01418 specified index does not exist;
		// ORA-02443 cannot drop constraint - nonexistent; ORA-00904 invalid identifier (drop col);
		// ORA-01408 such column list already indexed; ORA-02261 unique/primary key exists
		codes := []string{
			"ORA-00955", "ORA-01430", "ORA-01442", "ORA-01451",
			"ORA-00942", "ORA-01418", "ORA-02443", "ORA-01408",
			"ORA-02261", "ORA-02275", "ORA-00904", "ORA-02429",
			"ORA-1442", // sometimes truncated
		}
		for _, c := range codes {
			if strings.Contains(msg, c) {
				return true
			}
		}
	case "sqlserver":
		if strings.Contains(msg, "ALREADY AN OBJECT NAMED") ||
			strings.Contains(msg, "ALREADY EXISTS") ||
			strings.Contains(msg, "CANNOT DROP") ||
			strings.Contains(msg, "DOES NOT EXIST") ||
			strings.Contains(msg, "INVALID OBJECT NAME") ||
			strings.Contains(msg, "COLUMN NAMES IN EACH TABLE MUST BE UNIQUE") ||
			strings.Contains(msg, "DUPLICATE KEY") {
			return true
		}
	case "mysql":
		if strings.Contains(msg, "ERROR 1050") || // table exists
			strings.Contains(msg, "ERROR 1060") || // duplicate column
			strings.Contains(msg, "ERROR 1061") || // duplicate key name
			strings.Contains(msg, "ERROR 1091") { // can't drop; check that exists
			return true
		}
	}
	return false
}
