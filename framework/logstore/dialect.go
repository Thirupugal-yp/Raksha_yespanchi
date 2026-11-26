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
