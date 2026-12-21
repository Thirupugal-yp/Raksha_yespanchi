package connectors

import (
	"context"
	"io"
	"net/http"
	"strings"
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

type connectorTestTransport func(*http.Request) (*http.Response, error)

func (f connectorTestTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	return f(req)
}

func TestExportTraceDispatchesEnabledConnectors(t *testing.T) {
	r := &Runtime{byName: make(map[string]Settings), enabled: make(map[string]bool)}
	trace := &schemas.Trace{TraceID: "audit-trace", RequestID: "audit-request"}
	for _, name := range ConnectorNames {
		r.ApplySettings(Settings{Name: name, Enabled: true, Config: map[string]string{}})
		if err := r.ExportTrace(context.Background(), trace); err == nil || !strings.Contains(err.Error(), name) {
			t.Fatalf("%s: expected configuration error, got %v", name, err)
		}
		r.Remove(name)
	}
	r.ApplySettings(Settings{Name: "datadog", Enabled: false})
	if err := r.ExportTrace(context.Background(), trace); err != nil {
		t.Fatalf("disabled connector should be skipped: %v", err)
	}
}

func TestDisabledConnectorProbeChecksConfiguration(t *testing.T) {
	r := &Runtime{}
	for _, name := range append(append([]string{}, ConnectorNames...), "unknown") {
		t.Run(name, func(t *testing.T) {
			result := r.Test(context.Background(), name, Settings{Name: name})
			if result.OK || result.Error == "" {
				t.Fatalf("empty %s configuration reported success: %+v", name, result)
			}
		})
	}
}

func TestDisabledConnectorProbeReachesHTTPDestination(t *testing.T) {
	previous := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = previous })
	var hosts []string
	http.DefaultTransport = connectorTestTransport(func(req *http.Request) (*http.Response, error) {
		hosts = append(hosts, req.URL.Host)
		return &http.Response{StatusCode: http.StatusAccepted, Body: io.NopCloser(strings.NewReader("")), Header: make(http.Header)}, nil
	})
	r := &Runtime{}
	for _, name := range []string{"datadog", "newrelic"} {
		result := r.Test(context.Background(), name, Settings{
			Name: name, Enabled: false,
			Config: map[string]string{"api_key": "test-key", "account_id": "123"},
		})
		if !result.OK {
			t.Fatalf("%s probe: %s", name, result.Error)
		}
	}
	if len(hosts) != 2 {
		t.Fatalf("expected two HTTP probes, got %v", hosts)
	}
}
