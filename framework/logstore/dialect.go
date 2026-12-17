package logstore

import (
	"fmt"
	"strings"

	"github.com/gateway/gateway/framework/dbdialect"
)

// histogramBucketTimestampExpr returns a dialect-correct expression that yields
// a unix-second bucket start for the logs.timestamp column.
func histogramBucketTimestampExpr(dialect string, bucketSizeSeconds int64) string {
	switch dbdialect.NormalizeDialect(dialect) {
	case "sqlite":
		return fmt.Sprintf("(CAST(strftime('%%s', timestamp) AS INTEGER) / %d) * %d", bucketSizeSeconds, bucketSizeSeconds)
	case "mysql":
		return fmt.Sprintf("(FLOOR(UNIX_TIMESTAMP(timestamp) / %d) * %d)", bucketSizeSeconds, bucketSizeSeconds)
	case "oracle":
		// Oracle DATE includes time-of-day; difference * 86400 → seconds since epoch.
		return fmt.Sprintf("(FLOOR(((CAST(timestamp AS DATE) - DATE '1970-01-01') * 86400) / %d) * %d)", bucketSizeSeconds, bucketSizeSeconds)
	case "sqlserver":
		return fmt.Sprintf("(DATEDIFF_BIG(SECOND, '19700101', timestamp) / %d) * %d", bucketSizeSeconds, bucketSizeSeconds)
	default:
		// PostgreSQL
		return fmt.Sprintf("CAST(FLOOR(EXTRACT(EPOCH FROM timestamp) / %d) * %d AS BIGINT)", bucketSizeSeconds, bucketSizeSeconds)
	}
}

func contentSummarySelect(dialect string, maxBytes int) string {
	switch dbdialect.NormalizeDialect(dialect) {
	case "sqlserver":
		return fmt.Sprintf("SUBSTRING(content_summary, 1, %d) AS content_summary", maxBytes)
	default:
		return fmt.Sprintf("substr(content_summary, 1, %d) AS content_summary", maxBytes)
	}
}

func cacheHitStatsQueryParts(dialect string) (whereClause, selectClause string) {
	switch dbdialect.NormalizeDialect(dialect) {
	case "postgres":
		return "cache_debug IS NOT NULL AND cache_debug <> '' AND cache_debug ~ '^\\s*\\{.*\\}\\s*$'",
			`SUM(CASE WHEN substring(cache_debug from '"hit_type"[[:space:]]*:[[:space:]]*"([^"]+)"') = 'direct'   THEN 1 ELSE 0 END) AS direct_hits, ` +
				`SUM(CASE WHEN substring(cache_debug from '"hit_type"[[:space:]]*:[[:space:]]*"([^"]+)"') = 'semantic' THEN 1 ELSE 0 END) AS semantic_hits`
	case "oracle":
		return "cache_debug IS NOT NULL AND LENGTH(cache_debug) > 0 AND cache_debug IS JSON",
			`SUM(CASE WHEN JSON_VALUE(cache_debug, '$.hit_type') = 'direct'   THEN 1 ELSE 0 END) AS direct_hits, ` +
				`SUM(CASE WHEN JSON_VALUE(cache_debug, '$.hit_type') = 'semantic' THEN 1 ELSE 0 END) AS semantic_hits`
	case "sqlserver":
		return "cache_debug IS NOT NULL AND ISJSON(cache_debug) = 1",
			`SUM(CASE WHEN JSON_VALUE(cache_debug, '$.hit_type') = 'direct'   THEN 1 ELSE 0 END) AS direct_hits, ` +
				`SUM(CASE WHEN JSON_VALUE(cache_debug, '$.hit_type') = 'semantic' THEN 1 ELSE 0 END) AS semantic_hits`
	case "mysql":
		return "cache_debug IS NOT NULL AND cache_debug != '' AND JSON_VALID(cache_debug)",
			`SUM(CASE WHEN JSON_UNQUOTE(JSON_EXTRACT(cache_debug, '$.hit_type')) = 'direct'   THEN 1 ELSE 0 END) AS direct_hits, ` +
				`SUM(CASE WHEN JSON_UNQUOTE(JSON_EXTRACT(cache_debug, '$.hit_type')) = 'semantic' THEN 1 ELSE 0 END) AS semantic_hits`
	default:
		// sqlite
		return "cache_debug IS NOT NULL AND cache_debug != '' AND json_valid(cache_debug)",
			`SUM(CASE WHEN json_extract(cache_debug, '$.hit_type') = 'direct'   THEN 1 ELSE 0 END) AS direct_hits, ` +
				`SUM(CASE WHEN json_extract(cache_debug, '$.hit_type') = 'semantic' THEN 1 ELSE 0 END) AS semantic_hits`
	}
}

func metadataObjectGuard(dialect string) string {
	return metadataObjectPredicate(dialect) + " AND timestamp >= ?"
}

// metadataObjectPredicate is a dialect-safe "metadata is a non-empty JSON object"
// check used by log search filters (no timestamp bind).
func metadataObjectPredicate(dialect string) string {
	switch dbdialect.NormalizeDialect(dialect) {
	case "postgres":
		return "metadata IS NOT NULL AND metadata IS JSON OBJECT AND metadata != '{}'"
	case "oracle":
		return "metadata IS NOT NULL AND LENGTH(metadata) > 0 AND DBMS_LOB.COMPARE(metadata, TO_CLOB('{}')) != 0 AND DBMS_LOB.SUBSTR(metadata, 1, 1) = '{'"
	case "sqlserver":
		return "metadata IS NOT NULL AND ISJSON(metadata) = 1 AND metadata != '{}'"
	case "mysql":
		return "metadata IS NOT NULL AND JSON_VALID(metadata) AND JSON_TYPE(CAST(metadata AS JSON)) = 'OBJECT' AND metadata != '{}'"
	default:
		return "metadata IS NOT NULL AND json_valid(metadata) AND json_type(metadata) = 'object' AND metadata != '{}'"
	}
}

// cacheHitTypeFilterSQL returns WHERE SQL + args for cache_debug hit_type IN (...).
func cacheHitTypeFilterSQL(dialect string, valid []string) (string, []interface{}) {
	if len(valid) == 0 {
		return "", nil
	}
	switch dbdialect.NormalizeDialect(dialect) {
	case "postgres":
		return "cache_debug IS NOT NULL AND cache_debug <> '' AND cache_debug ~ '^\\s*\\{.*\\}\\s*$' AND substring(cache_debug from '\"hit_type\"[[:space:]]*:[[:space:]]*\"([^\"]+)\"') IN ?",
			[]interface{}{valid}
	case "oracle":
		return "cache_debug IS NOT NULL AND " + dbdialect.NonEmptyColumn("oracle", "cache_debug") + " AND cache_debug IS JSON AND JSON_VALUE(cache_debug, '$.hit_type') IN ?",
			[]interface{}{valid}
	case "sqlserver":
		return "cache_debug IS NOT NULL AND ISJSON(cache_debug) = 1 AND JSON_VALUE(cache_debug, '$.hit_type') IN ?",
			[]interface{}{valid}
	case "mysql":
		return "cache_debug IS NOT NULL AND cache_debug != '' AND JSON_VALID(cache_debug) AND JSON_UNQUOTE(JSON_EXTRACT(cache_debug, '$.hit_type')) IN ?",
			[]interface{}{valid}
	default:
		return "cache_debug IS NOT NULL AND cache_debug != '' AND json_valid(cache_debug) AND json_extract(cache_debug, '$.hit_type') IN ?",
			[]interface{}{valid}
	}
}

// metadataKeyEqualsSQL returns a dialect-safe predicate matching metadata[key] == value.
// key must already be validated (no quotes / path injection).
func metadataKeyEqualsSQL(dialect, key, value string) (string, []interface{}) {
	key = strings.TrimSpace(key)
	switch dbdialect.NormalizeDialect(dialect) {
	case "postgres":
		jsonFragment := fmt.Sprintf(`{%q: %q}`, key, value)
		return "metadata::jsonb @> ?::jsonb", []interface{}{jsonFragment}
	case "oracle", "sqlserver":
		// Quote the member so keys with hyphens/dots stay a single path step.
		path := `$."` + strings.ReplaceAll(key, `"`, ``) + `"`
		return "JSON_VALUE(metadata, '" + path + "') = ?", []interface{}{value}
	case "mysql":
		path := `$."` + strings.ReplaceAll(key, `"`, ``) + `"`
		return "JSON_UNQUOTE(JSON_EXTRACT(metadata, ?)) = ?", []interface{}{path, value}
	default:
		path := `$."` + key + `"`
		if value == "true" {
			return "json_type(metadata, ?) = 'true'", []interface{}{path}
		}
		if value == "false" {
			return "json_type(metadata, ?) = 'false'", []interface{}{path}
		}
		return "json_extract(metadata, ?) = ? OR CAST(json_extract(metadata, ?) AS TEXT) = ?",
			[]interface{}{path, value, path, value}
	}
}
