package configstore

import "testing"

func TestWidenEncryptedColumnStmts(t *testing.T) {
	cols := []struct{ table, column string }{{"sessions", "token"}}
	pg := widenEncryptedColumnStmts("postgres", cols)
	if len(pg) != 1 || pg[0] != "ALTER TABLE sessions ALTER COLUMN token TYPE TEXT" {
		t.Fatalf("postgres: %v", pg)
	}
	ora := widenEncryptedColumnStmts("oracle", cols)
	if len(ora) != 1 || ora[0] != "ALTER TABLE sessions MODIFY token CLOB" {
		t.Fatalf("oracle: %v", ora)
	}
	my := widenEncryptedColumnStmts("mysql", cols)
	if len(my) != 1 || my[0] != "ALTER TABLE sessions MODIFY token TEXT" {
		t.Fatalf("mysql: %v", my)
	}
	ms := widenEncryptedColumnStmts("sqlserver", cols)
	if len(ms) != 1 || ms[0] != "ALTER TABLE sessions ALTER COLUMN token NVARCHAR(MAX)" {
		t.Fatalf("sqlserver: %v", ms)
	}
}
