package logstore

import (
	"strings"
	"testing"
)

func TestCacheHitTypeFilterSQLOracle(t *testing.T) {
	sql, args := cacheHitTypeFilterSQL("oracle", []string{"direct"})
	if !strings.Contains(sql, "JSON_VALUE") {
		t.Fatalf("expected JSON_VALUE in oracle filter, got %s", sql)
	}
	if strings.Contains(sql, "json_valid") || strings.Contains(sql, "json_extract") {
		t.Fatalf("oracle must not use sqlite json helpers: %s", sql)
	}
	if len(args) != 1 {
		t.Fatalf("args=%v", args)
	}
}

func TestMetadataKeyEqualsSQLOracle(t *testing.T) {
	sql, args := metadataKeyEqualsSQL("oracle", "x-request-id", "abc")
	if !strings.Contains(sql, "JSON_VALUE") {
		t.Fatalf("got %s", sql)
	}
	if strings.Contains(sql, "json_extract") {
		t.Fatal(sql)
	}
	if len(args) != 1 || args[0] != "abc" {
		t.Fatalf("args=%v", args)
	}
}

func TestMetadataObjectPredicateOracle(t *testing.T) {
	p := metadataObjectPredicate("oracle")
	if strings.Contains(p, "json_valid") {
		t.Fatal(p)
	}
	if !strings.Contains(p, "DBMS_LOB") && !strings.Contains(p, "'{'") {
		t.Fatalf("expected oracle object guard, got %s", p)
	}
}

func TestNonPostgresMultiValueOracle(t *testing.T) {
	sql, args := nonPostgresMultiValueDimensionFilterSQL("oracle", "team_id", "team_ids", []string{"t1"})
	if !strings.Contains(sql, "JSON_EXISTS") {
		t.Fatalf("expected JSON_EXISTS, got %s", sql)
	}
	if len(args) < 1 {
		t.Fatal("missing args")
	}
}
