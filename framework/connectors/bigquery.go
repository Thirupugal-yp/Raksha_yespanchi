package connectors

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/google/uuid"
	"golang.org/x/oauth2/google"
	"google.golang.org/api/bigquery/v2"
	"google.golang.org/api/option"
)

func bigqueryService(ctx context.Context, cfg Settings) (*bigquery.Service, string, string, string, error) {
	projectID, err := configValueChecked(cfg.Config, "project_id")
	if err != nil {
		return nil, "", "", "", err
	}
	dataset, err := configValueChecked(cfg.Config, "dataset")
	if err != nil {
		return nil, "", "", "", err
	}
	table, err := configValueChecked(cfg.Config, "table")
	if err != nil {
		return nil, "", "", "", err
	}
	if projectID == "" {
		return nil, "", "", "", fmt.Errorf("project_id is required")
	}
	if dataset == "" {
		return nil, "", "", "", fmt.Errorf("dataset is required")
	}
	if table == "" {
		table = "llm_logs"
	}
	credsJSON, err := configValueChecked(cfg.Config, "credentials_json")
	if err != nil {
		return nil, "", "", "", err
	}
	if credsJSON == "" {
		return nil, "", "", "", fmt.Errorf("credentials_json is required")
	}
	creds, err := google.CredentialsFromJSON(ctx, []byte(credsJSON), bigquery.BigqueryScope)
	if err != nil {
		return nil, "", "", "", fmt.Errorf("invalid service account json: %w", err)
	}
	svc, err := bigquery.NewService(ctx, option.WithCredentials(creds))
	if err != nil {
		return nil, "", "", "", err
	}
	return svc, projectID, dataset, table, nil
}

func exportBigQueryWithRuntime(ctx context.Context, rt *Runtime, cfg Settings, trace *schemas.Trace) error {
	if rt == nil {
		return exportBigQuery(ctx, cfg, trace)
	}
	client, err := rt.getBigQueryClient(ctx, cfg)
	if err != nil {
		return err
	}
	return insertBigQueryRow(ctx, client.svc, client.projectID, client.dataset, client.table, trace)
}

func exportBigQuery(ctx context.Context, cfg Settings, trace *schemas.Trace) error {
	svc, projectID, dataset, table, err := bigqueryService(ctx, cfg)
	if err != nil {
		return err
	}
	return insertBigQueryRow(ctx, svc, projectID, dataset, table, trace)
}

func insertBigQueryRow(ctx context.Context, svc *bigquery.Service, projectID, dataset, table string, trace *schemas.Trace) error {
	row, err := bigqueryRow(traceEvent(trace))
	if err != nil {
		return err
	}
	insertID := trace.RequestID
	if insertID == "" {
		insertID = trace.TraceID
	}
	if insertID == "" || insertID == "gateway-connector-test" {
		insertID = uuid.NewString()
	}
	req := &bigquery.TableDataInsertAllRequest{
		// Reject rows with missing columns so an incomplete table schema cannot
		// silently discard trace fields.
		IgnoreUnknownValues: false,
		Rows: []*bigquery.TableDataInsertAllRequestRows{
			{
				InsertId: insertID,
				Json:     row,
			},
		},
	}
	resp, err := svc.Tabledata.InsertAll(projectID, dataset, table, req).Context(ctx).Do()
	if err != nil {
		return err
	}
	if resp != nil && len(resp.InsertErrors) > 0 {
		for _, ie := range resp.InsertErrors {
			for _, e := range ie.Errors {
				if e != nil {
					return fmt.Errorf("bigquery rejected row: %s (%s)", e.Message, e.Location)
				}
			}
		}
		return fmt.Errorf("bigquery rejected row")
	}
	return nil
}

// bigqueryRow maps a trace event to BigQuery column names: letters, digits, and
// underscores only ("gen_ai.provider.name" → "gen_ai_provider_name"). Nested values
// (dimensions, attributes) are stored as JSON strings so a STRING column accepts them.
func bigqueryRow(event map[string]any) (map[string]bigquery.JsonValue, error) {
	row := make(map[string]bigquery.JsonValue, len(event))
	for k, v := range event {
		col := bigqueryColumnName(k)
		if col == "" {
			continue
		}
		switch v.(type) {
		case nil, string, bool, int, int32, int64, float32, float64:
			row[col] = v
		default:
			b, err := json.Marshal(v)
			if err != nil {
				return nil, err
			}
			row[col] = string(b)
		}
	}
	return row, nil
}

func bigqueryColumnName(key string) string {
	var b strings.Builder
	for _, r := range key {
		switch {
		case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9', r == '_':
			b.WriteRune(r)
		default:
			b.WriteByte('_')
		}
	}
	col := b.String()
	if col != "" && col[0] >= '0' && col[0] <= '9' {
		col = "_" + col
	}
	return col
}

func testBigQuery(ctx context.Context, cfg Settings) error {
	svc, projectID, dataset, table, err := bigqueryService(ctx, cfg)
	if err != nil {
		return err
	}
	testCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	_, err = svc.Tables.Get(projectID, dataset, table).Context(testCtx).Do()
	if err != nil {
		return fmt.Errorf("bigquery table %s.%s.%s not reachable: %w", projectID, dataset, table, err)
	}
	now := time.Now().UTC()
	if err := insertBigQueryRow(testCtx, svc, projectID, dataset, table, &schemas.Trace{
		TraceID: "gateway-connector-test", RequestID: "gateway-connector-test",
		StartTime: now, EndTime: now,
	}); err != nil {
		return fmt.Errorf("bigquery test row could not be inserted: %w", err)
	}
	return nil
}
