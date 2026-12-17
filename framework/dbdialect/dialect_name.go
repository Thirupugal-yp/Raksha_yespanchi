package dbdialect

import "strings"

// NormalizeDialect maps driver/dialector aliases to the canonical names used
// throughout configstore/logstore dialect switches.
func NormalizeDialect(name string) string {
	switch strings.ToLower(strings.TrimSpace(name)) {
	case "postgres", "postgresql", "pgx":
		return "postgres"
	case "mysql", "mariadb":
		return "mysql"
	case "sqlite", "sqlite3":
		return "sqlite"
	case "oracle", "oracledb", "ora", "godror":
		return "oracle"
	case "sqlserver", "mssql":
		return "sqlserver"
	default:
		return strings.ToLower(strings.TrimSpace(name))
	}
}
