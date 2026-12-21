package otel

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	collectorpb "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	"google.golang.org/protobuf/proto"
)

func TestHTTPProfileExportsTrace(t *testing.T) {
	received := make(chan *collectorpb.ExportTraceServiceRequest, 1)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		var request collectorpb.ExportTraceServiceRequest
		if err := proto.Unmarshal(body, &request); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		received <- &request
		w.WriteHeader(http.StatusOK)
	}))
	defer server.Close()
	p, err := Init(context.Background(), &Config{Profiles: []*Profile{{
		Enabled: true, ServiceName: "audit", Protocol: ProtocolHTTP,
		CollectorURL: schemas.NewSecretVar(server.URL),
	}}}, gateway.NewNoOpLogger(), nil, "test")
	if err != nil {
		t.Fatal(err)
	}
	defer p.Cleanup()
	start := time.Now()
	span := &schemas.Span{SpanID: "1234567890abcdef", Name: "audit", StartTime: start, EndTime: start.Add(time.Millisecond)}
	trace := &schemas.Trace{TraceID: "1234567890abcdef1234567890abcdef", RootSpan: span, Spans: []*schemas.Span{span}}
	if err := p.Inject(context.Background(), trace); err != nil {
		t.Fatal(err)
	}
	select {
	case request := <-received:
		if len(request.ResourceSpans) != 1 || len(request.ResourceSpans[0].ScopeSpans) != 1 || len(request.ResourceSpans[0].ScopeSpans[0].Spans) != 1 {
			t.Fatalf("unexpected OTLP payload: %v", request)
		}
	case <-time.After(time.Second):
		t.Fatal("collector did not receive trace")
	}
}

func TestHTTPProfileReportsExportFailure(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer server.Close()
	p, err := Init(context.Background(), &Config{Profiles: []*Profile{{
		Enabled: true, Protocol: ProtocolHTTP, CollectorURL: schemas.NewSecretVar(server.URL),
	}}}, gateway.NewNoOpLogger(), nil, "test")
	if err != nil {
		t.Fatal(err)
	}
	defer p.Cleanup()
	if err := p.Inject(context.Background(), &schemas.Trace{TraceID: "audit"}); err == nil {
		t.Fatal("expected collector failure to be reported")
	}
}
