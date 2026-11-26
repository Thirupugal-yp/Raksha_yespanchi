package logstore

import "fmt"

// histogramBucketTimestampExpr returns a dialect-correct expression that yields
// a unix-second bucket start for the logs.timestamp column.
func histogramBucketTimestampExpr(dialect string, bucketSizeSeconds int64) string {
	switch dialect {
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
	switch dialect {
	case "sqlserver":
		return fmt.Sprintf("SUBSTRING(content_summary, 1, %d) AS content_summary", maxBytes)
	default:
		return fmt.Sprintf("substr(content_summary, 1, %d) AS content_summary", maxBytes)
	}
}

func cacheHitStatsQueryParts(dialect string) (whereClause, selectClause string) {
	switch dialect {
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
	switch dialect {
	case "postgres":
		return "metadata IS NOT NULL AND metadata IS JSON OBJECT AND metadata != '{}' AND timestamp >= ?"
	case "oracle":
		return "metadata IS NOT NULL AND LENGTH(metadata) > 0 AND DBMS_LOB.COMPARE(metadata, TO_CLOB('{}')) != 0 AND DBMS_LOB.SUBSTR(metadata, 1, 1) = '{' AND timestamp >= ?"
	case "sqlserver":
		return "metadata IS NOT NULL AND ISJSON(metadata) = 1 AND metadata != '{}' AND timestamp >= ?"
	case "mysql":
		return "metadata IS NOT NULL AND JSON_VALID(metadata) AND JSON_TYPE(CAST(metadata AS JSON)) = 'OBJECT' AND metadata != '{}' AND timestamp >= ?"
	default:
		// sqlite
		return "metadata IS NOT NULL AND json_valid(metadata) AND json_type(metadata) = 'object' AND metadata != '{}' AND timestamp >= ?"
	}
}
