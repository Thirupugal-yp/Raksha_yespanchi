package connectors

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"google.golang.org/api/bigquery/v2"
	"google.golang.org/api/option"
)

func TestBigqueryRowSanitizesColumnsAndNestedValues(t *testing.T) {
	row, err := bigqueryRow(map[string]any{
		"gen_ai.provider.name": "openai",
		"http.status_code":     200,
		"1st":                  true,
		"dimensions":           map[string]string{"team": "a"},
	})
	if err != nil {
		t.Fatalf("bigqueryRow: %v", err)
	}
	if row["gen_ai_provider_name"] != "openai" || row["http_status_code"] != 200 || row["_1st"] != true {
		t.Fatalf("columns not sanitized: %#v", row)
	}
	if row["dimensions"] != `{"team":"a"}` {
		t.Fatalf("nested value must be a JSON string, got %#v", row["dimensions"])
	}
}

func TestInsertBigQueryRowUsesUniqueInsertIDs(t *testing.T) {
	var insertIDs []string
	client := &http.Client{
		Transport: connectorTestTransport(func(req *http.Request) (*http.Response, error) {
			var payload map[string]any
			if err := json.NewDecoder(req.Body).Decode(&payload); err != nil {
				return nil, err
			}
			rows, _ := payload["rows"].([]any)
			if len(rows) > 0 {
				row, _ := rows[0].(map[string]any)
				if id, ok := row["insertId"].(string); ok {
					insertIDs = append(insertIDs, id)
				}
			}
			return &http.Response{
				StatusCode: http.StatusOK,
				Body:       io.NopCloser(strings.NewReader(`{}`)),
				Header:     make(http.Header),
			}, nil
		}),
	}
	svc, err := bigquery.NewService(context.Background(), option.WithHTTPClient(client))
	if err != nil {
		t.Fatal(err)
	}

	now := time.Now().UTC()
	// Two requests sharing a TraceID must get distinct InsertIDs from RequestID
	if err := insertBigQueryRow(context.Background(), svc, "p", "d", "t", &schemas.Trace{
		TraceID: "shared-trace", RequestID: "req-1", StartTime: now, EndTime: now,
	}); err != nil {
		t.Fatal(err)
	}
	if err := insertBigQueryRow(context.Background(), svc, "p", "d", "t", &schemas.Trace{
		TraceID: "shared-trace", RequestID: "req-2", StartTime: now, EndTime: now,
	}); err != nil {
		t.Fatal(err)
	}
	// Two synthetic test probes must get distinct generated InsertIDs
	for range 2 {
		if err := insertBigQueryRow(context.Background(), svc, "p", "d", "t", &schemas.Trace{
			TraceID: "gateway-connector-test", RequestID: "gateway-connector-test", StartTime: now, EndTime: now,
		}); err != nil {
			t.Fatal(err)
		}
	}

	if len(insertIDs) != 4 {
		t.Fatalf("expected 4 inserts, got %d", len(insertIDs))
	}
	if insertIDs[0] != "req-1" || insertIDs[1] != "req-2" {
		t.Fatalf("expected request IDs as insertIds, got %v", insertIDs[:2])
	}
	if insertIDs[2] == "gateway-connector-test" || insertIDs[2] == insertIDs[3] {
		t.Fatalf("expected distinct generated insertIds for test probes, got %v", insertIDs[2:])
	}
}
