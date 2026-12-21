package telemetry

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	dto "github.com/prometheus/client_model/go"
	"github.com/prometheus/common/expfmt"
	"github.com/valyala/fasthttp"
)

func TestPrometheusScrapeAndPush(t *testing.T) {
	pushed := make(chan bool, 4)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		decoder := expfmt.NewDecoder(r.Body, expfmt.ResponseFormat(r.Header))
		found := false
		for {
			var family dto.MetricFamily
			if err := decoder.Decode(&family); err != nil {
				break
			}
			if family.GetName() == "audit_requests_total" && len(family.Metric) > 0 && family.Metric[0].GetCounter().GetValue() == 1 {
				found = true
			}
		}
		select {
		case pushed <- found:
		default:
		}
		w.WriteHeader(http.StatusAccepted)
	}))
	defer server.Close()

	enabled := true
	p, err := Init(&Config{MetricsEnabled: &enabled}, nil, gateway.NewNoOpLogger())
	if err != nil {
		t.Fatal(err)
	}
	defer p.Cleanup()
	counter := prometheus.NewCounter(prometheus.CounterOpts{Name: "audit_requests_total", Help: "Audit requests."})
	p.GetRegistry().MustRegister(counter)
	counter.Inc()

	rec := httptest.NewRecorder()
	promhttp.HandlerFor(p.GetMetricsGatherer(), promhttp.HandlerOpts{}).ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/metrics", nil))
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "audit_requests_total 1") {
		t.Fatalf("scrape failed: status %d", rec.Code)
	}
	if !p.IsMetricsEnabled() {
		t.Fatal("scraping should be enabled")
	}
	if err := p.EnablePushGateway(&PushGatewayConfig{
		Enabled: true, PushGatewayURL: schemas.NewSecretVar(server.URL), JobName: "audit", PushInterval: 60,
	}); err != nil {
		t.Fatal(err)
	}
	select {
	case found := <-pushed:
		if !found {
			t.Fatal("pushed payload missing counter")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("push gateway did not receive metrics")
	}
}

func TestEnabledPushRequiresURL(t *testing.T) {
	_, err := Init(&Config{PushGateway: &PushGatewayConfig{Enabled: true}}, nil, gateway.NewNoOpLogger())
	if err == nil || !strings.Contains(err.Error(), "push_gateway_url") {
		t.Fatalf("expected missing URL error, got %v", err)
	}
}

func TestBrowserAIRequestsExcludedFromPrometheusHTTPMetrics(t *testing.T) {
	p, err := Init(&Config{}, nil, gateway.NewNoOpLogger())
	if err != nil {
		t.Fatal(err)
	}
	defer p.Cleanup()
	calls := 0
	handler := p.HTTPMiddleware(func(ctx *fasthttp.RequestCtx) {
		calls++
		ctx.SetStatusCode(http.StatusOK)
	})
	for _, path := range []string{"/api/browser-ai", "/api/browser-ai/logs", "/api/browser-ai/agents/heartbeat", "/api/config"} {
		var ctx fasthttp.RequestCtx
		ctx.Request.SetRequestURI(path)
		handler(&ctx)
	}
	if calls != 4 {
		t.Fatalf("expected all requests to run, got %d", calls)
	}
	families, err := p.GetRegistry().Gather()
	if err != nil {
		t.Fatal(err)
	}
	found := false
	for _, family := range families {
		if family.GetName() != "http_requests_total" {
			continue
		}
		for _, metric := range family.Metric {
			for _, label := range metric.Label {
				if label.GetName() == "path" {
					if strings.HasPrefix(label.GetValue(), "/api/browser-ai") {
						t.Fatalf("Browser AI path recorded: %s", label.GetValue())
					}
					if label.GetValue() == "/api/config" && metric.GetCounter().GetValue() == 1 {
						found = true
					}
				}
			}
		}
	}
	if !found {
		t.Fatal("expected gateway HTTP request metric")
	}
}
