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

func TestEnvResolutionAndConnectorValidationFixes(t *testing.T) {
	t.Setenv("TEST_DD_API_KEY", "secret-dd-key")
	val, err := configValueChecked(map[string]string{"api_key": "env.TEST_DD_API_KEY"}, "api_key")
	if err != nil || val != "secret-dd-key" {
		t.Fatalf("configValueChecked set env = %q, %v", val, err)
	}
	if _, err := configValueChecked(map[string]string{"api_key": "env.MISSING_TEST_KEY"}, "api_key"); err == nil || !strings.Contains(err.Error(), "MISSING_TEST_KEY") {
		t.Fatalf("expected unset env var error, got %v", err)
	}

	// Datadog site normalization (strips http://, https://, trailing /)
	previous := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = previous })
	var gotURL string
	http.DefaultTransport = connectorTestTransport(func(req *http.Request) (*http.Response, error) {
		gotURL = req.URL.String()
		return &http.Response{StatusCode: http.StatusAccepted, Body: io.NopCloser(strings.NewReader("")), Header: make(http.Header)}, nil
	})
	if res := (&Runtime{}).Test(context.Background(), "datadog", Settings{
		Name:   "datadog",
		Config: map[string]string{"api_key": "env.TEST_DD_API_KEY", "site": "https://us5.datadoghq.com/"},
	}); !res.OK {
		t.Fatalf("datadog normalized site probe failed: %s", res.Error)
	}
	if gotURL != "https://http-intake.logs.us5.datadoghq.com/api/v2/logs" {
		t.Fatalf("unexpected datadog URL: %s", gotURL)
	}

	// New Relic rejects invalid region and includes account_id in payload
	if res := (&Runtime{}).Test(context.Background(), "newrelic", Settings{
		Name:   "newrelic",
		Config: map[string]string{"api_key": "nr-key", "account_id": "999", "region": "AP"},
	}); res.OK || !strings.Contains(res.Error, "region") {
		t.Fatalf("expected invalid region error, got %+v", res)
	}
	var nrBody string
	http.DefaultTransport = connectorTestTransport(func(req *http.Request) (*http.Response, error) {
		b, _ := io.ReadAll(req.Body)
		nrBody = string(b)
		return &http.Response{StatusCode: http.StatusAccepted, Body: io.NopCloser(strings.NewReader("")), Header: make(http.Header)}, nil
	})
	if res := (&Runtime{}).Test(context.Background(), "newrelic", Settings{
		Name:   "newrelic",
		Config: map[string]string{"api_key": "nr-key", "account_id": "999", "region": "EU"},
	}); !res.OK {
		t.Fatalf("newrelic EU probe failed: %s", res.Error)
	}
	if !strings.Contains(nrBody, `"account_id":"999"`) {
		t.Fatalf("expected account_id in New Relic payload, got %s", nrBody)
	}

	// Kafka TLS and SASL pair validation
	w, err := kafkaWriter(Settings{Name: "kafka", Config: map[string]string{"brokers": "broker:9093", "topic": "logs", "tls": "true"}})
	if err != nil {
		t.Fatalf("kafkaWriter with TLS: %v", err)
	}
	_ = w.Close()
	if _, err := kafkaWriter(Settings{Name: "kafka", Config: map[string]string{"brokers": "broker:9092", "topic": "logs", "username": "u"}}); err == nil {
		t.Fatal("expected error when username is set without password")
	}
}
