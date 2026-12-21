package connectors

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gateway/gateway/core/schemas"
	"google.golang.org/api/bigquery/v2"
	"google.golang.org/api/option"
	pubsubapi "google.golang.org/api/pubsub/v1"
)

func TestHTTPConnectorsExportTrace(t *testing.T) {
	previous := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = previous })

		hosts := make(chan string, 2)
	http.DefaultTransport = connectorTestTransport(func(req *http.Request) (*http.Response, error) {
		body, err := io.ReadAll(req.Body)
		if err != nil {
			return nil, err
		}
		if !strings.Contains(string(body), "audit-trace") {
			t.Errorf("%s: trace missing from payload", req.URL.Host)
		}
		hosts <- req.URL.Host
		return &http.Response{StatusCode: http.StatusAccepted, Body: io.NopCloser(strings.NewReader("")), Header: make(http.Header)}, nil
	})
	r := &Runtime{byName: make(map[string]Settings), enabled: make(map[string]bool)}
	for _, name := range []string{"datadog", "newrelic"} {
		r.ApplySettings(Settings{Name: name, Enabled: true, Config: map[string]string{"api_key": "test-key", "account_id": "123"}})
	}
	if err := r.ExportTrace(context.Background(), &schemas.Trace{TraceID: "audit-trace"}); err != nil {
		t.Fatal(err)
	}
	if len(hosts) != 2 {
		t.Fatalf("expected two exports, got %d", len(hosts))
	}
}

func TestGoogleExportsToLocalEndpoints(t *testing.T) {
	ctx := context.Background()
	trace := &schemas.Trace{TraceID: "audit-trace", RequestID: "audit-request"}
	received := make(chan string, 2)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var payload map[string]any
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		if strings.Contains(r.URL.Path, "insertAll") {
			if payload["ignoreUnknownValues"] == true {
				t.Error("BigQuery must reject unknown fields")
			}
			rows, _ := payload["rows"].([]any)
			if len(rows) > 0 {
				row, _ := rows[0].(map[string]any)
				data, _ := row["json"].(map[string]any)
				if data["trace_id"] == trace.TraceID {
					received <- "bigquery"
				}
			}
			_, _ = w.Write([]byte(`{}`))
			return
		}
		messages, _ := payload["messages"].([]any)
		if len(messages) > 0 {
			message, _ := messages[0].(map[string]any)
			encoded, _ := message["data"].(string)
			body, _ := base64.StdEncoding.DecodeString(encoded)
			if strings.Contains(string(body), trace.TraceID) {
				received <- "pubsub"
			}
		}
		_, _ = w.Write([]byte(`{"messageIds":["1"]}`))
	}))
	defer server.Close()
	opts := []option.ClientOption{option.WithEndpoint(server.URL + "/"), option.WithHTTPClient(server.Client())}
	bq, err := bigquery.NewService(ctx, opts...)
	if err != nil {
		t.Fatal(err)
	}
	ps, err := pubsubapi.NewService(ctx, opts...)
	if err != nil {
		t.Fatal(err)
	}
	if err := insertBigQueryRow(ctx, bq, "project", "dataset", "table", trace); err != nil {
		t.Fatal(err)
	}
	if err := publishPubSubTrace(ctx, ps, "project", "topic", trace); err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"bigquery", "pubsub"} {
		select {
		case got := <-received:
			if got != want {
				t.Fatalf("expected %s, got %s", want, got)
			}
		default:
			t.Fatalf("%s payload not received", want)
		}
	}
}
