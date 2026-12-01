package logstore

import (
	"strings"
	"testing"
)

// Oracle stores '' as NULL, so `COALESCE(col, '') <> ''` is never true there. The channel
// label must use a NULL/LENGTH based non-empty test on Oracle.
func TestBrowserAIChannelLabelExprOracleNonEmpty(t *testing.T) {
	oracle := browserAIChannelLabelExpr("oracle")
	if strings.Contains(oracle, "__ATTACHMENT_NON_EMPTY__") {
		t.Fatal("placeholder was not replaced")
	}
	if !strings.Contains(oracle, "LENGTH(attachment_stored_name) > 0") {
		t.Fatalf("oracle expression must use LENGTH test, got: %s", oracle)
	}
	if strings.Contains(oracle, "COALESCE(attachment_stored_name, '')") {
		t.Fatal("oracle expression must not compare COALESCE(col,'') to ''")
	}
	pg := browserAIChannelLabelExpr("postgres")
	if !strings.Contains(pg, "attachment_stored_name != ''") {
		t.Fatalf("postgres expression should use != '': %s", pg)
	}
}
