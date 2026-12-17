package logstore

import "testing"

func TestMetadataKeyEqualsSQLNormalizedAliases(t *testing.T) {
	sql, _ := metadataKeyEqualsSQL("postgresql", "env", "prod")
	if sql != `metadata::jsonb @> ?::jsonb` {
		t.Fatalf("postgresql alias should use postgres jsonb path, got %q", sql)
	}
	sql, _ = metadataKeyEqualsSQL("mariadb", "env", "prod")
	if sql == `metadata::jsonb @> ?::jsonb` {
		t.Fatalf("mariadb must not use postgres jsonb SQL: %q", sql)
	}
}

func TestHistogramBucketExprMySQLAlias(t *testing.T) {
	expr := histogramBucketTimestampExpr("mariadb", 3600)
	if expr == "" || expr == histogramBucketTimestampExpr("postgres", 3600) {
		t.Fatalf("mariadb bucket expr should differ from postgres: %q", expr)
	}
}
