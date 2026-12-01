package dbdialect

import "testing"

func TestWidenAllMySQLTextColumnsNoopOffMySQL(t *testing.T) {
	if err := WidenAllMySQLTextColumns(nil); err != nil {
		t.Fatalf("nil db must be a no-op: %v", err)
	}
}
