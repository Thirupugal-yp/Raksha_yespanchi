package logstore

import (
	"path/filepath"
	"slices"
	"testing"

	"github.com/gateway/gateway/framework/dbdialect"
	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func openWidenTestDB(t *testing.T) *gorm.DB {
	t.Helper()
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "widen.db")), &gorm.Config{})
	if err != nil {
		t.Fatalf("open sqlite: %v", err)
	}
	return db
}

// The payload columns that overflow MySQL TEXT (64 KB) must be picked up for widening.
func TestMySQLTextColumnsOfLogIncludesPayloadColumns(t *testing.T) {
	db := openWidenTestDB(t)
	cols, err := dbdialect.MySQLTextColumnsOf(db, &Log{})
	if err != nil {
		t.Fatalf("MySQLTextColumnsOf(Log): %v", err)
	}
	names := make([]string, 0, len(cols))
	for _, c := range cols {
		if c.Table != "logs" {
			t.Fatalf("unexpected table %q for Log column %q", c.Table, c.Column)
		}
		names = append(names, c.Column)
	}
	for _, want := range []string{"raw_request", "raw_response", "input_history", "output_message", "params", "tool_calls"} {
		if !slices.Contains(names, want) {
			t.Errorf("expected text column %q to be widened, got %v", want, names)
		}
	}
}

func TestMySQLTextColumnsOfCoversAllTextModels(t *testing.T) {
	db := openWidenTestDB(t)
	for _, model := range []any{&Log{}, &MCPToolLog{}, &AsyncJob{}} {
		cols, err := dbdialect.MySQLTextColumnsOf(db, model)
		if err != nil {
			t.Fatalf("MySQLTextColumnsOf(%T): %v", model, err)
		}
		if len(cols) == 0 {
			t.Errorf("%T: expected at least one text column", model)
		}
	}
}

func TestMySQLWidenToLongtextSQLPreservesNullability(t *testing.T) {
	cases := []struct {
		col  dbdialect.MySQLTextColumn
		want string
	}{
		{dbdialect.MySQLTextColumn{Table: "logs", Column: "raw_request"}, "ALTER TABLE `logs` MODIFY `raw_request` LONGTEXT NULL"},
		{dbdialect.MySQLTextColumn{Table: "model_parameters", Column: "data", NotNull: true}, "ALTER TABLE `model_parameters` MODIFY `data` LONGTEXT NOT NULL"},
	}
	for _, tc := range cases {
		if got := dbdialect.MySQLWidenToLongtextSQL(tc.col); got != tc.want {
			t.Errorf("got %q, want %q", got, tc.want)
		}
	}
}

// Outside MySQL the widen must be a no-op and must not touch the database.
func TestWidenMySQLTextColumnsIsNoOpOnSQLite(t *testing.T) {
	db := openWidenTestDB(t)
	if err := dbdialect.WidenMySQLTextColumns(db, &Log{}, &MCPToolLog{}, &AsyncJob{}); err != nil {
		t.Fatalf("expected no-op on sqlite, got %v", err)
	}
	if err := dbdialect.WidenMySQLTextColumns(nil, &Log{}); err != nil {
		t.Fatalf("expected nil-db no-op, got %v", err)
	}
}
