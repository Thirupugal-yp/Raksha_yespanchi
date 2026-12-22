package connectors

import (
	"time"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/core/schemas"
)

func traceEvent(trace *schemas.Trace) map[string]any {
	if trace == nil {
		return map[string]any{}
	}
	event := map[string]any{
		"trace_id":    trace.TraceID,
		"request_id":  trace.RequestID,
		"start_time":  trace.StartTime.UTC().Format(time.RFC3339Nano),
		"end_time":    trace.EndTime.UTC().Format(time.RFC3339Nano),
		"duration_ms": trace.EndTime.Sub(trace.StartTime).Milliseconds(),
	}
	if trace.Attributes != nil {
		if v, ok := trace.Attributes[schemas.TraceAttrSessionID]; ok {
			event["session_id"] = v
		}
		if v, ok := trace.Attributes[schemas.TraceAttrDimensions]; ok {
			event["dimensions"] = v
		}
	}
	if trace.RootSpan != nil {
		mergeSpanAttrs(event, trace.RootSpan)
	}
	var primarySpan *schemas.Span
	var mcpSpans []map[string]any
	for _, span := range trace.Spans {
		if span == nil {
			continue
		}
		switch span.Kind {
		case schemas.SpanKindLLMCall, schemas.SpanKindEmbedding, schemas.SpanKindSpeech, schemas.SpanKindTranscription:
			if primarySpan == nil || span.EndTime.After(primarySpan.EndTime) {
				primarySpan = span
			}
		case schemas.SpanKindRetry:
			// Use retry span only if no primary LLM span succeeded/matched, or as latest attempt.
			if primarySpan == nil || span.EndTime.After(primarySpan.EndTime) {
				primarySpan = span
			}
		case schemas.SpanKindMCPTool:
			mcpSpans = append(mcpSpans, buildMCPSpanEntry(span))
		case schemas.SpanKindMCPClient:
			if span.Attributes != nil && span.Attributes[schemas.AttrToolName] != nil {
				mcpSpans = append(mcpSpans, buildMCPSpanEntry(span))
			}
		default:
			// Back-compat fallback for synthetic traces built in tests without SpanKind set.
			if primarySpan == nil && span.Name == "llm.call" {
				primarySpan = span
			}
		}
	}
	if primarySpan != nil {
		mergeSpanAttrs(event, primarySpan)
		if primarySpan.Status != "" {
			event["status"] = string(primarySpan.Status)
		}
		if primarySpan.StatusMsg != "" {
			event["status_message"] = primarySpan.StatusMsg
		}
	}
	if len(mcpSpans) > 0 {
		event["mcp_tools"] = mcpSpans
	}
	return event
}

func buildMCPSpanEntry(span *schemas.Span) map[string]any {
	entry := map[string]any{
		"span_id":     span.SpanID,
		"name":        span.Name,
		"status":      string(span.Status),
		"duration_ms": span.EndTime.Sub(span.StartTime).Milliseconds(),
	}
	if span.StatusMsg != "" {
		entry["status_message"] = span.StatusMsg
	}
	mergeMCPSpanAttrs(entry, span)
	return entry
}

func mergeMCPSpanAttrs(event map[string]any, span *schemas.Span) {
	if span == nil || span.Attributes == nil {
		return
	}
	for _, key := range []string{
		schemas.AttrOperationName,
		schemas.AttrToolName,
		schemas.AttrToolCallID,
		schemas.AttrToolType,
		schemas.AttrGatewayProviderName,
		schemas.AttrProviderName,
		schemas.AttrVirtualKeyID,
		schemas.AttrVirtualKeyName,
		schemas.AttrGatewayVirtualKeyID,
		schemas.AttrGatewayVirtualKeyName,
		schemas.AttrTeamID,
		schemas.AttrTeamName,
		schemas.AttrGatewayTeamID,
		schemas.AttrGatewayTeamName,
		schemas.AttrCustomerID,
		schemas.AttrCustomerName,
		schemas.AttrGatewayCustomerID,
		schemas.AttrGatewayCustomerName,
		schemas.AttrGatewayBusinessUnitID,
		schemas.AttrGatewayBusinessUnitName,
		schemas.AttrGatewayUserID,
		schemas.AttrGatewayUserName,
		schemas.AttrError,
		schemas.AttrErrorType,
		schemas.AttrErrorTypeSpec,
		schemas.AttrErrorCode,
		"error.message",
		"error",
	} {
		if v, ok := span.Attributes[key]; ok && v != nil {
			event[key] = v
		}
	}
	if _, hasErr := event["error"]; !hasErr {
		if v, ok := event[schemas.AttrError]; ok && v != nil {
			event["error"] = v
		}
	}
}

func mergeSpanAttrs(event map[string]any, span *schemas.Span) {
	if span == nil || span.Attributes == nil {
		return
	}
	for _, key := range []string{
		schemas.AttrProviderName,
		schemas.AttrGatewayProviderName,
		schemas.AttrRequestModel,
		schemas.AttrResponseModel,
		schemas.AttrOperationName,
		schemas.AttrLegacyRequestType,
		schemas.AttrFinishReason,
		schemas.AttrFinishReasons,
		schemas.AttrVirtualKeyID,
		schemas.AttrVirtualKeyName,
		schemas.AttrGatewayVirtualKeyID,
		schemas.AttrGatewayVirtualKeyName,
		schemas.AttrSelectedKeyID,
		schemas.AttrSelectedKeyName,
		schemas.AttrGatewaySelectedKeyID,
		schemas.AttrGatewaySelectedKeyName,
		schemas.AttrRoutingRuleID,
		schemas.AttrRoutingRuleName,
		schemas.AttrGatewayRoutingRuleID,
		schemas.AttrGatewayRoutingRuleName,
		schemas.AttrTeamID,
		schemas.AttrTeamName,
		schemas.AttrGatewayTeamID,
		schemas.AttrGatewayTeamName,
		schemas.AttrGatewayTeamIDs,
		schemas.AttrGatewayTeamNames,
		schemas.AttrCustomerID,
		schemas.AttrCustomerName,
		schemas.AttrGatewayCustomerID,
		schemas.AttrGatewayCustomerName,
		schemas.AttrGatewayCustomerIDs,
		schemas.AttrGatewayCustomerNames,
		schemas.AttrGatewayBusinessUnitID,
		schemas.AttrGatewayBusinessUnitName,
		schemas.AttrGatewayBusinessUnitIDs,
		schemas.AttrGatewayBusinessUnitNames,
		schemas.AttrGatewayUserID,
		schemas.AttrGatewayUserName,
		schemas.AttrGatewayPromptID,
		schemas.AttrGatewayPromptName,
		schemas.AttrGatewayPromptVersion,
		schemas.AttrGatewaySkillID,
		schemas.AttrGatewaySkillName,
		schemas.AttrFallbackIndex,
		schemas.AttrGatewayFallbackIndex,
		schemas.AttrNumberOfRetries,
		schemas.AttrGatewayRetries,
		schemas.AttrPromptTokens,
		schemas.AttrCompletionTokens,
		schemas.AttrInputTokens,
		schemas.AttrOutputTokens,
		schemas.AttrTotalTokens,
		schemas.AttrUsageCost,
		schemas.AttrUsageCacheReadInputTokens,
		schemas.AttrUsageCacheCreationInputTokens,
		schemas.AttrUsageReasoningOutputTokens,
		schemas.AttrTimeToFirstToken,
		schemas.AttrTimeToFirstChunk,
		schemas.AttrError,
		schemas.AttrErrorType,
		schemas.AttrErrorTypeSpec,
		schemas.AttrErrorCode,
		"http.status_code",
		"status_code",
		"error.message",
		"error",
	} {
		if v, ok := span.Attributes[key]; ok && v != nil {
			event[key] = v
		}
	}
	if _, hasErr := event["error"]; !hasErr {
		if v, ok := event[schemas.AttrError]; ok && v != nil {
			event["error"] = v
		}
	}
}

func encodeEvent(event map[string]any) ([]byte, error) {
	return sonic.Marshal(event)
}
