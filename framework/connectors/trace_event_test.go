package connectors

import (
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
)

func TestTraceEventExtractsLLMSpanAndMCPToolSpans(t *testing.T) {
	start := time.Unix(1700000000, 0).UTC()
	trace := &schemas.Trace{
		TraceID:   "trace-1",
		RequestID: "req-1",
		StartTime: start,
		EndTime:   start.Add(250 * time.Millisecond),
		Spans: []*schemas.Span{
			{
				SpanID:    "span-llm",
				Name:      "chat.completion",
				Kind:      schemas.SpanKindLLMCall,
				StartTime: start,
				EndTime:   start.Add(200 * time.Millisecond),
				Status:    schemas.SpanStatusOk,
				Attributes: map[string]any{
					schemas.AttrProviderName:           "openai",
					schemas.AttrRequestModel:           "gpt-4o",
					schemas.AttrGatewayRoutingRuleID:   "rr-1",
					schemas.AttrGatewayRoutingRuleName: "primary-route",
					schemas.AttrGatewayPromptID:        "prompt-1",
					schemas.AttrGatewayPromptName:      "assistant-v1",
					schemas.AttrGatewayPromptVersion:   "3",
					schemas.AttrGatewaySkillID:         "skill-1",
					schemas.AttrGatewaySkillName:       "sql-helper",
					schemas.AttrGatewayBusinessUnitID:  "bu-1",
					schemas.AttrGatewayUserID:          "user-1",
					schemas.AttrPromptTokens:           120,
					schemas.AttrCompletionTokens:       30,
					schemas.AttrUsageCost:              0.0125,
				},
			},
			{
				SpanID:    "span-mcp",
				Name:      "mcp.execute_tool",
				Kind:      schemas.SpanKindMCPTool,
				StartTime: start.Add(50 * time.Millisecond),
				EndTime:   start.Add(90 * time.Millisecond),
				Status:    schemas.SpanStatusOk,
				Attributes: map[string]any{
					schemas.AttrToolName:              "weather_lookup",
					schemas.AttrGatewayProviderName:   "weather_server",
					schemas.AttrGatewayVirtualKeyID:   "vk-1",
					schemas.AttrGatewayBusinessUnitID: "bu-1",
				},
			},
		},
	}

	ev := traceEvent(trace)
	if ev[schemas.AttrProviderName] != "openai" || ev[schemas.AttrRequestModel] != "gpt-4o" {
		t.Fatalf("expected LLM span provider/model, got %#v", ev)
	}
	if ev[schemas.AttrGatewayRoutingRuleID] != "rr-1" || ev[schemas.AttrGatewayPromptID] != "prompt-1" || ev[schemas.AttrGatewaySkillID] != "skill-1" {
		t.Fatalf("missing routing/prompt/skill attrs: %#v", ev)
	}
	if ev[schemas.AttrGatewayBusinessUnitID] != "bu-1" || ev[schemas.AttrGatewayUserID] != "user-1" {
		t.Fatalf("missing BU/user attrs: %#v", ev)
	}
	if ev[schemas.AttrUsageCost] != 0.0125 || ev[schemas.AttrPromptTokens] != 120 {
		t.Fatalf("missing cost/tokens attrs: %#v", ev)
	}
	mcpTools, ok := ev["mcp_tools"].([]map[string]any)
	if !ok || len(mcpTools) != 1 || mcpTools[0][schemas.AttrToolName] != "weather_lookup" {
		t.Fatalf("expected mcp_tools slice with weather_lookup, got %#v", ev["mcp_tools"])
	}
}
