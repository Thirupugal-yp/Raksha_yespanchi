// Package lib provides core functionality for the Gateway HTTP service,
// including context propagation, header management, and integration with monitoring systems.
//
// This package handles the conversion of FastHTTP request contexts to Gateway contexts,
// ensuring that important metadata and tracking information is preserved across the system.
// It supports propagation of both Prometheus metrics and Maxim tracing data through HTTP headers.
package lib

import (
	"context"
	"encoding/json"
	"fmt"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/gateway/gateway/plugins/maxim"
	"github.com/gateway/gateway/plugins/semanticcache"
	"github.com/valyala/fasthttp"
)

const (
	// FastHTTPUserValueGatewayContext stores the active *schemas.GatewayContext on fasthttp.RequestCtx.
	// This allows transport middleware and request handlers to share the same context instance.
	FastHTTPUserValueGatewayContext = "__gateway_context"
	// FastHTTPUserValueGatewayCancel stores the cancel func for the active shared Gateway context.
	FastHTTPUserValueGatewayCancel = "__gateway_context_cancel"
	// FastHTTPUserValueLargeResponseMode marks requests that streamed a large response body.
	// It is used by transport middleware to avoid re-buffering response bodies for post-hooks.
	FastHTTPUserValueLargeResponseMode = "__gateway_large_response_mode"
	// FastHTTPUserValueModelCatalogResolution stores model catalog resolution metadata
	// set by prepare*Request functions (and inline realtime catalog lookups) when a
	// provider was auto-resolved. Picked up centrally in ConvertToGatewayContext to
	// add the routing engine log via EmitModelCatalogRoutingLog.
	FastHTTPUserValueModelCatalogResolution = "__gateway_model_catalog_resolution"
)

// ModelCatalogResolution carries the result of an automatic provider lookup so
// that ConvertToGatewayContext can emit the routing engine log in one place.
type ModelCatalogResolution struct {
	Model            string
	ResolvedProvider schemas.ModelProvider
	AllProviders     []schemas.ModelProvider
}

// EmitModelCatalogRoutingLog appends a RoutingEngineModelCatalog log entry and
// engines-used marker to gatewayCtx for an inline catalog resolution. Used by
// ConvertToGatewayContext (normal HTTP path) and by realtime handlers that
// bypass it (WebRTC, realtime client_secrets) so all paths emit observability
// in the same shape regardless of which routing layer did the lookup.
func EmitModelCatalogRoutingLog(gatewayCtx *schemas.GatewayContext, res *ModelCatalogResolution) {
	if gatewayCtx == nil || res == nil {
		return
	}
	providerStrs := make([]string, len(res.AllProviders))
	for i, p := range res.AllProviders {
		providerStrs[i] = string(p)
	}
	gatewayCtx.AppendRoutingEngineLog(schemas.RoutingEngineModelCatalog, schemas.LogLevelInfo, fmt.Sprintf(
		"No provider specified for model %s, found %d options in model catalog: [%s], selected: %s",
		res.Model, len(res.AllProviders), strings.Join(providerStrs, ", "), res.ResolvedProvider,
	))
	schemas.AppendToContextList(gatewayCtx, schemas.GatewayContextKeyRoutingEnginesUsed, schemas.RoutingEngineModelCatalog)
}

// ParseSessionIDFromBaggage extracts the session-id baggage member value.
// It supports simple W3C baggage parsing sufficient for log grouping.
func ParseSessionIDFromBaggage(header string) string {
	for _, member := range strings.Split(header, ",") {
		member = strings.TrimSpace(member)
		if member == "" {
			continue
		}

		parts := strings.SplitN(member, ";", 2)
		kv := strings.SplitN(strings.TrimSpace(parts[0]), "=", 2)
		if len(kv) != 2 {
			continue
		}

		key := strings.ToLower(strings.TrimSpace(kv[0]))
		value := strings.TrimSpace(kv[1])
		if key != "session-id" || value == "" {
			continue
		}
		if len(value) > 255 {
			if logger != nil {
				logger.Warn("session-id exceeds 255 chars, ignoring: length=%d, prefix=%s", len(value), value[:255])
			}
			continue
		}
		return value
	}
	return ""
}

// ConvertToGatewayContext converts a FastHTTP RequestCtx to a Gateway context,
// preserving important header values for monitoring and tracing purposes.
//
// The function processes several types of special headers:
// 1. Dimension Headers (x-uf-dim-*):
//   - All headers prefixed with 'x-uf-dim-' are collected into a map[string]string stored under
//     schemas.GatewayContextKeyDimensions and are forwarded to all observability integrations
//     (internal logs, OTEL spans, Prometheus custom labels, Datadog, etc.).
//   - The prefix is stripped and the remainder becomes the dimension key.
//   - Example: 'x-uf-dim-environment' with value 'production' stores {"environment": "production"}.
//
// 1a. Prometheus Headers (x-uf-prom-*) [DEPRECATED — use x-uf-dim-* instead]:
//   - All headers prefixed with 'x-uf-prom-' are still accepted for backward compatibility.
//
// 2. Maxim Tracing Headers (x-uf-maxim-*):
//   - Specifically handles 'x-uf-maxim-traceID' and 'x-uf-maxim-generationID'
//   - These headers enable trace correlation across service boundaries
//   - Values are stored using Maxim's context keys for consistency
//
// 3. MCP Headers (x-uf-mcp-*):
//   - Specifically handles 'x-uf-mcp-include-clients' and 'x-uf-mcp-include-tools' (include-only filtering)
//   - These headers enable MCP client and tool filtering
//   - Values are stored using MCP context keys for consistency
//
// 4. Governance Headers:
//   - x-uf-vk: Virtual key for governance (required for governance to work)
//
// 5. API Key Headers:
//   - Authorization: Bearer token format only (e.g., "Bearer sk-...") - OpenAI style
//   - x-api-key: Direct API key value - Anthropic style
//   - x-goog-api-key: Direct API key value - Google Gemini style
// 	 - x-uf-api-key references a stored API key name rather than the raw secret.
//   - Keys are extracted and stored in the context using schemas.GatewayContextKey
//   - This enables explicit key usage for requests via headers
//
// 6. Cancellable Context:
//   - Creates a cancellable context that can be used to cancel upstream requests when clients disconnect
//   - This is critical for streaming requests where write errors indicate client disconnects
//   - Also useful for non-streaming requests to allow provider-level cancellation
//
// 7. Extra Headers (x-uf-eh-*):
//   - Any header starting with 'x-uf-eh-' is collected and added to the map stored under schemas.GatewayContextKeyExtraHeaders
//   - The prefix is stripped, the remainder is lower-cased, and duplicate names append values
//   - This allows callers to send arbitrary context metadata without needing to extend the public schema
//
// 8. Session Stickiness Headers:
//   - x-uf-session-id: Session identifier for key binding (reuse same key across requests)
//   - x-uf-session-ttl: Per-request TTL override (duration string e.g. "30m" or seconds integer)
//
// 9. Raw Capture Headers (per-request override of provider config; accepts "true" or "false"):
//   - x-uf-send-back-raw-request: include raw provider request in the GatewayResponse returned to the caller
//   - x-uf-send-back-raw-response: include raw provider response in the GatewayResponse returned to the caller
//   - x-uf-store-raw-request-response: capture raw request/response for logging only (stripped from client response)

// Parameters:
//   - ctx: The FastHTTP request context containing the original headers
//   - store: HandlerStore providing per-request policy flags and header matchers
//
// Returns:
//   - *schemas.GatewayContext: A new cancellable context containing the propagated values
//   - context.CancelFunc: Function to cancel the context (should be called when request completes)
//
// Example Usage:
//
//	fastCtx := &fasthttp.RequestCtx{...}
//	gatewayCtx, cancel := ConvertToGatewayContext(fastCtx, handlerStore)
//	defer cancel() // Ensure cleanup
//	// gatewayCtx now contains propagated header values including Prometheus metrics,
//	// Maxim tracing data, MCP filters, governance keys, API keys, cache settings,
//	// session stickiness, and extra headers

func ConvertToGatewayContext(ctx *fasthttp.RequestCtx, store HandlerStore) (*schemas.GatewayContext, context.CancelFunc) {
	var matcher *HeaderMatcher
	mcpHeaderCombinedAllowlist := schemas.WhiteList{}
	allowPerRequestStorageOverride := false
	allowPerRequestRawOverride := false
	if store != nil {
		matcher = store.GetHeaderMatcher()
		mcpHeaderCombinedAllowlist = store.GetMCPHeaderCombinedAllowlist()
		allowPerRequestStorageOverride = store.ShouldAllowPerRequestStorageOverride()
		allowPerRequestRawOverride = store.ShouldAllowPerRequestRawOverride()
	}
	// Reuse a shared request-scoped context when available.
	var gatewayCtx *schemas.GatewayContext
	var cancel context.CancelFunc
	if existing, ok := ctx.UserValue(FastHTTPUserValueGatewayContext).(*schemas.GatewayContext); ok && existing != nil {
		if existingCancel, ok := ctx.UserValue(FastHTTPUserValueGatewayCancel).(context.CancelFunc); ok && existingCancel != nil {
			gatewayCtx = existing
			cancel = existingCancel
		} else {
			// Create one cancellable child context and promote it as the shared context.
			gatewayCtx, cancel = schemas.NewGatewayContextWithCancel(existing)
			ctx.SetUserValue(FastHTTPUserValueGatewayContext, gatewayCtx)
			ctx.SetUserValue(FastHTTPUserValueGatewayCancel, cancel)
		}
	}
	if gatewayCtx == nil {
		// Create cancellable context for requests that don't have a shared context yet.
		parent := context.Context(ctx)
		func() {
			// Zero-value fasthttp.RequestCtx can panic on Done(); fall back safely.
			defer func() {
				if recover() != nil {
					parent = context.Background()
				}
			}()
			_ = ctx.Done()
		}()
		gatewayCtx, cancel = schemas.NewGatewayContextWithCancel(parent)
		ctx.SetUserValue(FastHTTPUserValueGatewayContext, gatewayCtx)
		ctx.SetUserValue(FastHTTPUserValueGatewayCancel, cancel)
	}

	if cfg, ok := store.(*Config); ok {
		StampLargePayload(cfg, gatewayCtx)
	}

	// Preserve existing request-id if already present on the shared context.
	if existingRequestID, ok := gatewayCtx.Value(schemas.GatewayContextKeyRequestID).(string); !ok || existingRequestID == "" {
		// First, check if x-request-id header exists
		requestID := string(ctx.Request.Header.Peek("x-request-id"))
		if requestID == "" {
			requestID = uuid.New().String()
		}
		gatewayCtx.SetValue(schemas.GatewayContextKeyRequestID, requestID)
	}
	// Populating all user values from the request context
	ctx.VisitUserValuesAll(func(key, value any) {
		gatewayCtx.SetValue(key, value)
	})

	// When a prepare*Request function resolved a provider via the model catalog,
	// it stores the resolution info on the fasthttp context. Emit the routing
	// engine log and mark the engine as used centrally here.
	if res, ok := ctx.UserValue(FastHTTPUserValueModelCatalogResolution).(*ModelCatalogResolution); ok && res != nil {
		EmitModelCatalogRoutingLog(gatewayCtx, res)
	}

	// Initialize tags map for collecting maxim tags
	maximTags := make(map[string]string)
	// Initialize dimensions map for x-uf-dim-* headers
	dimensions := make(map[string]string)
	// Initialize extra headers map for headers prefixed with x-uf-eh-
	extraHeaders := make(map[string][]string)
	// Initialize extra headers map for headers in the mcp header combined allowlist
	mcpExtraHeaders := make(map[string][]string)
	// Security denylist of header names that should never be accepted (case-insensitive)
	// This denylist is always enforced regardless of user configuration
	securityDenylist := map[string]bool{
		"proxy-authorization": true,
		"cookie":              true,
		"host":                true,
		"content-length":      true,
		"connection":          true,
		"transfer-encoding":   true,

		// prevent auth/key overrides via x-uf-eh-*
		"x-api-key":       true,
		"x-goog-api-key":  true,
		"x-uf-api-key":    true,
		"x-uf-api-key-id": true,
		"x-uf-vk":         true,
		"x-uf-vk-id":      true,
		"x-uf-direct-key": true,
	}

	// Debug: Log header matcher state
	if logger != nil {
		if matcher != nil {
			logger.Debug("headerMatcher hasAllowlist=%v, hasDenylist=%v", matcher.HasAllowlist(), matcher.hasDenylist)
		} else {
			logger.Debug("headerMatcher is nil (allow all)")
		}
	}

	// Then process other headers
	ctx.Request.Header.All()(func(key, value []byte) bool {
		keyStr := strings.ToLower(string(key))
		if keyStr == "baggage" {
			if sessionID := ParseSessionIDFromBaggage(string(value)); sessionID != "" {
				gatewayCtx.SetValue(schemas.GatewayContextKeyParentRequestID, sessionID)
			}
			return true
		}
		if labelName, ok := strings.CutPrefix(keyStr, "x-uf-dim-"); ok && labelName != "" {
			if labelName != "path" && labelName != "method" {
				dimensions[labelName] = string(value)
			}
			return true
		}
		if labelName, ok := strings.CutPrefix(keyStr, "x-uf-prom-"); ok && labelName != "" {
			// x-uf-prom-* is Prometheus-only and must not flow into unified dimensions
			// (logs/OTEL/Maxim/etc). Prometheus plugin reads headers directly.
			return true
		}
		// Checking for maxim headers
		if labelName, ok := strings.CutPrefix(keyStr, "x-uf-maxim-"); ok {
			switch labelName {
			case string(maxim.GenerationIDKey):
				gatewayCtx.SetValue(schemas.GatewayContextKey(labelName), string(value))
			case string(maxim.TraceIDKey):
				gatewayCtx.SetValue(schemas.GatewayContextKey(labelName), string(value))
			case string(maxim.SessionIDKey):
				gatewayCtx.SetValue(schemas.GatewayContextKey(labelName), string(value))
			case string(maxim.TraceNameKey):
				gatewayCtx.SetValue(schemas.GatewayContextKey(labelName), string(value))
			case string(maxim.GenerationNameKey):
				gatewayCtx.SetValue(schemas.GatewayContextKey(labelName), string(value))
			case string(maxim.LogRepoIDKey):
				gatewayCtx.SetValue(schemas.GatewayContextKey(labelName), string(value))
			default:
				// apart from these all headers starting with x-uf-maxim- are keys for tags
				// collect them in the maximTags map
				maximTags[labelName] = string(value)
			}
			return true
		}
		// MCP control headers (include-only filtering)
		if labelName, ok := strings.CutPrefix(keyStr, "x-uf-mcp-"); ok {
			switch labelName {
			case "include-clients":
				fallthrough
			case "include-tools":
				// Parse comma-separated values into []string
				valueStr := string(value)
				var parsedValues []string
				if valueStr != "" {
					// Split by comma and trim whitespace
					for _, v := range strings.Split(valueStr, ",") {
						if trimmed := strings.TrimSpace(v); trimmed != "" {
							parsedValues = append(parsedValues, trimmed)
						}
					}
				} else {
					parsedValues = []string{""}
				}
				gatewayCtx.SetValue(schemas.GatewayContextKey("mcp-"+labelName), parsedValues)
				return true
			}
		}
		// Handle MCP session ID header (x-uf-mcp-session-id): a client-issued
		// opaque identifier used for session-mode per-user OAuth flows. Any
		// non-empty string the caller can re-present on subsequent /mcp calls.
		// 255-char cap matches ParseSessionIDFromBaggage so both ingestion
		// paths reject oversized lookup keys consistently.
		if keyStr == "x-uf-mcp-session-id" {
			if v := strings.TrimSpace(string(value)); v != "" {
				if len(v) > 255 {
					// Don't echo any of the value — x-uf-mcp-session-id is a
					// re-presentable lookup key for session-mode OAuth; the
					// length alone is enough for debugging.
					if logger != nil {
						logger.Warn("x-uf-mcp-session-id exceeds 255 chars, ignoring: length=%d (skipped last %d chars)", len(v), len(v)-255)
					}
					return true
				}
				gatewayCtx.SetValue(schemas.GatewayContextKeyMCPSessionID, v)
			}
			return true
		}
		// Handle virtual key header (x-uf-vk, authorization, x-api-key, x-goog-api-key headers)
		if keyStr == string(schemas.GatewayContextKeyVirtualKey) {
			gatewayCtx.SetValue(schemas.GatewayContextKeyVirtualKey, string(value))
			return true
		}
		if keyStr == "authorization" {
			valueStr := string(value)
			// Only accept Bearer token format: "Bearer ..."
			if strings.HasPrefix(strings.ToLower(valueStr), "bearer ") {
				authHeaderValue := strings.TrimSpace(valueStr[7:]) // Remove "Bearer " prefix
				if authHeaderValue != "" && strings.HasPrefix(strings.ToLower(authHeaderValue), governance.VirtualKeyPrefix) {
					gatewayCtx.SetValue(schemas.GatewayContextKeyVirtualKey, authHeaderValue)
					return true
				}
			}
		}
		if keyStr == "x-api-key" && strings.HasPrefix(strings.ToLower(string(value)), governance.VirtualKeyPrefix) {
			gatewayCtx.SetValue(schemas.GatewayContextKeyVirtualKey, string(value))
			return true
		}
		if keyStr == "x-goog-api-key" && strings.HasPrefix(strings.ToLower(string(value)), governance.VirtualKeyPrefix) {
			gatewayCtx.SetValue(schemas.GatewayContextKeyVirtualKey, string(value))
			return true
		}
		if keyStr == "x-uf-api-key" {
			if keyName := strings.TrimSpace(string(value)); keyName != "" {
				gatewayCtx.SetValue(schemas.GatewayContextKeyAPIKeyName, keyName)
			}
			return true
		}
		if keyStr == "x-uf-api-key-id" {
			if keyID := strings.TrimSpace(string(value)); keyID != "" {
				gatewayCtx.SetValue(schemas.GatewayContextKeyAPIKeyID, keyID)
			}
			return true
		}
		// Handle cache key header (x-uf-cache-key)
		if keyStr == "x-uf-cache-key" {
			gatewayCtx.SetValue(semanticcache.CacheKey, string(value))
			return true
		}
		// Handle cache TTL header (x-uf-cache-ttl)
		if keyStr == "x-uf-cache-ttl" {
			valueStr := string(value)
			var ttlDuration time.Duration
			var err error

			// First try to parse as duration (e.g., "30s", "5m", "1h")
			if ttlDuration, err = time.ParseDuration(valueStr); err != nil {
				// If that fails, try to parse as plain number and treat as seconds
				if seconds, parseErr := strconv.Atoi(valueStr); parseErr == nil && seconds > 0 {
					ttlDuration = time.Duration(seconds) * time.Second
					err = nil // Reset error since we successfully parsed as seconds
				}
			}

			if err == nil {
				gatewayCtx.SetValue(semanticcache.CacheTTLKey, ttlDuration)
			}
			// If both parsing attempts fail, we silently ignore the header and use default TTL
			return true
		}
		// Cache threshold header
		if keyStr == "x-uf-cache-threshold" {
			threshold, err := strconv.ParseFloat(string(value), 64)
			if err == nil {
				// Clamp threshold to the inclusive range [0.0, 1.0]
				if threshold < 0.0 {
					threshold = 0.0
				} else if threshold > 1.0 {
					threshold = 1.0
				}
				gatewayCtx.SetValue(semanticcache.CacheThresholdKey, threshold)
			}
			// If parsing fails, silently ignore the header (no context value set)
			return true
		}
		// Cache type header
		if keyStr == "x-uf-cache-type" {
			gatewayCtx.SetValue(semanticcache.CacheTypeKey, semanticcache.CacheType(string(value)))
			return true
		}
		// Cache no store header
		if keyStr == "x-uf-cache-no-store" {
			if valueStr := string(value); valueStr == "true" {
				gatewayCtx.SetValue(semanticcache.CacheNoStoreKey, true)
			}
			return true
		}
		// Session stickiness: session ID for key binding
		if keyStr == "x-uf-session-id" {
			if valueStr := strings.TrimSpace(string(value)); valueStr != "" {
				gatewayCtx.SetValue(schemas.GatewayContextKeySessionID, valueStr)
			}
			return true
		}
		// Session stickiness: per-request TTL override (duration string or seconds integer)
		if keyStr == "x-uf-session-ttl" {
			valueStr := strings.TrimSpace(string(value))
			var ttlDuration time.Duration
			var err error
			if ttlDuration, err = time.ParseDuration(valueStr); err != nil {
				if seconds, parseErr := strconv.Atoi(valueStr); parseErr == nil && seconds > 0 {
					ttlDuration = time.Duration(seconds) * time.Second
					err = nil
				}
			}
			if err == nil && ttlDuration > 0 {
				gatewayCtx.SetValue(schemas.GatewayContextKeySessionTTL, ttlDuration)
			}
			return true
		}
		if labelName, ok := strings.CutPrefix(keyStr, "x-uf-eh-"); ok {
			// Skip empty header names after prefix removal
			if labelName == "" {
				return true
			}
			// Normalize header name to lowercase
			labelName = strings.ToLower(labelName)
			// Validate against security denylist (always enforced)
			if securityDenylist[labelName] {
				return true
			}
			// Apply configurable header filter
			if matcher != nil && !matcher.ShouldAllow(labelName) {
				return true
			}
			// Append header value (allow multiple values for the same header)
			extraHeaders[labelName] = append(extraHeaders[labelName], string(value))
			return true
		}
		// Direct header forwarding: when allowlist is configured, any header explicitly
		// in the allowlist can be forwarded directly without the x-uf-eh- prefix.
		// This enables forwarding arbitrary headers like "anthropic-beta" directly.
		// Only applies when allowlist is non-empty (backward compatible).
		// Reserved x-uf-* headers are never forwarded and must fall through to their parsers below.
		if matcher != nil && matcher.HasAllowlist() && !strings.HasPrefix(keyStr, "x-uf-") {
			if matcher.MatchesAllow(keyStr) {
				// Validate against security denylist (always enforced)
				if securityDenylist[keyStr] {
					return true
				}
				// Check denylist
				if matcher.MatchesDeny(keyStr) {
					return true
				}
				// Forward the header directly with its original name
				if logger != nil {
					logger.Debug("forwarding header via allowlist: %s", keyStr)
				}
				extraHeaders[keyStr] = append(extraHeaders[keyStr], string(value))
				return true
			}
		}
		// Handle MCP extra headers
		if mcpHeaderCombinedAllowlist.IsAllowed(keyStr) {
			mcpExtraHeaders[keyStr] = append(mcpExtraHeaders[keyStr], string(value))
			return true
		}
		// Raw capture headers — all three support "true"/"false" to fully override the
		// provider-level config for this request.
		if keyStr == "x-uf-send-back-raw-request" {
			if b, err := strconv.ParseBool(string(value)); err == nil {
				gatewayCtx.SetValue(schemas.GatewayContextKeySendBackRawRequest, b)
			}
			return true
		}
		if keyStr == "x-uf-send-back-raw-response" {
			if b, err := strconv.ParseBool(string(value)); err == nil {
				gatewayCtx.SetValue(schemas.GatewayContextKeySendBackRawResponse, b)
			}
			return true
		}
		if keyStr == "x-uf-store-raw-request-response" {
			if b, err := strconv.ParseBool(string(value)); err == nil {
				gatewayCtx.SetValue(schemas.GatewayContextKeyStoreRawRequestResponse, b)
			}
			return true
		}
		if keyStr == "x-uf-disable-content-logging" {
			if b, err := strconv.ParseBool(string(value)); err == nil {
				gatewayCtx.SetValue(schemas.GatewayContextKeyDisableContentLogging, b)
			}
			return true
		}
		// Parent request ID header (for linking MCP tool calls to parent LLM requests)
		if keyStr == "x-uf-parent-request-id" {
			if valueStr := strings.TrimSpace(string(value)); valueStr != "" {
				gatewayCtx.SetValue(schemas.GatewayMCPAgentOriginalRequestID, valueStr)
			}
			return true
		}
		// Add passthrough extra params header support
		if keyStr == "x-uf-passthrough-extra-params" {
			if valueStr := string(value); valueStr == "true" {
				gatewayCtx.SetValue(schemas.GatewayContextKeyPassthroughExtraParams, true)
			}
			return true
		}
		if keyStr == "x-uf-disable-content-logging" {
			if b, err := strconv.ParseBool(string(value)); err == nil {
				gatewayCtx.SetValue(schemas.GatewayContextKeyDisableContentLogging, b)
			}
			return true
		}

		// Compat header: per-request override of compat plugin settings.
		// Accepts: "true" (enable all), JSON array of feature names, or ["*"] (enable all).
		// An empty array [] or absent header means no overrides.
		if keyStr == "x-uf-compat" {
			gatewayCtx.ClearValue(schemas.GatewayContextKeyCompatConvertTextToChat)
			gatewayCtx.ClearValue(schemas.GatewayContextKeyCompatConvertChatToResponses)
			gatewayCtx.ClearValue(schemas.GatewayContextKeyCompatShouldDropParams)
			gatewayCtx.ClearValue(schemas.GatewayContextKeyCompatShouldConvertParams)
			valueStr := strings.TrimSpace(string(value))
			if valueStr == "true" {
				gatewayCtx.SetValue(schemas.GatewayContextKeyCompatConvertTextToChat, true)
				gatewayCtx.SetValue(schemas.GatewayContextKeyCompatConvertChatToResponses, true)
				gatewayCtx.SetValue(schemas.GatewayContextKeyCompatShouldDropParams, true)
				gatewayCtx.SetValue(schemas.GatewayContextKeyCompatShouldConvertParams, true)
			} else if strings.HasPrefix(valueStr, "[") {
				var features []string
				if err := json.Unmarshal([]byte(valueStr), &features); err == nil {
					if len(features) == 1 && features[0] == "*" {
						gatewayCtx.SetValue(schemas.GatewayContextKeyCompatConvertTextToChat, true)
						gatewayCtx.SetValue(schemas.GatewayContextKeyCompatConvertChatToResponses, true)
						gatewayCtx.SetValue(schemas.GatewayContextKeyCompatShouldDropParams, true)
						gatewayCtx.SetValue(schemas.GatewayContextKeyCompatShouldConvertParams, true)
					} else {
						for _, f := range features {
							switch f {
							case "convert_text_to_chat":
								gatewayCtx.SetValue(schemas.GatewayContextKeyCompatConvertTextToChat, true)
							case "convert_chat_to_responses":
								gatewayCtx.SetValue(schemas.GatewayContextKeyCompatConvertChatToResponses, true)
							case "should_drop_params":
								gatewayCtx.SetValue(schemas.GatewayContextKeyCompatShouldDropParams, true)
							case "should_convert_params":
								gatewayCtx.SetValue(schemas.GatewayContextKeyCompatShouldConvertParams, true)
							}
						}
					}
				}
			}
			return true
		}
		return true
	})

	// Store the collected maxim tags in the context
	if len(maximTags) > 0 {
		gatewayCtx.SetValue(schemas.GatewayContextKey(maxim.TagsKey), maximTags)
	}

	// Store collected dimensions (x-uf-dim-* only) in the context
	if len(dimensions) > 0 {
		gatewayCtx.SetValue(schemas.GatewayContextKeyDimensions, dimensions)
	}

	// Store collected extra headers in the context if any were found
	if len(extraHeaders) > 0 {
		gatewayCtx.SetValue(schemas.GatewayContextKeyExtraHeaders, extraHeaders)
	}

	// Store collected MCP extra headers in the context if any were found
	if len(mcpExtraHeaders) > 0 {
		gatewayCtx.SetValue(schemas.GatewayContextKeyMCPExtraHeaders, mcpExtraHeaders)
	}

	// Collect all request headers for downstream use (e.g., governance required headers check)
	// Keys are lowercased for case-insensitive lookup
	allHeaders := make(map[string]string)
	ctx.Request.Header.All()(func(key, value []byte) bool {
		allHeaders[strings.ToLower(string(key))] = string(value)
		return true
	})
	gatewayCtx.SetValue(schemas.GatewayContextKeyRequestHeaders, allHeaders)

	// Collect all request query params for downstream use (e.g., governance routing CEL rules
	// that read params["..."]). Keys are lowercased for case-insensitive lookup.
	queryArgs := ctx.Request.URI().QueryArgs()
	if queryArgs.Len() > 0 {
		allQuery := make(map[string]string, queryArgs.Len())
		queryArgs.All()(func(key, value []byte) bool {
			allQuery[strings.ToLower(string(key))] = string(value)
			return true
		})
		gatewayCtx.SetValue(schemas.GatewayContextKeyRequestQuery, allQuery)
	}

	// Build and set the MCP callback base URL. Used by per-user OAuth (appends
	// /api/oauth/callback) and per-user headers (appends the workspace submit
	// path) resolvers when initiating their respective auth flows. Gateway is
	// acting as the OAuth client to upstream MCP servers here, so the client-
	// side override applies.
	var externalClientURL string
	if store != nil {
		externalClientURL = store.GetMCPExternalClientURL()
	}
	baseURL := BuildBaseURL(ctx, externalClientURL)
	if baseURL != "" {
		gatewayCtx.SetValue(schemas.GatewayContextKeyMCPCallbackBaseURL, baseURL)
	}

	gatewayCtx.SetValue(schemas.GatewayContextKeyAllowPerRequestStorageOverride, allowPerRequestStorageOverride)
	gatewayCtx.SetValue(schemas.GatewayContextKeyAllowPerRequestRawOverride, allowPerRequestRawOverride)

	// Direct key bypass: requires both the server-side AllowDirectKeys setting and the
	// per-request x-uf-direct-key: true header. The server setting is the admin opt-in;
	// the header is the per-request opt-in from the caller.
	if store != nil && store.ShouldAllowDirectKeys() && string(ctx.Request.Header.Peek("x-uf-direct-key")) == "true" {
		var apiKey string
		authHeader := string(ctx.Request.Header.Peek("Authorization"))
		if authHeader != "" {
			if strings.HasPrefix(strings.ToLower(authHeader), "bearer ") {
				authHeaderValue := strings.TrimSpace(authHeader[7:])
				if authHeaderValue != "" && !strings.HasPrefix(strings.ToLower(authHeaderValue), governance.VirtualKeyPrefix) {
					apiKey = authHeaderValue
				}
			}
		}
		if apiKey == "" {
			xAPIKey := strings.TrimSpace(string(ctx.Request.Header.Peek("x-api-key")))
			if xAPIKey != "" && !strings.HasPrefix(strings.ToLower(xAPIKey), governance.VirtualKeyPrefix) {
				apiKey = xAPIKey
			} else {
				xGoogleAPIKey := strings.TrimSpace(string(ctx.Request.Header.Peek("x-goog-api-key")))
				if xGoogleAPIKey != "" && !strings.HasPrefix(strings.ToLower(xGoogleAPIKey), governance.VirtualKeyPrefix) {
					apiKey = xGoogleAPIKey
				}
			}
		}
		if apiKey != "" {
			key := schemas.Key{
				ID:     "header-provided",
				Name:   "header-provided",
				Value:  schemas.SecretVar{Val: apiKey},
				Models: []string{},
				Weight: 1.0,
			}
			gatewayCtx.SetValue(schemas.GatewayContextKeyDirectKey, key)
		}
	}

	return gatewayCtx, cancel
}

// ValidateBaseURL checks that a URL is parseable with both scheme and host —
// the same gate BuildBaseURL applies before honoring an override. Empty values
// are accepted (caller decides whether absence is allowed). Logging is the
// caller's responsibility. The error intentionally omits the offending value:
// callers may pass URLs resolved from env vars (e.g. `env.MY_SECRET_URL`), so
// echoing the value back in API responses or logs would let an attacker probe
// process env state by feeding malformed env-var references.
func ValidateBaseURL(val string) error {
	if val == "" {
		return nil
	}
	parsed, err := url.Parse(val)
	if err != nil || parsed.Scheme == "" || parsed.Host == "" {
		return fmt.Errorf("must be a fully-qualified URL with scheme and host (e.g. https://proxy.example.com)")
	}
	return nil
}

// BuildBaseURL returns the effective base URL for OAuth callbacks and metadata discovery.
// When externalBaseURL is non-empty (set via config/UI/API), it takes priority so that
// deployments behind a reverse proxy advertise the proxy's public URL rather than the
// internal Host header seen by Gateway.
func BuildBaseURL(ctx *fasthttp.RequestCtx, externalBaseURL string) string {
	if override := strings.TrimRight(strings.TrimSpace(externalBaseURL), "/"); override != "" {
		if parsed, err := url.Parse(override); err == nil && parsed.Scheme != "" && parsed.Host != "" {
			return override
		}
	}
	scheme := "http"
	xfProto := strings.ToLower(strings.TrimSpace(string(ctx.Request.Header.Peek("X-Forwarded-Proto"))))
	if comma := strings.IndexByte(xfProto, ','); comma >= 0 {
		xfProto = strings.TrimSpace(xfProto[:comma])
	}
	// x-uf-forwarded-proto is honored for setups where a managed LB overwrites the
	// standard X-Forwarded-Proto (e.g. AWS L4 NLB -> ALB hops); the edge injects it.
	xbfProto := strings.ToLower(strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-forwarded-proto"))))
	if comma := strings.IndexByte(xbfProto, ','); comma >= 0 {
		xbfProto = strings.TrimSpace(xbfProto[:comma])
	}
	if ctx.IsTLS() || xfProto == "https" || xbfProto == "https" {
		scheme = "https"
	}
	host := string(ctx.Host())
	if host == "" {
		return ""
	}
	return fmt.Sprintf("%s://%s", scheme, host)
}

// BuildHTTPRequestFromFastHTTP creates an HTTPRequest from fasthttp context for streaming handlers.
// The returned request should be released with schemas.ReleaseHTTPRequest when done.
// Note: Body is not copied for streaming (body was already consumed for the request).
func BuildHTTPRequestFromFastHTTP(ctx *fasthttp.RequestCtx) *schemas.HTTPRequest {
	req := schemas.AcquireHTTPRequest()
	req.Method = string(ctx.Method())
	req.Path = string(ctx.Path())

	// Copy headers
	for key, value := range ctx.Request.Header.All() {
		req.Headers[string(key)] = string(value)
	}

	// Copy query params
	for key, value := range ctx.Request.URI().QueryArgs().All() {
		req.Query[string(key)] = string(value)
	}

	// Copy path parameters from user values
	ctx.VisitUserValuesAll(func(key, value any) {
		keyStr, keyIsString := key.(string)
		valueStr, valueIsString := value.(string)
		if !keyIsString || !valueIsString {
			return
		}
		if strings.HasPrefix(keyStr, "gateway-") ||
			keyStr == "GatewayContextKeyRequestID" ||
			keyStr == "trace_id" ||
			keyStr == "span_id" {
			return
		}
		req.PathParams[keyStr] = valueStr
	})

	// Note: Body not copied - for streaming, body was already consumed
	return req
}

// BuildHTTPResponseFromFastHTTP creates an HTTPResponse snapshot from fasthttp context.
// Only captures status code and headers — body is skipped because for streaming
// responses it is an active io.Reader that cannot be materialized.
// The returned response should be released with schemas.ReleaseHTTPResponse when done.
func BuildHTTPResponseFromFastHTTP(ctx *fasthttp.RequestCtx) *schemas.HTTPResponse {
	resp := schemas.AcquireHTTPResponse()
	resp.StatusCode = ctx.Response.StatusCode()
	for key, value := range ctx.Response.Header.All() {
		resp.Headers[string(key)] = string(value)
	}
	return resp
}
