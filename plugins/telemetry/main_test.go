package telemetry

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/prometheus/client_golang/prometheus"
	io_prometheus_client "github.com/prometheus/client_model/go"
)

type noopTelemetryLogger struct{}

func (noopTelemetryLogger) Debug(string, ...any)                   {}
func (noopTelemetryLogger) Info(string, ...any)                    {}
func (noopTelemetryLogger) Warn(string, ...any)                    {}
func (noopTelemetryLogger) Error(string, ...any)                   {}
func (noopTelemetryLogger) Fatal(string, ...any)                   {}
func (noopTelemetryLogger) SetLevel(schemas.LogLevel)              {}
func (noopTelemetryLogger) SetOutputType(schemas.LoggerOutputType) {}
func (noopTelemetryLogger) LogHTTPRequest(schemas.LogLevel, string) schemas.LogEventBuilder {
	return schemas.NoopLogEvent
}

func gaugeValue(t *testing.T, vec *prometheus.GaugeVec, labels ...string) float64 {
	t.Helper()
	var m io_prometheus_client.Metric
	if err := vec.WithLabelValues(labels...).Write(&m); err != nil {
		t.Fatalf("Write gauge: %v", err)
	}
	return m.GetGauge().GetValue()
}

func sumCounterFamily(t *testing.T, reg *prometheus.Registry, metricName string) float64 {
	t.Helper()
	mfs, err := reg.Gather()
	if err != nil {
		t.Fatalf("Gather: %v", err)
	}
	var total float64
	for _, mf := range mfs {
		if mf.GetName() != metricName {
			continue
		}
		for _, m := range mf.GetMetric() {
			total += m.GetCounter().GetValue()
		}
	}
	return total
}

func TestActiveRequestsDecrementsOnceOnContextCancel(t *testing.T) {
	reg := prometheus.NewRegistry()
	p, err := Init(&Config{Registry: reg}, nil, noopTelemetryLogger{})
	if err != nil {
		t.Fatalf("Init: %v", err)
	}

	parentCtx, cancel := context.WithCancel(context.Background())
	gwCtx := schemas.NewGatewayContext(parentCtx, schemas.NoDeadline)
	req := &schemas.GatewayRequest{RequestType: schemas.ChatCompletionStreamRequest}

	if _, _, err := p.PreLLMHook(gwCtx, req); err != nil {
		t.Fatalf("PreLLMHook: %v", err)
	}
	if got := gaugeValue(t, p.ActiveRequests, string(schemas.ChatCompletionStreamRequest)); got != 1 {
		t.Fatalf("expected active requests = 1 after PreLLMHook, got %v", got)
	}

	cancel()
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		if gaugeValue(t, p.ActiveRequests, string(schemas.ChatCompletionStreamRequest)) == 0 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if got := gaugeValue(t, p.ActiveRequests, string(schemas.ChatCompletionStreamRequest)); got != 0 {
		t.Fatalf("expected active requests = 0 after cancel, got %v", got)
	}

	// Subsequent PostLLMHook on the cancelled request must NOT double-decrement below 0.
	gwErr := &schemas.GatewayError{
		ExtraFields: schemas.GatewayErrorExtraFields{
			RequestType: schemas.ChatCompletionStreamRequest,
			Provider:    schemas.OpenAI,
		},
	}
	if _, _, err := p.PostLLMHook(gwCtx, nil, gwErr); err != nil {
		t.Fatalf("PostLLMHook: %v", err)
	}
	if got := gaugeValue(t, p.ActiveRequests, string(schemas.ChatCompletionStreamRequest)); got != 0 {
		t.Fatalf("expected active requests = 0 after PostLLMHook (no double decrement), got %v", got)
	}
}

func TestPostLLMHookCountsMultimodalAndPassthroughTokens(t *testing.T) {
	reg := prometheus.NewRegistry()
	p, err := Init(&Config{Registry: reg}, nil, noopTelemetryLogger{})
	if err != nil {
		t.Fatalf("Init: %v", err)
	}

	responses := []*schemas.GatewayResponse{
		{
			CompactionResponse: &schemas.GatewayCompactionResponse{
				Usage: &schemas.ResponsesResponseUsage{
					InputTokens:  100,
					OutputTokens: 40,
					InputTokensDetails: &schemas.ResponsesResponseInputTokens{
						CachedReadTokens: 25,
					},
				},
				ExtraFields: schemas.GatewayResponseExtraFields{
					RequestType:            schemas.ChatCompletionRequest,
					Provider:               schemas.OpenAI,
					OriginalModelRequested: "gpt-4o",
				},
			},
		},
		{
			ImageGenerationResponse: &schemas.GatewayImageGenerationResponse{
				Usage: &schemas.ImageUsage{
					InputTokens:  50,
					OutputTokens: 20,
				},
				ExtraFields: schemas.GatewayResponseExtraFields{
					RequestType:            schemas.ImageGenerationRequest,
					Provider:               schemas.OpenAI,
					OriginalModelRequested: "gpt-image-1",
				},
			},
		},
		{
			SpeechResponse: &schemas.GatewaySpeechResponse{
				Usage: &schemas.SpeechUsage{
					InputTokens:  30,
					OutputTokens: 15,
				},
				ExtraFields: schemas.GatewayResponseExtraFields{
					RequestType:            schemas.SpeechRequest,
					Provider:               schemas.OpenAI,
					OriginalModelRequested: "gpt-4o-mini-tts",
				},
			},
		},
		{
			PassthroughResponse: &schemas.GatewayPassthroughResponse{
				PassthroughUsage: &schemas.GatewayPassthroughUsage{
					LLMUsage: &schemas.GatewayLLMUsage{
						PromptTokens:     70,
						CompletionTokens: 10,
					},
				},
				ExtraFields: schemas.GatewayResponseExtraFields{
					RequestType:            schemas.PassthroughRequest,
					Provider:               schemas.Anthropic,
					OriginalModelRequested: "claude-sonnet-4",
				},
			},
		},
	}

	for _, resp := range responses {
		gwCtx := schemas.NewGatewayContext(context.Background(), schemas.NoDeadline)
		reqType := resp.GetExtraFields().RequestType
		if _, _, err := p.PreLLMHook(gwCtx, &schemas.GatewayRequest{RequestType: reqType}); err != nil {
			t.Fatalf("PreLLMHook(%s): %v", reqType, err)
		}
		if _, _, err := p.PostLLMHook(gwCtx, resp, nil); err != nil {
			t.Fatalf("PostLLMHook(%s): %v", reqType, err)
		}
	}

	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		if sumCounterFamily(t, reg, "gateway_input_tokens_total") == 250 &&
			sumCounterFamily(t, reg, "gateway_output_tokens_total") == 85 &&
			sumCounterFamily(t, reg, "gateway_cache_read_input_tokens_total") == 25 {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf(
		"token counter mismatch: input=%v (want 250) output=%v (want 85) cache_read=%v (want 25)",
		sumCounterFamily(t, reg, "gateway_input_tokens_total"),
		sumCounterFamily(t, reg, "gateway_output_tokens_total"),
		sumCounterFamily(t, reg, "gateway_cache_read_input_tokens_total"),
	)
}
