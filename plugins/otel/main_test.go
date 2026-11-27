package otel

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"go.opentelemetry.io/otel"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/metric/metricdata"
)

func TestNewMetricsExporterDoesNotOverwriteGlobalMeterProvider(t *testing.T) {
	sentinel := sdkmetric.NewMeterProvider()
	prev := otel.GetMeterProvider()
	otel.SetMeterProvider(sentinel)
	t.Cleanup(func() {
		otel.SetMeterProvider(prev)
		_ = sentinel.Shutdown(context.Background())
	})

	ctx := context.Background()
	exp1, err := NewMetricsExporter(ctx, &MetricsConfig{
		ServiceName:  "svc-a",
		Endpoint:     "http://127.0.0.1:4318/v1/metrics",
		Protocol:     ProtocolHTTP,
		Insecure:     true,
		PushInterval: 60,
	})
	if err != nil {
		t.Fatalf("NewMetricsExporter(1): %v", err)
	}
	defer func() { _ = exp1.provider.Shutdown(context.Background()) }()

	exp2, err := NewMetricsExporter(ctx, &MetricsConfig{
		ServiceName:  "svc-b",
		Endpoint:     "http://127.0.0.1:4319/v1/metrics",
		Protocol:     ProtocolHTTP,
		Insecure:     true,
		PushInterval: 60,
	})
	if err != nil {
		t.Fatalf("NewMetricsExporter(2): %v", err)
	}
	defer func() { _ = exp2.provider.Shutdown(context.Background()) }()

	if otel.GetMeterProvider() != sentinel {
		t.Fatal("NewMetricsExporter overwrote global otel.MeterProvider")
	}
	if exp1.provider == exp2.provider {
		t.Fatal("expected distinct MeterProvider instances per profile")
	}
}

func TestRecordMetricsFromTraceCapturesMCPToolSpans(t *testing.T) {
	reader := sdkmetric.NewManualReader()
	provider := sdkmetric.NewMeterProvider(sdkmetric.WithReader(reader))
	t.Cleanup(func() { _ = provider.Shutdown(context.Background()) })

	exp := &MetricsExporter{
		provider: provider,
		meter:    provider.Meter("gateway-test"),
	}
	exp.initMetrics()

	plugin := &OtelPlugin{}
	start := time.Unix(1700000000, 0).UTC()
	trace := &schemas.Trace{
		TraceID: "trace-mcp-1",
		Spans: []*schemas.Span{
			{
				SpanID:    "span-mcp-1",
				Name:      "mcp.execute_tool",
				Kind:      schemas.SpanKindMCPTool,
				StartTime: start,
				EndTime:   start.Add(45 * time.Millisecond),
				Status:    schemas.SpanStatusOk,
				Attributes: map[string]any{
					schemas.AttrGatewayProviderName: "weather_server",
					schemas.AttrToolName:            "get_forecast",
					schemas.AttrOperationName:       "mcp_execute_tool",
				},
			},
		},
	}

	plugin.recordMetricsFromTrace(context.Background(), exp, trace)

	var rm metricdata.ResourceMetrics
	if err := reader.Collect(context.Background(), &rm); err != nil {
		t.Fatalf("Collect: %v", err)
	}

	var upstreamReqs, successReqs int64
	var foundToolAttr bool
	for _, sm := range rm.ScopeMetrics {
		for _, m := range sm.Metrics {
			switch m.Name {
			case "gateway_upstream_requests_total":
				sum := m.Data.(metricdata.Sum[int64])
				for _, dp := range sum.DataPoints {
					upstreamReqs += dp.Value
					for _, kv := range dp.Attributes.ToSlice() {
						if kv.Key == "model" && kv.Value.AsString() == "get_forecast" {
							foundToolAttr = true
						}
					}
				}
			case "gateway_success_requests_total":
				sum := m.Data.(metricdata.Sum[int64])
				for _, dp := range sum.DataPoints {
					successReqs += dp.Value
				}
			}
		}
	}
	if upstreamReqs != 1 || successReqs != 1 || !foundToolAttr {
		t.Fatalf("unexpected MCP span metrics: upstream=%d success=%d foundToolAttr=%v", upstreamReqs, successReqs, foundToolAttr)
	}
}
