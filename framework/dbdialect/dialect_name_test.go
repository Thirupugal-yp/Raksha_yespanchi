package dbdialect

import "testing"

func TestNormalizeDialect(t *testing.T) {
	cases := map[string]string{
		"PostgreSQL": "postgres",
		"pgx":        "postgres",
		"mariadb":    "mysql",
		"sqlite3":    "sqlite",
		"MSSQL":      "sqlserver",
		"godror":     "oracle",
		"":           "",
	}
	for in, want := range cases {
		if got := NormalizeDialect(in); got != want {
			t.Fatalf("NormalizeDialect(%q)=%q want %q", in, got, want)
		}
	}
}
