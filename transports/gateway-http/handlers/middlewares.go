package handlers

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"slices"
	"sort"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	providerUtils "github.com/gateway/gateway/core/providers/utils"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/rbac"
	"github.com/gateway/gateway/framework/temptoken"
	"github.com/gateway/gateway/framework/tracing"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/gateway/gateway/transports/gateway-http/integrations"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
)

var loggingSkipPaths = []string{"/health", "/_next", "/api/dev"}
var realtimeTransportPaths = buildRealtimeTransportPathSet()

// SecurityHeadersMiddleware sets security-related HTTP headers on every response.
// This should wrap the outermost handler so all responses (API, UI, errors) include these headers.
func SecurityHeadersMiddleware() schemas.GatewayHTTPMiddleware {
	return func(next fasthttp.RequestHandler) fasthttp.RequestHandler {
		return func(ctx *fasthttp.RequestCtx) {
			ctx.Response.Header.Set("X-Frame-Options", "DENY")
			ctx.Response.Header.Set("X-Content-Type-Options", "nosniff")
			ctx.Response.Header.Set("Referrer-Policy", "strict-origin-when-cross-origin")
			ctx.Response.Header.Set("Content-Security-Policy", "default-src 'self' https://*.google.com https://*.googleapis.com; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://*.google.com https://*.googleapis.com https://*.gstatic.com; style-src 'self' 'unsafe-inline' https://*.google.com https://*.googleapis.com https://*.gstatic.com; img-src 'self' data: https: https://*.google.com https://*.gstatic.com; font-src 'self' data: https://fonts.gstatic.com; connect-src 'self' https: wss: https://*.google.com https://*.googleapis.com; frame-src 'self' https://*.google.com https://*.googleapis.com; frame-ancestors 'none'; object-src 'none'; base-uri 'self'")
			ctx.Response.Header.Set("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
			// Only set HSTS when serving over HTTPS (detected via reverse proxy header or direct TLS)
			if string(ctx.Request.Header.Peek("X-Forwarded-Proto")) == "https" || ctx.IsTLS() {
				ctx.Response.Header.Set("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
			}
			next(ctx)
		}
	}
}

// clientForwardedIP returns the client-supplied originating IP from reverse-proxy
// headers, or "" if none are present. X-Forwarded-For may be a comma-separated list
// (client, proxy1, proxy2); the leftmost entry is the original client.
//
// These headers are caller-controlled and unauthenticated unless Gateway sits behind
// a trusted proxy that overwrites them. The value is logged as http.forwarded_for —
// separate from the authoritative http.remote_addr (the real TCP peer) — so a forged
// header cannot mask the true peer in the access log.
func clientForwardedIP(ctx *fasthttp.RequestCtx) string {
	if xff := strings.TrimSpace(string(ctx.Request.Header.Peek("X-Forwarded-For"))); xff != "" {
		if first, _, found := strings.Cut(xff, ","); found {
			return strings.TrimSpace(first)
		}
		return xff
	}
	if xrip := strings.TrimSpace(string(ctx.Request.Header.Peek("X-Real-IP"))); xrip != "" {
		return xrip
	}
	return ""
}

// corsMiddlewareConfig is an immutable snapshot of the CORS-relevant client config.
// The slices are cloned at construction so a hot reload mutating the source
// ClientConfig in place cannot race with in-flight requests reading these fields.
type corsMiddlewareConfig struct {
	dumpErrorsInConsoleLogs bool
	allowedOrigins          []string
	allowedHeaders          []string
}

// newCorsMiddlewareConfig builds an immutable snapshot from the live config,
// cloning the slices so the snapshot never aliases the shared ClientConfig.
func newCorsMiddlewareConfig(config *lib.Config) *corsMiddlewareConfig {
	if config == nil || config.ClientConfig == nil {
		return nil
	}
	return &corsMiddlewareConfig{
		dumpErrorsInConsoleLogs: config.ClientConfig.DumpErrorsInConsoleLogs,
		allowedOrigins:          slices.Clone(config.ClientConfig.AllowedOrigins),
		allowedHeaders:          slices.Clone(config.ClientConfig.AllowedHeaders),
	}
}

// CorsMiddleware handles CORS headers for localhost and configured allowed origins.
// The snapshot is held in an atomic.Pointer so UpdateConfig can swap it at runtime
// without racing in-flight requests, which read the pointer concurrently. Because the
// snapshot is immutable (slices cloned), readers never observe a torn or half-updated
// config even while a reload swaps in a new one.
type CorsMiddleware struct {
	config atomic.Pointer[corsMiddlewareConfig]
}

func NewCorsMiddleware(config *lib.Config) *CorsMiddleware {
	c := &CorsMiddleware{}
	c.config.Store(newCorsMiddlewareConfig(config))
	return c
}

// UpdateConfig atomically swaps in a fresh immutable snapshot of the configuration.
// In-flight requests reading the pointer observe either the old or the new snapshot,
// never a torn value. ReloadClientConfigFromConfigStore must call this whenever the
// client config is refreshed, mirroring how AuthMiddleware is updated.
func (c *CorsMiddleware) UpdateConfig(config *lib.Config) {
	c.config.Store(newCorsMiddlewareConfig(config))
}

// CorsMiddleware handles CORS headers for localhost and configured allowed origins
func (c *CorsMiddleware) Middleware() schemas.GatewayHTTPMiddleware {
	return func(next fasthttp.RequestHandler) fasthttp.RequestHandler {
		return func(ctx *fasthttp.RequestCtx) {
			// Snapshot the config once per request so a concurrent UpdateConfig swap
			// cannot apply two different configs within a single response.
			cfg := c.config.Load()
			if cfg == nil {
				SendError(ctx, fasthttp.StatusInternalServerError, "CORS middleware configuration not loaded")
				return
			}
			shouldLog := slices.IndexFunc(loggingSkipPaths, func(path string) bool {
				return strings.HasPrefix(string(ctx.RequestURI()), path)
			}) == -1
			if shouldLog {
				startTime := time.Now()
				defer func() {
					statusCode := ctx.Response.Header.StatusCode()
					level := schemas.LogLevelInfo
					if statusCode >= 500 {
						level = schemas.LogLevelError
					} else if statusCode >= 400 {
						level = schemas.LogLevelWarn
					}
					logBuilder := logger.LogHTTPRequest(level, "request completed").
						Str("http.method", string(ctx.Method())).
						Str("http.target", string(ctx.RequestURI())).
						Int("http.status_code", statusCode).
						Int64("http.request_duration_ms", time.Since(startTime).Milliseconds()).
						Str("http.remote_addr", ctx.RemoteAddr().String()).
						Str("http.user_agent", string(ctx.Request.Header.UserAgent()))
					if forwarded := clientForwardedIP(ctx); forwarded != "" {
						logBuilder = logBuilder.Str("http.forwarded_for", forwarded)
					}
					if traceID, ok := ctx.UserValue(schemas.GatewayContextKeyTraceID).(string); ok && traceID != "" {
						logBuilder = logBuilder.Str("trace_id", traceID)
					}
					if cfg.dumpErrorsInConsoleLogs {
						if statusCode >= 400 && !ctx.Response.IsBodyStream() {
							if body := ctx.Response.Body(); len(body) > 0 {
								logBuilder = logBuilder.Str("http.error", string(body))
							}
						}
					}
					logBuilder.Send()
				}()
			}
			origin := string(ctx.Request.Header.Peek("Origin"))
			allowed := IsOriginAllowed(origin, cfg.allowedOrigins)
			// Credentialed CORS only for exact origins (never for "*" or subdomain wildcards).
			credentialed := originAllowsCredentials(origin, cfg.allowedOrigins, string(ctx.Host()))

			allowedHeaders := []string{
				"Content-Type",
				"Authorization",
				"X-Requested-With",
				"X-Stainless-Timeout",
				"X-Api-Key",
				"X-OpenAI-Agents-SDK",
				"X-Operation-ID",
				// Prompt Repo / MCP playground headers (case-insensitive match in browsers)
				"x-uf-mcp-include-clients",
				"x-uf-mcp-include-tools",
				"x-uf-api-key-id",
				"x-uf-skill-id",
				"x-uf-prompt-id",
				"x-uf-prompt-version",
				"x-uf-prompt-environment",
			}
			if slices.Contains(cfg.allowedHeaders, "*") {
				if credentialed {
					// Per the Fetch spec, Access-Control-Allow-Headers: * is NOT treated as a
					// wildcard when Access-Control-Allow-Credentials: true is set — browsers
					// interpret it as a literal header name. For credentialed preflight requests,
					// reflect back the requested headers instead.
					if requestedHeaders := string(ctx.Request.Header.Peek("Access-Control-Request-Headers")); requestedHeaders != "" {
						allowedHeaders = []string{requestedHeaders}
					}
					// For non-preflight requests (no Access-Control-Request-Headers), keep defaults.
				} else {
					allowedHeaders = []string{"*"}
				}
			} else if len(cfg.allowedHeaders) > 0 {
				// append allowed headers from config to the default headers
				for _, header := range cfg.allowedHeaders {
					if !slices.Contains(allowedHeaders, header) {
						allowedHeaders = append(allowedHeaders, header)
					}
				}
			}
			// Check if origin is allowed (localhost always allowed + configured origins)
			if allowed {
				ctx.Response.Header.Set("Access-Control-Allow-Origin", origin)
				ctx.Response.Header.Set("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, PATCH, OPTIONS, HEAD")
				ctx.Response.Header.Set("Access-Control-Allow-Headers", strings.Join(allowedHeaders, ", "))
				ctx.Response.Header.Set("Access-Control-Expose-Headers", "Retry-After")
				if credentialed {
					ctx.Response.Header.Set("Access-Control-Allow-Credentials", "true")
				}
				ctx.Response.Header.Set("Access-Control-Max-Age", "86400")
				// Vary: Origin tells caches that the response varies based on the Origin
				// request header, preventing incorrect CORS headers from being served.
				ctx.Response.Header.Set("Vary", "Origin")
			}
			// Handle preflight OPTIONS requests
			if string(ctx.Method()) == "OPTIONS" {
				if allowed {
					ctx.SetStatusCode(fasthttp.StatusOK)
				} else {
					ctx.SetStatusCode(fasthttp.StatusForbidden)
				}
				return
			}
			next(ctx)
		}
	}
}

// RequestDecompressionMiddleware transparently decompresses compressed request bodies.
// Two paths based on compressed Content-Length:
//   - Large or chunked (CL > threshold or CL unknown): streaming decompression via
//     SetBodyStream, avoiding full body materialization. Uses pooled gzip readers
//     matching the response-side pattern in core/providers/utils.
//   - Small (CL ≤ threshold): buffered decompression via io.ReadAll + SetBodyRaw,
//     with decompression bomb protection via MaxRequestBodySizeMB.
func RequestDecompressionMiddleware(config *lib.Config) schemas.GatewayHTTPMiddleware {
	return func(next fasthttp.RequestHandler) fasthttp.RequestHandler {
		return func(ctx *fasthttp.RequestCtx) {
			if lp := config.LargePayload(); lp != nil && lp.Enabled && lp.MaxPayload > 0 {
				if cl := ctx.Request.Header.ContentLength(); cl > int(lp.MaxPayload) {
					SendError(ctx, fasthttp.StatusRequestEntityTooLarge, fmt.Sprintf("request body exceeds large-payload max of %d bytes", lp.MaxPayload))
					return
				}
			}
			if len(ctx.Request.Header.ContentEncoding()) == 0 {
				next(ctx)
				return
			}

			if shouldStreamDecompress(config, ctx) {
				cleanup, applied, err := streamingDecompress(ctx)
				if err != nil {
					SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("invalid compressed request body: %v", err))
					return
				}
				if applied {
					next(ctx)
					cleanup()
					return
				}
				// No body stream available (StreamRequestBody not enabled) — fall
				// through to the buffered decompression path below.
			}

			// Buffered path: small compressed request — materialize fully.
			maxRequestBodyBytes := 100 * 1024 * 1024 // default 100 MB (matches decodeRequestBodyWithLimit fallback)
			if config != nil && config.ClientConfig.MaxRequestBodySizeMB > 0 {
				maxRequestBodyBytes = config.ClientConfig.MaxRequestBodySizeMB * 1024 * 1024
			}

			body, err := decodeRequestBodyWithLimit(&ctx.Request, maxRequestBodyBytes)
			if errors.Is(err, errRequestBodyTooLarge) {
				SendError(ctx, fasthttp.StatusRequestEntityTooLarge, fmt.Sprintf("decompressed request body exceeds max allowed size of %d bytes", maxRequestBodyBytes))
				return
			}
			if err != nil {
				SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("invalid compressed request body: %v", err))
				return
			}

			ctx.Request.SetBodyRaw(body)
			ctx.Request.Header.Del(fasthttp.HeaderContentEncoding)
			ctx.Request.Header.Del(fasthttp.HeaderContentLength)
			next(ctx)
		}
	}
}

// shouldStreamDecompress returns true when the compressed request body should
// use streaming decompression rather than full materialization. Uses the
// config threshold (set by enterprise from LargePayloadConfig.RequestThresholdBytes)
// or falls back to DefaultLargePayloadRequestThresholdBytes.
// Chunked requests (unknown size) always stream to be safe.
func shouldStreamDecompress(config *lib.Config, ctx *fasthttp.RequestCtx) bool {
	contentLength := ctx.Request.Header.ContentLength()
	// Chunked transfer encoding: fasthttp reports -1. Size unknown, stream to be safe.
	if contentLength < 0 {
		return true
	}
	var threshold int64 = schemas.DefaultLargePayloadRequestThresholdBytes
	if config != nil && config.StreamingDecompressThreshold > 0 {
		threshold = config.StreamingDecompressThreshold
	}
	return int64(contentLength) > threshold
}

// streamingDecompress wraps the request body stream with a streaming decompression
// reader, avoiding full body materialization for large compressed requests.
// Returns (cleanup, applied, err):
//   - applied=true: body stream was wrapped; caller must invoke cleanup after the
//     handler chain completes and the body is fully consumed.
//   - applied=false: no body stream available (StreamRequestBody not enabled on the
//     server). Caller should fall back to the buffered decompression path.
func streamingDecompress(ctx *fasthttp.RequestCtx) (cleanup func(), applied bool, err error) {
	bodyStream := ctx.RequestBodyStream()
	if bodyStream == nil {
		return func() {}, false, nil
	}

	encoding := strings.ToLower(strings.TrimSpace(
		string(ctx.Request.Header.ContentEncoding()),
	))

	decompReader, cleanup, err := newDecompressReader(bodyStream, encoding)
	if err != nil {
		return nil, false, err
	}

	ctx.Request.SetBodyStream(decompReader, -1)
	ctx.Request.Header.Del(fasthttp.HeaderContentEncoding)
	ctx.Request.Header.Del(fasthttp.HeaderContentLength)

	return cleanup, true, nil
}

var errRequestBodyTooLarge = errors.New("decompressed request body exceeds max allowed size")

// decodeRequestBodyWithLimit decodes the request body with a limit on the size of the body.
func decodeRequestBodyWithLimit(req *fasthttp.Request, maxRequestBodyBytes int) ([]byte, error) {
	encoding := strings.ToLower(strings.TrimSpace(string(req.Header.ContentEncoding())))
	bodyReader := bytes.NewReader(req.Body())

	var reader io.Reader = bodyReader
	cleanup := func() {}
	if encoding != "" {
		var err error
		reader, cleanup, err = newDecompressReader(bodyReader, encoding)
		if err != nil {
			return nil, err
		}
	}
	defer cleanup()

	if maxRequestBodyBytes <= 0 {
		maxRequestBodyBytes = 100 * 1024 * 1024 // 100 MB hard cap
	}

	limitedReader := &io.LimitedReader{R: reader, N: int64(maxRequestBodyBytes + 1)}
	body, err := io.ReadAll(limitedReader)
	if err != nil {
		return nil, err
	}
	if len(body) > maxRequestBodyBytes {
		return nil, errRequestBodyTooLarge
	}
	return body, nil
}

// newDecompressReader wraps r with a decompression reader for the given encoding.
// All encodings use pooled readers from core/providers/utils. The returned cleanup
// function must be called when the reader is no longer needed.
func newDecompressReader(r io.Reader, encoding string) (io.Reader, func(), error) {
	switch encoding {
	case "gzip":
		gz, err := providerUtils.AcquireGzipReader(r)
		if err != nil {
			return nil, nil, err
		}
		return gz, func() { providerUtils.ReleaseGzipReader(gz) }, nil
	case "deflate":
		fr, err := providerUtils.AcquireFlateReader(r)
		if err != nil {
			return nil, nil, err
		}
		return fr, func() { providerUtils.ReleaseFlateReader(fr) }, nil
	case "br":
		br := providerUtils.AcquireBrotliReader(r)
		return br, func() { providerUtils.ReleaseBrotliReader(br) }, nil
	case "zstd":
		dec, err := providerUtils.AcquireZstdDecoder(r)
		if err != nil {
			return nil, nil, err
		}
		return dec, func() { providerUtils.ReleaseZstdDecoder(dec) }, nil
	default:
		return nil, nil, fmt.Errorf("%w: %q", fasthttp.ErrContentEncodingUnsupported, encoding)
	}
}

// TransportInterceptorMiddleware runs all plugin HTTP transport interceptors.
// It converts the fasthttp request to a serializable HTTPRequest, runs all plugin interceptors,
// and applies any modifications back to the fasthttp context.
func TransportInterceptorMiddleware(config *lib.Config) schemas.GatewayHTTPMiddleware {
	return func(next fasthttp.RequestHandler) fasthttp.RequestHandler {
		return func(ctx *fasthttp.RequestCtx) {
			plugins := config.GetLoadedHTTPTransportPlugins()
			if len(plugins) == 0 {
				next(ctx)
				return
			}
			// Get or create GatewayContext from fasthttp context
			gatewayCtx := getGatewayContextFromFastHTTP(ctx)
			// Acquire pooled request
			req := schemas.AcquireHTTPRequest()
			defer schemas.ReleaseHTTPRequest(req)
			fasthttpToHTTPRequest(ctx, req)
			// Run plugin interceptors
			for _, plugin := range plugins {
				pluginName := plugin.GetName()
				pluginCtx := gatewayCtx.WithPluginScope(&pluginName)
				resp, err := plugin.HTTPTransportPreHook(pluginCtx, req)
				pluginCtx.ReleasePluginScope()
				if err != nil {
					// Short-circuit with error — drain plugin logs before returning
					if logs := gatewayCtx.DrainPluginLogs(); len(logs) > 0 {
						ctx.SetUserValue(schemas.GatewayContextKeyTransportPluginLogs, logs)
					}
					ctx.SetStatusCode(fasthttp.StatusInternalServerError)
					ctx.SetBodyString(err.Error())
					return
				}
				if resp != nil {
					// Short-circuit with response — drain plugin logs before returning
					if logs := gatewayCtx.DrainPluginLogs(); len(logs) > 0 {
						ctx.SetUserValue(schemas.GatewayContextKeyTransportPluginLogs, logs)
					}
					applyHTTPResponseToCtx(ctx, resp)
					return
				}
				// If we got here, the plugin may have modified req in-place
			}
			// Drain pre-hook plugin logs and store on fasthttp context for trace attachment
			if preHookLogs := gatewayCtx.DrainPluginLogs(); len(preHookLogs) > 0 {
				ctx.SetUserValue(schemas.GatewayContextKeyTransportPluginLogs, preHookLogs)
			}
			// Apply modifications back to fasthttp context
			applyHTTPRequestToCtx(ctx, req)
			// Adding user values
			for key, value := range gatewayCtx.GetUserValues() {
				ctx.SetUserValue(key, value)
			}
			next(ctx)

			// For streaming responses, store a callback to run post-hooks after the stream ends.
			// The streaming handler calls this BEFORE reader.Done() so that errors can
			// still be sent as SSE events. applyResponse=false because the response is
			// already on the wire and mutating ctx.Response would corrupt the chunked stream.
			//
			// IMPORTANT: The callback must NOT access ctx — fasthttp recycles RequestCtx
			// after the response body stream completes. All needed data is eagerly captured
			// here (while ctx is still valid) and passed through the closure.
			if deferred, ok := ctx.UserValue(schemas.GatewayContextKeyDeferTraceCompletion).(bool); ok && deferred {
				// Verify the completer slot exists before allocating pooled snapshots.
				// The streaming handler pre-allocates this *atomic.Value; if absent,
				// skip work to avoid leaking pooled HTTPRequest/HTTPResponse objects.
				slot, ok := ctx.UserValue(schemas.GatewayContextKeyTransportPostHookCompleter).(*atomic.Value)
				if !ok {
					return
				}

				// Eagerly snapshot request/response from ctx before it can be recycled.
				capturedReq := lib.BuildHTTPRequestFromFastHTTP(ctx)
				capturedResp := lib.BuildHTTPResponseFromFastHTTP(ctx)
				// Snapshot pre-hook transport plugin logs already accumulated on ctx.
				var preHookLogs []schemas.PluginLogEntry
				if logs, ok := ctx.UserValue(schemas.GatewayContextKeyTransportPluginLogs).([]schemas.PluginLogEntry); ok {
					preHookLogs = logs
				}

				completer := func() ([]schemas.PluginLogEntry, error) {
					defer schemas.ReleaseHTTPRequest(capturedReq)
					defer schemas.ReleaseHTTPResponse(capturedResp)
					postHookLogs, err := runTransportPostHooksCaptured(capturedReq, capturedResp, plugins, gatewayCtx)
					allLogs := preHookLogs
					if len(postHookLogs) > 0 {
						allLogs = append(allLogs, postHookLogs...)
					}
					return allLogs, err
				}

				// Store the completer in the atomic.Value slot that the streaming handler
				// placed on ctx. The goroutine reads from its closure-captured copy of
				// the slot, avoiding any ctx access after the handler returns.
				slot.Store(completer)
				return
			}

			_ = runTransportPostHooks(ctx, plugins, gatewayCtx, true)
		}
	}
}

// runTransportPostHooks runs HTTPTransportPostHook for all plugins in reverse order,
// drains plugin logs, and applies the response back to the fasthttp context.
// Used for both non-streaming (inline) and streaming (deferred callback) paths.
//
// Transport-level plugin logs are stored in fasthttp UserValues (keyed by
// GatewayContextKeyTransportPluginLogs) rather than directly on GatewayContext,
// because transport hooks operate at the fasthttp layer before/after the core
// GatewayContext lifecycle. These logs are merged into the trace by the
// TracingMiddleware at trace completion, alongside core-level plugin logs
// which travel through GatewayContext → Trace → AttachPluginLogs.
func runTransportPostHooks(ctx *fasthttp.RequestCtx, plugins []schemas.HTTPTransportPlugin, gatewayCtx *schemas.GatewayContext, applyResponse bool) error {
	shouldApplyShortCircuit := applyResponse
	httpResp := schemas.AcquireHTTPResponse()
	defer schemas.ReleaseHTTPResponse(httpResp)
	fasthttpResponseToHTTPResponse(ctx, httpResp)

	// Build request from current fasthttp state (original pooled req may have been released)
	req := schemas.AcquireHTTPRequest()
	defer schemas.ReleaseHTTPRequest(req)
	fasthttpToHTTPRequest(ctx, req)

	// Run http post-hooks in reverse order
	for i := len(plugins) - 1; i >= 0; i-- {
		plugin := plugins[i]
		pluginName := plugin.GetName()
		pluginCtx := gatewayCtx.WithPluginScope(&pluginName)
		err := plugin.HTTPTransportPostHook(pluginCtx, req, httpResp)
		pluginCtx.ReleasePluginScope()
		if err != nil {
			logger.Warn("error in HTTPTransportPostHook for plugin %s: %s", pluginName, err.Error())
			// Drain plugin logs before returning on error
			if postHookLogs := gatewayCtx.DrainPluginLogs(); len(postHookLogs) > 0 {
				if existing, ok := ctx.UserValue(schemas.GatewayContextKeyTransportPluginLogs).([]schemas.PluginLogEntry); ok {
					ctx.SetUserValue(schemas.GatewayContextKeyTransportPluginLogs, append(existing, postHookLogs...))
				} else {
					ctx.SetUserValue(schemas.GatewayContextKeyTransportPluginLogs, postHookLogs)
				}
			}
			if shouldApplyShortCircuit {
				applyHTTPResponseToCtx(ctx, httpResp)
			}
			return fmt.Errorf("transport post-hook plugin %s: %w", pluginName, err)
		}
	}
	// Drain post-hook plugin logs and merge with pre-hook logs
	if postHookLogs := gatewayCtx.DrainPluginLogs(); len(postHookLogs) > 0 {
		if existing, ok := ctx.UserValue(schemas.GatewayContextKeyTransportPluginLogs).([]schemas.PluginLogEntry); ok {
			ctx.SetUserValue(schemas.GatewayContextKeyTransportPluginLogs, append(existing, postHookLogs...))
		} else {
			ctx.SetUserValue(schemas.GatewayContextKeyTransportPluginLogs, postHookLogs)
		}
	}
	if shouldApplyShortCircuit {
		applyHTTPResponseToCtx(ctx, httpResp)
	}
	return nil
}

// runTransportPostHooksCaptured is the goroutine-safe variant of runTransportPostHooks.
// It uses pre-captured HTTPRequest and HTTPResponse snapshots instead of reading from
// a fasthttp RequestCtx, which may have been recycled by the time this runs in a
// streaming goroutine. Returns accumulated plugin logs (instead of writing them to
// ctx.UserValue) so the caller can forward them to the trace completer.
func runTransportPostHooksCaptured(capturedReq *schemas.HTTPRequest, capturedResp *schemas.HTTPResponse, plugins []schemas.HTTPTransportPlugin, gatewayCtx *schemas.GatewayContext) ([]schemas.PluginLogEntry, error) {
	// Clone into fresh pooled objects so plugins can mutate without affecting the snapshots.
	req := schemas.AcquireHTTPRequest()
	defer schemas.ReleaseHTTPRequest(req)
	req.Method = capturedReq.Method
	req.Path = capturedReq.Path
	for k, v := range capturedReq.Headers {
		req.Headers[k] = v
	}
	for k, v := range capturedReq.Query {
		req.Query[k] = v
	}
	for k, v := range capturedReq.PathParams {
		req.PathParams[k] = v
	}

	httpResp := schemas.AcquireHTTPResponse()
	defer schemas.ReleaseHTTPResponse(httpResp)
	httpResp.StatusCode = capturedResp.StatusCode
	for k, v := range capturedResp.Headers {
		httpResp.Headers[k] = v
	}

	var allLogs []schemas.PluginLogEntry

	// Run http post-hooks in reverse order
	for i := len(plugins) - 1; i >= 0; i-- {
		plugin := plugins[i]
		pluginName := plugin.GetName()
		pluginCtx := gatewayCtx.WithPluginScope(&pluginName)
		err := plugin.HTTPTransportPostHook(pluginCtx, req, httpResp)
		pluginCtx.ReleasePluginScope()
		if err != nil {
			logger.Warn("error in HTTPTransportPostHook for plugin %s: %s", pluginName, err.Error())
			if postHookLogs := gatewayCtx.DrainPluginLogs(); len(postHookLogs) > 0 {
				allLogs = append(allLogs, postHookLogs...)
			}
			return allLogs, fmt.Errorf("transport post-hook plugin %s: %w", pluginName, err)
		}
	}
	// Drain post-hook plugin logs
	if postHookLogs := gatewayCtx.DrainPluginLogs(); len(postHookLogs) > 0 {
		allLogs = append(allLogs, postHookLogs...)
	}
	return allLogs, nil
}

// getGatewayContextFromFastHTTP gets or creates a GatewayContext from fasthttp context.
func getGatewayContextFromFastHTTP(ctx *fasthttp.RequestCtx) *schemas.GatewayContext {
	return schemas.NewGatewayContext(ctx, schemas.NoDeadline)
}

// fasthttpToHTTPRequest populates a pooled HTTPRequest from fasthttp context.
func fasthttpToHTTPRequest(ctx *fasthttp.RequestCtx, req *schemas.HTTPRequest) {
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
	// The fasthttp router stores path variables (like {file_id}, {model}) as user values
	// We extract all string user values that are likely path parameters
	ctx.VisitUserValuesAll(func(key, value any) {
		// Only process string keys and string values
		keyStr, keyIsString := key.(string)
		valueStr, valueIsString := value.(string)
		if !keyIsString || !valueIsString {
			return
		}
		// Skip internal Gateway system keys and tracing keys
		if strings.HasPrefix(keyStr, "gateway-") ||
			keyStr == "GatewayContextKeyRequestID" ||
			keyStr == "trace_id" ||
			keyStr == "span_id" {
			return
		}
		// Store as path parameter
		req.PathParams[keyStr] = valueStr
	})

	// Skip body copy for large payloads.
	// Check threshold first (set by RequestThresholdMiddleware before this middleware runs)
	// because the large-payload-mode flag is only set later inside the handler hook.
	if threshold, ok := ctx.UserValue(schemas.GatewayContextKeyLargePayloadRequestThreshold).(int64); ok && threshold > 0 {
		cl := int64(ctx.Request.Header.ContentLength())
		// Skip body copy when CL exceeds threshold OR CL is unknown (streaming/
		// chunked, e.g. after streaming decompression deletes the header).
		if cl > threshold || cl < 0 {
			return
		}
	}
	if isLargePayload, ok := ctx.UserValue(schemas.GatewayContextKeyLargePayloadMode).(bool); ok && isLargePayload {
		return
	}
	body := ctx.Request.Body()
	if len(body) > 0 {
		req.Body = make([]byte, len(body))
		copy(req.Body, body)
	}
}

// applyHTTPRequestToCtx applies modifications from HTTPRequest back to fasthttp context.
func applyHTTPRequestToCtx(ctx *fasthttp.RequestCtx, req *schemas.HTTPRequest) {
	// If path/method is different, throw error
	if req.Method != string(ctx.Method()) || req.Path != string(ctx.Path()) {
		logger.Error("request method/path mismatch: %s %s != %s %s", req.Method, req.Path, string(ctx.Method()), string(ctx.Path()))
		SendError(ctx, fasthttp.StatusConflict, "request method/path was modified by a plugin, this is not allowed")
		return
	}
	// Apply headers
	for key, value := range req.Headers {
		ctx.Request.Header.Set(key, value)
	}
	// Apply query params
	for key, value := range req.Query {
		ctx.Request.URI().QueryArgs().Set(key, value)
	}
	// Apply body if set
	if req.Body != nil {
		ctx.Request.SetBody(req.Body)
	}
}

// applyHTTPResponseToCtx writes a short-circuit response to fasthttp context.
func applyHTTPResponseToCtx(ctx *fasthttp.RequestCtx, resp *schemas.HTTPResponse) {
	ctx.SetStatusCode(resp.StatusCode)
	for key, value := range resp.Headers {
		ctx.Response.Header.Set(key, value)
	}
	if resp.Body != nil {
		ctx.SetBody(resp.Body)
	}
}

// fasthttpResponseToHTTPResponse populates a pooled HTTPResponse from fasthttp context.
func fasthttpResponseToHTTPResponse(ctx *fasthttp.RequestCtx, resp *schemas.HTTPResponse) {
	resp.StatusCode = ctx.Response.StatusCode()
	for key, value := range ctx.Response.Header.All() {
		resp.Headers[string(key)] = string(value)
	}
	// Skip response body copy for streaming (SSE) responses — the body is an active
	// io.Reader consumed by fasthttp's writeBodyChunked. Calling Body() would race
	// with the chunked writer (Body() drains and closes the bodyStream).
	if deferred, ok := ctx.UserValue(schemas.GatewayContextKeyDeferTraceCompletion).(bool); ok && deferred {
		return
	}
	// Skip response body copy when large payload/response mode is active — the response is
	// streamed directly to the client and materializing it here would spike memory.
	if isLargePayload, ok := ctx.UserValue(schemas.GatewayContextKeyLargePayloadMode).(bool); ok && isLargePayload {
		return
	}
	if isLargeResponse, ok := ctx.UserValue(lib.FastHTTPUserValueLargeResponseMode).(bool); ok && isLargeResponse {
		return
	}
	// Also skip if response Content-Length exceeds the configured response threshold.
	if threshold, ok := ctx.UserValue(schemas.GatewayContextKeyLargeResponseThreshold).(int64); ok && threshold > 0 {
		if int64(ctx.Response.Header.ContentLength()) > threshold {
			return
		}
	}
	body := ctx.Response.Body()
	if len(body) > 0 {
		resp.Body = make([]byte, len(body))
		copy(resp.Body, body)
	}
}

// isWorkspaceAdminRole is true for dashboard super-admin and sub-admin.
// Every other role (user, developer, custom RBAC) is treated as a Prompt Repo member.
func isWorkspaceAdminRole(role string) bool {
	role = strings.ToLower(strings.TrimSpace(role))
	return role == "admin" || role == "sub_admin"
}

// markLocalAdminIfSessionAdmin sets IsLocalAdmin only for admin/sub_admin sessions.
func markLocalAdminIfSessionAdmin(ctx *fasthttp.RequestCtx, store configstore.ConfigStore, token string) {
	if store == nil || token == "" {
		return
	}
	session, err := store.GetSession(context.Background(), token)
	if err != nil || session == nil {
		return
	}
	if isWorkspaceAdminRole(session.Role) {
		ctx.SetUserValue(schemas.IsLocalAdminContextKey, true)
	}
}

// isBootstrapAdmin reports whether username is the env/config super admin, which has no
// governance_users row. When the auth config cannot be read the session is trusted.
func (m *AuthMiddleware) isBootstrapAdmin(username string) bool {
	authConfig, err := m.store.GetAuthConfig(context.Background())
	if err != nil || authConfig == nil || authConfig.AdminUserName == nil {
		return true
	}
	return strings.EqualFold(strings.TrimSpace(username), strings.TrimSpace(authConfig.AdminUserName.GetValue()))
}

// enrichInferenceFromDashboardSession stamps user_id/user_name and, when a member
// has an assigned Virtual Key, binds it onto /v1 requests that arrive with a
// dashboard session cookie. External API callers without a session cookie are unchanged.
// Members with no assigned VK are allowed through (Auto / configured provider keys).
// Returns a non-empty error message when the member must be blocked.
func (m *AuthMiddleware) enrichInferenceFromDashboardSession(ctx *fasthttp.RequestCtx) string {
	if m == nil || m.store == nil {
		return ""
	}
	token := string(ctx.Request.Header.Cookie("token"))
	if token == "" {
		if existing, ok := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string); ok {
			token = existing
		}
	}
	if token == "" {
		return ""
	}
	session, err := m.store.GetSession(context.Background(), token)
	if err != nil || session == nil || session.ExpiresAt.Before(time.Now()) {
		return ""
	}
	ctx.SetUserValue(schemas.GatewayContextKeySessionToken, token)
	if isWorkspaceAdminRole(session.Role) {
		ctx.SetUserValue(schemas.IsLocalAdminContextKey, true)
	}

	dbUser, err := m.store.GetUserByUsername(context.Background(), session.Username)
	if err != nil || dbUser == nil {
		// Bootstrap env admin may have no governance_users row — allow through. A deleted
		// admin whose session is still alive must not.
		if isWorkspaceAdminRole(session.Role) && m.isBootstrapAdmin(session.Username) {
			if session.Username != "" {
				ctx.SetUserValue(schemas.GatewayContextKeyUserName, session.Username)
			}
			return ""
		}
		return "User account not found. Contact your admin."
	}
	if !dbUser.IsApproved() {
		return "Your account is not active. Contact your admin."
	}
	if dbUser.ID != "" {
		ctx.SetUserValue(schemas.GatewayContextKeyUserID, dbUser.ID)
	}
	if session.Username != "" {
		ctx.SetUserValue(schemas.GatewayContextKeyUserName, session.Username)
	}

	// Admins may pick any VK / Auto from the playground — do not force-bind.
	if isWorkspaceAdminRole(session.Role) {
		ctx.SetUserValue(schemas.IsLocalAdminContextKey, true)
		return ""
	}

	// Double-lock: enforce user personal budget limit at the gateway level
	if dbUser.Budget > 0 {
		var currentUsage float64
		hasBudgetRow := false
		var budgetRow *tables.TableBudget
		if dbUser.BudgetID != nil && *dbUser.BudgetID != "" {
			if b, bErr := m.store.GetBudget(context.Background(), *dbUser.BudgetID); bErr == nil && b != nil {
				budgetRow = b
				currentUsage = b.CurrentUsage
				hasBudgetRow = true
			}
			if m.userGovernance != nil {
				if liveUsage, ok := m.userGovernance.GetBudgetUsage(context.Background(), *dbUser.BudgetID); ok {
					currentUsage = liveUsage
					hasBudgetRow = true
				}
			}
			// If the calendar-aligned monthly period already rolled over, don't falsely block during the <=10s ticker gap.
			if budgetRow != nil && tables.IsCalendarAlignableDuration(budgetRow.ResetDuration) &&
				tables.GetCalendarPeriodStart(budgetRow.ResetDuration, time.Now()).After(budgetRow.LastReset) {
				currentUsage = 0
			}
		}
		if hasBudgetRow && currentUsage >= dbUser.Budget {
			return fmt.Sprintf("Your personal budget is used up (%s of %s used). Requests are blocked until it resets or an admin raises it.", governance.FormatBudgetUSD(currentUsage), governance.FormatBudgetUSD(dbUser.Budget))
		}
	}

	allowedIDs, err := ResolveAllowedVirtualKeyIDsForUser(context.Background(), m.store, dbUser.ID)
	if err != nil {
		return "Failed to resolve assigned Virtual Key. Contact your admin."
	}
	existingVK := governance.ParseVirtualKeyFromFastHTTPRequest(ctx)
	payload, payloadInvalid := parseOptionalJSONBody(ctx)
	targetPrompt, targetVersion, targetErr := resolveInferencePromptTarget(ctx, m.store, payload)
	// Direct provider keys are validated against committed prompt configs (or the user's
	// accessible prompt configs for prompt-attached OCR/transcription helpers). Do not
	// auto-bind a Virtual Key alongside an authorized direct API key.
	if apiKeyIDHeader := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-api-key-id"))); apiKeyIDHeader != "" {
		if existingVK != nil && *existingVK != "" {
			return "Choose either an assigned Virtual Key or an assigned provider API key."
		}
		if string(ctx.Path()) == "/v1/mcp/tool/execute" {
			return "Direct provider API keys cannot execute MCP tools; select a Virtual Key."
		}
		if targetPrompt == nil {
			if targetErr != "" {
				return targetErr
			}
			if !isAttachmentAPIKeyHelperPath(string(ctx.Path())) {
				return "Select a prompt to use a direct provider API key."
			}
			if !memberCanUseDirectAPIKeyAcrossPrompts(context.Background(), m.store, dbUser, apiKeyIDHeader) {
				return "This provider API key is not assigned to any prompt you can access."
			}
		}
		return ""
	}
	promptVKScope, promptVKScopeConfigured := []string(nil), false
	if targetErr == "" && targetPrompt != nil {
		promptVKScope, promptVKScopeConfigured = promptVirtualKeyScopeForVersion(targetVersion)
	}
	if payloadInvalid && targetPrompt != nil {
		return "Invalid prompt request."
	}
	allowedValues := make(map[string]string, len(allowedIDs)) // value → id
	var firstValue string
	assignedKeys := 0
	var usable []*tables.TableVirtualKey
	for vkID := range allowedIDs {
		vk, gerr := m.store.GetVirtualKey(context.Background(), vkID)
		if errors.Is(gerr, configstore.ErrNotFound) {
			continue
		}
		assignedKeys++
		if gerr != nil || vk == nil || !vk.IsActiveValue() || vk.IsExpiredAt(time.Now().UTC()) {
			continue
		}
		val := strings.TrimSpace(vk.Value.GetValue())
		if val == "" || !strings.HasPrefix(strings.ToLower(val), governance.VirtualKeyPrefix) {
			continue
		}
		if promptVKScopeConfigured && !promptAllowsValue(promptVKScope, vk.ID) && !promptAllowsValue(promptVKScope, val) {
			continue
		}
		allowedValues[val] = vk.ID
		usable = append(usable, vk)
	}
	// Map iteration order is random; pick the default key deterministically (oldest first)
	// so the same member is always charged to the same VK → Team → Customer budget chain.
	sort.Slice(usable, func(i, j int) bool {
		if !usable[i].CreatedAt.Equal(usable[j].CreatedAt) {
			return usable[i].CreatedAt.Before(usable[j].CreatedAt)
		}
		return usable[i].ID < usable[j].ID
	})
	if len(usable) > 0 {
		firstValue = strings.TrimSpace(usable[0].Value.GetValue())
	}
	// No VK assigned (or every assigned VK was deleted): allow Prompt Repo only
	// for an explicitly committed direct API key. Strip client-supplied VKs.
	if assignedKeys == 0 {
		if existingVK != nil && *existingVK != "" {
			ctx.Request.Header.Del("Authorization")
			ctx.Request.Header.Del("x-uf-vk")
			ctx.Request.Header.Del("x-api-key")
		}
		return ""
	}
	if firstValue == "" {
		if promptVKScopeConfigured {
			return "No assigned Virtual Key is available for this prompt."
		}
		return "Assigned Virtual Key is inactive or invalid. Contact your admin."
	}

	if existingVK != nil && *existingVK != "" {
		if _, ok := allowedValues[*existingVK]; !ok {
			// Non-admin tried a foreign VK — replace with their assigned key.
			ctx.Request.Header.Set("Authorization", "Bearer "+firstValue)
			ctx.Request.Header.Del("x-uf-vk")
			ctx.Request.Header.Del("x-api-key")
		}
		return ""
	}

	// Auto / no VK header: force assigned Virtual Key so budget ticks on the right meter.
	ctx.Request.Header.Set("Authorization", "Bearer "+firstValue)
	return ""
}

func promptScopeStringList(params tables.ModelParams, key string) ([]string, bool) {
	raw, exists := params[key]
	if !exists {
		return nil, false
	}
	values := make([]string, 0)
	switch list := raw.(type) {
	case []string:
		values = append(values, list...)
	case []any:
		for _, item := range list {
			if value, ok := item.(string); ok {
				values = append(values, value)
			}
		}
	case string:
		values = strings.Split(list, ",")
	}
	clean := values[:0]
	for _, value := range values {
		if value = strings.TrimSpace(value); value != "" {
			clean = append(clean, value)
		}
	}
	return clean, true
}

func promptAllowsValue(values []string, value string) bool {
	if len(values) == 0 {
		return false
	}
	for _, candidate := range values {
		if candidate == "*" || strings.EqualFold(candidate, value) {
			return true
		}
	}
	return false
}

func promptAllowsModel(values []string, provider, model string) bool {
	provider = strings.TrimSpace(provider)
	model = strings.TrimSpace(model)
	if promptAllowsValue(values, model) || promptAllowsValue(values, provider+"/"+model) {
		return true
	}
	for _, scope := range values {
		scope = strings.TrimSpace(scope)
		separator := strings.IndexByte(scope, '/')
		if separator < 0 {
			continue
		}
		scopeProvider, scopeModel := strings.TrimSpace(scope[:separator]), strings.TrimSpace(scope[separator+1:])
		if (scopeProvider == "*" || strings.EqualFold(scopeProvider, provider)) && (scopeModel == "*" || strings.EqualFold(scopeModel, model)) {
			return true
		}
	}
	return false
}

func promptAllowsMCPTool(values []string, tool string) bool {
	if promptAllowsValue(values, tool) {
		return true
	}
	for _, value := range values {
		if prefix, wildcard := strings.CutSuffix(strings.TrimSpace(value), "*"); wildcard && strings.HasPrefix(tool, prefix) {
			return true
		}
	}
	return false
}

func promptVirtualKeyScopeForVersion(version *tables.TablePromptVersion) ([]string, bool) {
	if version == nil {
		return nil, false
	}
	if values, configured := promptScopeStringList(version.ModelParams, "prompt_allowed_virtual_keys"); configured {
		return values, true
	}
	if raw, ok := version.ModelParams["virtual_key_id"].(string); ok {
		raw = strings.TrimSpace(raw)
		if raw != "" && raw != "__auto__" && raw != "__none__" {
			return []string{raw}, true
		}
	}
	return nil, false
}

func promptVirtualKeyScope(prompt *tables.TablePrompt) ([]string, bool) {
	if prompt == nil {
		return nil, false
	}
	return promptVirtualKeyScopeForVersion(prompt.LatestVersion)
}

func promptAllowsDirectAPIKey(version *tables.TablePromptVersion, apiKeyID string) bool {
	if version == nil || strings.TrimSpace(apiKeyID) == "" {
		return false
	}
	params := version.ModelParams
	if params == nil {
		return false
	}
	if list, configured := promptScopeStringList(params, "prompt_allowed_api_keys"); configured {
		return promptAllowsValue(list, apiKeyID)
	}
	if legacy, ok := params["api_key_id"].(string); ok {
		legacy = strings.TrimSpace(legacy)
		if legacy != "" && legacy != "__auto__" && legacy != "__none__" {
			return strings.EqualFold(legacy, apiKeyID)
		}
	}
	return false
}

func isAttachmentAPIKeyHelperPath(path string) bool {
	return strings.HasSuffix(path, "/ocr") || strings.HasSuffix(path, "/audio/transcriptions")
}

func memberCanUseDirectAPIKeyAcrossPrompts(ctx context.Context, store configstore.ConfigStore, dbUser *tables.TableUser, apiKeyID string) bool {
	if store == nil || dbUser == nil || strings.TrimSpace(apiKeyID) == "" {
		return false
	}
	prompts, err := store.GetPrompts(ctx, nil)
	if err != nil {
		return false
	}
	for i := range prompts {
		p := &prompts[i]
		if !userCanAccessPrompt(ctx, store, dbUser, p) {
			continue
		}
		if promptAllowsDirectAPIKey(p.LatestVersion, apiKeyID) {
			return true
		}
		if versions, vErr := store.GetPromptVersions(ctx, p.ID); vErr == nil {
			for vi := range versions {
				if promptAllowsDirectAPIKey(&versions[vi], apiKeyID) {
					return true
				}
			}
		}
	}
	return false
}

func parseOptionalJSONBody(ctx *fasthttp.RequestCtx) (map[string]any, bool) {
	if ctx == nil {
		return nil, false
	}
	body := ctx.PostBody()
	trimmed := bytes.TrimSpace(body)
	if len(trimmed) == 0 {
		return nil, false
	}
	contentType := strings.ToLower(string(ctx.Request.Header.ContentType()))
	if !strings.Contains(contentType, "application/json") && trimmed[0] != '{' {
		return nil, false
	}
	var payload map[string]any
	if err := json.Unmarshal(body, &payload); err != nil {
		return nil, true
	}
	return payload, false
}

func parsePositivePromptVersion(raw any) (int, bool) {
	if raw == nil {
		return 0, true
	}
	if v, ok := schemas.SafeExtractInt(raw); ok {
		return v, v >= 0
	}
	if s, ok := raw.(string); ok {
		s = strings.TrimSpace(s)
		if s == "" {
			return 0, true
		}
		n, err := strconv.Atoi(s)
		if err != nil || n < 0 {
			return 0, false
		}
		return n, true
	}
	return 0, false
}

// resolveInferencePromptTarget mirrors plugins/prompts's deploymentAwareResolver so member
// inference enforcement evaluates the exact prompt & version that PreLLMHook will apply
// (whether referenced via headers or JSON body extra params, or via deployment environment).
func resolveInferencePromptTarget(ctx *fasthttp.RequestCtx, store configstore.ConfigStore, payload map[string]any) (*tables.TablePrompt, *tables.TablePromptVersion, string) {
	if ctx == nil || store == nil {
		return nil, nil, ""
	}
	promptID := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-prompt-id")))
	if promptID == "" && payload != nil {
		if rawID, ok := payload["prompt_id"].(string); ok {
			promptID = strings.TrimSpace(rawID)
		}
	}
	versionNumber := 0
	if rawVer := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-prompt-version"))); rawVer != "" {
		v, err := strconv.Atoi(rawVer)
		if err != nil || v < 0 {
			return nil, nil, "Invalid prompt version."
		}
		versionNumber = v
	} else if payload != nil {
		if v, ok := parsePositivePromptVersion(payload["prompt_version"]); !ok {
			return nil, nil, "Invalid prompt version."
		} else {
			versionNumber = v
		}
	}

	env := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-prompt-environment")))
	if env == "" && promptID != "" {
		env = strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-dim-environment")))
	}
	if env != "" && (promptID == "" || versionNumber == 0) {
		if ws, ok := configstore.AsWorkspaceStore(store); ok && ws != nil {
			rows, err := ws.ListPromptDeployments(context.Background(), promptID)
			if err != nil {
				return nil, nil, "Failed to resolve prompt deployment."
			}
			var best *tables.TablePromptDeployment
			for i := range rows {
				row := &rows[i]
				if !row.Enabled || row.PromptID == "" {
					continue
				}
				if promptID != "" && row.PromptID != promptID {
					continue
				}
				if !strings.EqualFold(strings.TrimSpace(row.Environment), env) {
					continue
				}
				if best == nil || row.UpdatedAt.After(best.UpdatedAt) {
					best = row
				}
			}
			if best != nil {
				promptID = best.PromptID
				if best.VersionNumber > 0 {
					versionNumber = best.VersionNumber
				}
			}
		}
	}

	if promptID == "" {
		return nil, nil, ""
	}
	prompt, err := store.GetPromptByID(context.Background(), promptID)
	if err != nil || prompt == nil {
		return nil, nil, "Prompt not found for this chat."
	}

	targetVersion := prompt.LatestVersion
	if versionNumber > 0 {
		versions, vErr := store.GetPromptVersions(context.Background(), prompt.ID)
		if vErr != nil {
			return nil, nil, "Failed to load prompt version."
		}
		var matched *tables.TablePromptVersion
		for i := range versions {
			if versions[i].VersionNumber == versionNumber {
				matched = &versions[i]
				break
			}
		}
		if matched == nil {
			return nil, nil, "Prompt version not found for this chat."
		}
		targetVersion = matched
	}
	return prompt, targetVersion, ""
}

// enforceCommittedPromptModelForMember applies the same prompt audience check as
// Prompt Repository reads, then restricts each request to the keys and models
// committed for that prompt. The key still enforces its own provider and MCP grants.
func (m *AuthMiddleware) enforceCommittedPromptModelForMember(ctx *fasthttp.RequestCtx) string {
	if m == nil || m.store == nil {
		return ""
	}
	token := string(ctx.Request.Header.Cookie("token"))
	if token == "" {
		if existing, ok := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string); ok {
			token = existing
		}
	}
	payload, payloadInvalid := parseOptionalJSONBody(ctx)
	prompt, targetVersion, promptErrMsg := resolveInferencePromptTarget(ctx, m.store, payload)
	requestedSkills := extractRequestedSkillRefs(ctx, payload)

	var session *tables.SessionsTable
	if token != "" {
		var sErr error
		session, sErr = m.store.GetSession(context.Background(), token)
		if sErr != nil || session == nil || session.ExpiresAt.Before(time.Now()) {
			session = nil
		}
	}
	if session == nil {
		// Even without a dashboard session (e.g. external VK API callers), enforce
		// prompt_allowed_skills whenever the request selects a prompt with skill restrictions.
		if promptErrMsg == "" && prompt != nil && targetVersion != nil && len(requestedSkills) > 0 {
			params := targetVersion.ModelParams
			if params == nil {
				params = tables.ModelParams{}
			}
			allowedSkills, configured := promptSkillScopeForParams(params)
			if configured {
				for _, skillRef := range requestedSkills {
					if !promptAllowsSkillRef(context.Background(), m.store, allowedSkills, skillRef) {
						return "This skill is not assigned to this prompt."
					}
				}
			}
		}
		return ""
	}
	if isWorkspaceAdminRole(session.Role) {
		return ""
	}
	if promptErrMsg != "" {
		return promptErrMsg
	}
	if prompt == nil {
		if len(requestedSkills) > 0 && !callerHasAnyPermission(ctx, m.store, [2]string{"SkillsRepository", "View"}) {
			return "Select an authorized prompt to use this skill."
		}
		return ""
	}
	if payloadInvalid {
		return "Invalid prompt request."
	}
	dbUser, err := m.store.GetUserByUsername(context.Background(), session.Username)
	if err != nil || dbUser == nil {
		return "User account not found. Contact your admin."
	}
	if !userCanAccessPrompt(context.Background(), m.store, dbUser, prompt) {
		return "You do not have access to this prompt."
	}
	if targetVersion == nil {
		return "This prompt has no committed configuration. Contact your admin."
	}
	params := targetVersion.ModelParams
	if params == nil {
		params = tables.ModelParams{}
	}
	apiKeyID := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-api-key-id")))
	directKeyProvider := ""
	vkValue := governance.ParseVirtualKeyFromFastHTTPRequest(ctx)
	if apiKeyID != "" && vkValue != nil && *vkValue != "" {
		return "Choose either an assigned Virtual Key or an assigned provider API key."
	}
	if apiKeyID != "" {
		if !promptAllowsDirectAPIKey(targetVersion, apiKeyID) {
			return "This provider API key is not assigned to this prompt."
		}
		keys, keyErr := m.store.GetKeysByIDs(context.Background(), []string{apiKeyID})
		if keyErr != nil || len(keys) != 1 || (keys[0].Enabled != nil && !*keys[0].Enabled) {
			return "The assigned provider API key is unavailable. Contact your admin."
		}
		directKeyProvider = strings.TrimSpace(keys[0].Provider)
	}
	virtualKeyAllowlist, vkScopeConfigured := promptVirtualKeyScopeForVersion(targetVersion)
	if vkValue != nil && *vkValue != "" {
		vk, vkErr := m.store.GetVirtualKeyByValue(context.Background(), *vkValue)
		if vkErr != nil || vk == nil {
			return "Assigned Virtual Key is invalid. Contact your admin."
		}
		if vkScopeConfigured && !promptAllowsValue(virtualKeyAllowlist, vk.ID) && !promptAllowsValue(virtualKeyAllowlist, *vkValue) {
			return "This Virtual Key is not assigned to this prompt."
		}
		allowedIDs, resolveErr := ResolveAllowedVirtualKeyIDsForUser(context.Background(), m.store, dbUser.ID)
		if resolveErr != nil || !allowedIDs[vk.ID] {
			return "This Virtual Key is not assigned to your account."
		}
	} else if apiKeyID == "" {
		return "Select an assigned Virtual Key or provider API key."
	}

	requested := ""
	if payload != nil {
		requested, _ = payload["model"].(string)
	}
	requested = strings.TrimSpace(requested)
	if requested == "" {
		requestedProvider := strings.TrimSpace(targetVersion.Provider)
		requestedModel := strings.TrimSpace(targetVersion.Model)
		if requestedProvider == "" || requestedModel == "" {
			return "Select a model for this prompt."
		}
		requested = requestedProvider + "/" + requestedModel
		if payload != nil {
			payload["model"] = requested
			rewritten, err := json.Marshal(payload)
			if err != nil {
				return "Failed to lock prompt model."
			}
			ctx.Request.SetBody(rewritten)
			ctx.Request.Header.SetContentLength(len(rewritten))
		}
	}
	requestedProvider := strings.TrimSpace(targetVersion.Provider)
	requestedModel := requested
	if provider, model, found := strings.Cut(requested, "/"); found {
		requestedProvider = strings.TrimSpace(provider)
		requestedModel = strings.TrimSpace(model)
	}
	if directKeyProvider != "" && !strings.EqualFold(directKeyProvider, requestedProvider) {
		return "The selected provider does not match this API key."
	}
	if providers, configured := promptScopeStringList(params, "prompt_allowed_providers"); configured && !promptAllowsValue(providers, requestedProvider) {
		return "The selected provider is not allowed for this prompt."
	}
	if models, configured := promptScopeStringList(params, "prompt_allowed_models"); configured && !promptAllowsModel(models, requestedProvider, requestedModel) {
		return "The selected model is not allowed for this prompt."
	}
	if apiKeyID != "" && (vkValue == nil || *vkValue == "") {
		if string(ctx.Path()) == "/v1/mcp/tool/execute" {
			return "Direct provider API keys cannot execute MCP tools; select a Virtual Key."
		}
		// Direct provider keys have no per-VK MCP grants. Stamp explicit empty
		// filters (converted to []string{""} by ConvertToGatewayContext) so
		// global/non-VK MCP tools are never auto-injected on direct-key runs.
		ctx.Request.Header.Set("x-uf-mcp-include-clients", "")
		ctx.Request.Header.Set("x-uf-mcp-include-tools", "")
	} else if apiKeyID == "" {
		if allowedTools, configured := promptScopeStringList(params, "prompt_allowed_mcp_tools"); configured && !promptAllowsValue(allowedTools, "*") {
			header := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-mcp-include-tools")))
			hasIncludeToolsHeader := false
			ctx.Request.Header.VisitAll(func(name, _ []byte) {
				if strings.EqualFold(string(name), "x-uf-mcp-include-tools") {
					hasIncludeToolsHeader = true
				}
			})
			if !hasIncludeToolsHeader {
				ctx.Request.Header.Set("x-uf-mcp-include-tools", strings.Join(allowedTools, ","))
			} else if header != "" {
				requestedTools := splitNonEmpty(header, ",")
				filtered := make([]string, 0, len(requestedTools))
				for _, requestedTool := range requestedTools {
					switch {
					case requestedTool == "*":
						filtered = append(filtered, allowedTools...)
					case strings.HasSuffix(requestedTool, "-*"):
						prefix := strings.TrimSuffix(requestedTool, "*")
						for _, allowedTool := range allowedTools {
							if strings.HasPrefix(allowedTool, prefix) {
								filtered = append(filtered, allowedTool)
							}
						}
					default:
						if !promptAllowsMCPTool(allowedTools, requestedTool) {
							return "An MCP tool is not assigned to this prompt."
						}
						filtered = append(filtered, requestedTool)
					}
				}
				ctx.Request.Header.Set("x-uf-mcp-include-tools", strings.Join(filtered, ","))
			}
		}
	}
	if len(requestedSkills) > 0 {
		allowedSkills, configured := promptSkillScopeForParams(params)
		if !configured {
			return "This skill is not assigned to this prompt."
		}
		for _, skillRef := range requestedSkills {
			if !promptAllowsSkillRef(context.Background(), m.store, allowedSkills, skillRef) {
				return "This skill is not assigned to this prompt."
			}
		}
	}
	return ""
}

func extractRequestedSkillRefs(ctx *fasthttp.RequestCtx, payload map[string]any) []string {
	var refs []string
	addRef := func(raw string) {
		for _, part := range strings.Split(raw, ",") {
			if trimmed := strings.TrimSpace(part); trimmed != "" && !slices.Contains(refs, trimmed) {
				refs = append(refs, trimmed)
			}
		}
	}
	if headerVal := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-skill-id"))); headerVal != "" {
		addRef(headerVal)
	}
	collectFromMap := func(m map[string]any) {
		if m == nil {
			return
		}
		for _, key := range []string{"skill_id", "skill", "skills"} {
			val, ok := m[key]
			if !ok || val == nil {
				continue
			}
			switch v := val.(type) {
			case string:
				addRef(v)
			case []any:
				for _, item := range v {
					if s, ok := item.(string); ok {
						addRef(s)
					}
				}
			case []string:
				for _, s := range v {
					addRef(s)
				}
			}
		}
	}
	if payload != nil {
		collectFromMap(payload)
		if extra, ok := payload["extra_params"].(map[string]any); ok {
			collectFromMap(extra)
		}
	}
	return refs
}

func promptSkillScopeForParams(params tables.ModelParams) ([]string, bool) {
	allowedSkills, configured := promptScopeStringList(params, "prompt_allowed_skills")
	if !configured {
		if legacy, ok := params["skill_id"].(string); ok {
			legacy = strings.TrimSpace(legacy)
			if legacy != "" && legacy != "__auto__" && legacy != "__none__" {
				allowedSkills, configured = []string{legacy}, true
			}
		}
	}
	return allowedSkills, configured
}

func promptAllowsSkillRef(ctx context.Context, store configstore.ConfigStore, allowedSkills []string, skillRef string) bool {
	if promptAllowsValue(allowedSkills, skillRef) {
		return true
	}
	if store == nil {
		return false
	}
	if skill, err := store.GetSkillLean(ctx, skillRef); err == nil && skill != nil {
		if promptAllowsValue(allowedSkills, skill.ID) || promptAllowsValue(allowedSkills, skill.Name) {
			return true
		}
	}
	if skill, err := store.GetSkillByName(ctx, skillRef); err == nil && skill != nil {
		if promptAllowsValue(allowedSkills, skill.ID) || promptAllowsValue(allowedSkills, skill.Name) {
			return true
		}
	}
	return false
}

type sessionCheckResult int

const (
	sessionInvalid sessionCheckResult = iota
	// sessionForbidden: the session is valid but its role may not call this path.
	// Must map to 403, not 401 — the dashboard treats 401 as "logged out".
	sessionForbidden
	sessionOK
)

// validateSession checks if a session token is valid and user is actively approved
func validateSession(ctx *fasthttp.RequestCtx, store configstore.ConfigStore, token string) bool {
	return checkSession(ctx, store, token) == sessionOK
}

func checkSession(ctx *fasthttp.RequestCtx, store configstore.ConfigStore, token string) sessionCheckResult {
	cache := GetAuthCache()
	var session *tables.SessionsTable
	var dbUser *tables.TableUser
	var isBootstrapAdmin bool

	if cached, hit := cache.GetSession(token); hit && cached != nil {
		session = cached.Session
		dbUser = cached.User
		isBootstrapAdmin = cached.IsBootstrapAdmin
	} else {
		var err error
		session, err = store.GetSession(context.Background(), token)
		if err != nil || session == nil {
			return sessionInvalid
		}
		if session.ExpiresAt.Before(time.Now()) {
			return sessionInvalid
		}

		// Verify user account still exists and is approved (unless bootstrap admin)
		authConfig, _ := store.GetAuthConfig(context.Background())
		if authConfig != nil {
			adminName := strings.TrimSpace(authConfig.AdminUserName.GetValue())
			if adminName == "" {
				adminName = "admin"
			}
			isBootstrapAdmin = strings.EqualFold(strings.TrimSpace(session.Username), adminName)
		}
		if !isBootstrapAdmin {
			dbUser, err = store.GetUserByUsername(context.Background(), session.Username)
			if err != nil || dbUser == nil || !dbUser.IsApproved() {
				// Invalidate ghost session immediately (CWE-613)
				_ = store.DeleteSession(context.Background(), token)
				return sessionInvalid
			}
		}

		// Cache validated session for 60 seconds (sub-millisecond lookups)
		cache.SetSession(token, session, dbUser, isBootstrapAdmin, 60*time.Second)
	}

	// Non-admin: Prompt Repository + inference + read-only config needed for playground.
	if !isWorkspaceAdminRole(session.Role) {
		path := string(ctx.Path())
		isAllowed := strings.HasPrefix(path, "/v1/") ||
			// Built-in users always reach Prompt Repository (with or without a trailing path).
			path == "/api/prompt-repo" || strings.HasPrefix(path, "/api/prompt-repo/") ||
			path == "/api/session/is-auth-enabled" ||
			path == "/api/session/logout" ||
			path == "/api/session/login" ||
			path == "/api/session/change-temporary-password" ||
			path == "/api/session/ws-ticket" ||
			path == "/ws" ||
			(path == "/api/config" && string(ctx.Method()) == "GET") ||
			(path == "/api/version" && string(ctx.Method()) == "GET") ||
			(strings.HasPrefix(path, "/api/keys") && string(ctx.Method()) == "GET") ||
			(strings.HasPrefix(path, "/api/providers") && string(ctx.Method()) == "GET") ||
			(strings.HasPrefix(path, "/api/governance/virtual-keys") && string(ctx.Method()) == "GET") ||
			(strings.HasPrefix(path, "/api/governance/providers") && string(ctx.Method()) == "GET") ||
			(path == "/api/governance/model-configs" && string(ctx.Method()) == "GET") ||
			(strings.HasPrefix(path, "/api/governance/users") && string(ctx.Method()) == "GET") ||
			(strings.HasPrefix(path, "/api/models") && string(ctx.Method()) == "GET") ||
			(strings.HasPrefix(path, "/api/mcp/clients") && string(ctx.Method()) == "GET") ||
			(path == "/api/rbac/me/permissions" && string(ctx.Method()) == "GET")
		method := string(ctx.Method())
		isRead := method == "GET" || method == "HEAD" || method == "OPTIONS"
		// Built-in "user" (and other non-admin roles) may open Workspace Access sections the
		// admin granted. Reads use the broad path map; writes use SectionRequirementFor so
		// view-only grants cannot escalate into unmapped admin APIs.
		if !isAllowed && dbUser != nil {
			granted := effectiveAllowedSections(context.Background(), store, dbUser)
			// Match RBAC sessionSectionsAllow: empty user grants still keep Prompt Repository.
			if strings.TrimSpace(granted) == "" && strings.EqualFold(session.Role, "user") {
				granted = "prompt-repository"
			}
			if isRead && isSectionGrantedForPath(granted, path) {
				isAllowed = true
			}
			// Writes with a section mapping pass through so RBACMiddleware can enforce
			// View-only vs raised Edit/Delete (per-user rbac_permission_ids).
			if !isAllowed {
				if secs := rbac.SectionRequirementFor(method, path); len(secs) > 0 && rbac.SectionsAllow(granted, secs) {
					isAllowed = true
				}
			}
		}
		if !isAllowed && !customRoleMayReach(store, session.Role, method, path) {
			return sessionForbidden
		}
	}
	return sessionOK
}

// customRoleMayReach lets custom-role sessions through to RBAC-gated routes, where
// RBACMiddleware enforces the role's permissions. Writes that manage identity, roles
// or auth settings stay admin-only so a delegated permission cannot self-escalate.
// The built-in "user" role is locked to Prompt Repository + inference: its seeded
// read permissions exist for the playground, not for browsing workspace logs.
func customRoleMayReach(store configstore.ConfigStore, role, method, path string) bool {
	if !roleUsesRBACDelegation(role) {
		return false
	}
	if _, ok := configstore.AsWorkspaceStore(store); !ok {
		return false
	}
	return customRolePathDelegable(method, path)
}

func roleUsesRBACDelegation(role string) bool {
	role = strings.ToLower(strings.TrimSpace(role))
	return role != "" && role != "user" && !isWorkspaceAdminRole(role)
}

func customRolePathDelegable(method, path string) bool {
	if rbac.PathRequirementFor(method, path) == nil {
		return false
	}
	switch strings.ToUpper(method) {
	case fasthttp.MethodGet, fasthttp.MethodHead, fasthttp.MethodOptions:
		return true
	}
	for _, prefix := range []string{"/api/roles", "/api/permissions", "/api/rbac", "/api/users", "/api/session/users", "/api/config", "/api/scim"} {
		if strings.HasPrefix(path, prefix) {
			return false
		}
	}
	return true
}

// isInferenceWSEndpoint returns true for WebSocket endpoints that should use
// standard inference auth (Bearer/Basic/VK) rather than dashboard session tokens.
func isInferenceWSEndpoint(path string) bool {
	for strings.HasPrefix(path, "/openai/") {
		path = strings.TrimPrefix(path, "/openai")
	}

	switch path {
	case "/v1/responses",
		"/responses",
		"/v1/realtime",
		"/realtime":
		return true
	default:
		return false
	}
}

func buildRealtimeTransportPathSet() map[string]struct{} {
	paths := map[string]struct{}{}
	for _, path := range integrations.OpenAIRealtimePaths("") {
		paths[path] = struct{}{}
	}
	for _, path := range integrations.OpenAIRealtimePaths("/openai") {
		paths[path] = struct{}{}
	}
	for _, path := range integrations.OpenAIRealtimeWebRTCCallsPaths("") {
		paths[path] = struct{}{}
	}
	for _, path := range integrations.OpenAIRealtimeWebRTCCallsPaths("/openai") {
		paths[path] = struct{}{}
	}
	return paths
}

func isRealtimeTransportEndpoint(path string) bool {
	_, ok := realtimeTransportPaths[path]
	return ok
}

// AuthMiddleware is a middleware that handles authentication for the API.
type AuthMiddleware struct {
	store             configstore.ConfigStore
	whitelistedRoutes atomic.Pointer[[]string]
	authConfig        atomic.Pointer[configstore.AuthConfig]
	wsTicketStore     *WSTicketStore
	tempTokensService *temptoken.Service // optional; when nil, temp-token fallback is disabled
	tempTokensEnabled atomic.Bool
	userGovernance    UserGovernanceSyncer // optional; reads live in-memory user budget usage
}

// SetUserGovernance attaches live in-memory user governance lookup for inference checks.
func (m *AuthMiddleware) SetUserGovernance(syncer UserGovernanceSyncer) {
	if m != nil {
		m.userGovernance = syncer
	}
}

// InitAuthMiddleware initializes the auth middleware. The tempTokens service
// is optional and still gated by client config — when nil or disabled, the
// temp-token fallback path is skipped.
func InitAuthMiddleware(store configstore.ConfigStore, wsTicketStore *WSTicketStore, tempTokensService *temptoken.Service) (*AuthMiddleware, error) {
	if store == nil {
		return nil, fmt.Errorf("store is not present")
	}
	authConfig, err := store.GetAuthConfig(context.Background())
	if err != nil {
		return nil, fmt.Errorf("failed to get auth config from store: %v", err)
	}
	am := &AuthMiddleware{
		store:             store,
		authConfig:        atomic.Pointer[configstore.AuthConfig]{},
		wsTicketStore:     wsTicketStore,
		tempTokensService: tempTokensService,
	}

	am.authConfig.Store(authConfig)

	// Load whitelisted routes from client config
	clientConfig, err := store.GetClientConfig(context.Background())
	if err == nil && clientConfig != nil {
		am.whitelistedRoutes.Store(&clientConfig.WhitelistedRoutes)
		am.tempTokensEnabled.Store(clientConfig.MCPEnableTempTokenAuth)
	} else {
		emptyRoutes := []string{}
		am.whitelistedRoutes.Store(&emptyRoutes)
		am.tempTokensEnabled.Store(false)
	}

	return am, nil
}

func (m *AuthMiddleware) UpdateAuthConfig(authConfig *configstore.AuthConfig) {
	m.authConfig.Store(authConfig)
}

// UpdateWhitelistedRoutes updates the configured whitelisted routes that bypass auth middleware.
func (m *AuthMiddleware) UpdateWhitelistedRoutes(routes []string) {
	m.whitelistedRoutes.Store(&routes)
}

// UpdateTempTokenAuthEnabled updates whether scoped temp-token fallback auth is accepted.
func (m *AuthMiddleware) UpdateTempTokenAuthEnabled(enabled bool) {
	m.tempTokensEnabled.Store(enabled)
}

// tryTempTokenOrUnauthorized is the last-resort auth path: a request that
// failed every conventional credential check (no Authorization header, no
// valid cookie) is given one more chance to present an X-Gateway-Temp-Token
// header that authorizes the specific (method, path) being requested. On
// success the validated scope and resource_id are attached to ctx for
// handler-side defense-in-depth checks, and the next handler runs. On
// failure (no header, expired, route-mismatch, etc.) a 401 is written.
//
// Temp-token validation is intentionally *not* attempted when an
// Authorization header or session cookie is present — those paths have
// their own success/failure semantics and silently rescuing a bad password
// with a temp token would be surprising.
func (m *AuthMiddleware) tryTempTokenOrUnauthorized(ctx *fasthttp.RequestCtx, next fasthttp.RequestHandler) {
	m.tryTempTokenOr(ctx, next, fasthttp.StatusUnauthorized, "Unauthorized")
}

// tryTempTokenOr runs next when a valid scoped temp token is present, otherwise sends status/msg.
func (m *AuthMiddleware) tryTempTokenOr(ctx *fasthttp.RequestCtx, next fasthttp.RequestHandler, status int, msg string) {
	if m.tempTokensService != nil && m.tempTokensEnabled.Load() {
		token := string(ctx.Request.Header.Peek("X-Gateway-Temp-Token"))
		if strings.TrimSpace(token) == "" {
			token = string(ctx.Request.Header.Peek("X-Gateway-Temp-Token")) // legacy clients
		}
		if token != "" {
			validated, err := m.tempTokensService.Validate(ctx, token, string(ctx.Method()), string(ctx.Path()))
			if err == nil && validated != nil {
				ctx.SetUserValue(schemas.GatewayContextKeyTempTokenScope, validated.Scope)
				ctx.SetUserValue(schemas.GatewayContextKeyTempTokenResourceID, validated.ResourceID)
				next(ctx)
				return
			}
		}
	}
	SendError(ctx, status, msg)
}

// InferenceMiddleware is for inference requests (including MCP routes).
// It does not require dashboard auth, but when a session cookie is present it
// stamps user_id and, if the member has an assigned Virtual Key, auto-binds it
// so Prompt Repo usage hits the correct VK → Team → Customer budget chain.
// Members with a session but no assigned VK may still run via Auto / provider keys.
func (m *AuthMiddleware) InferenceMiddleware() schemas.GatewayHTTPMiddleware {
	return func(next fasthttp.RequestHandler) fasthttp.RequestHandler {
		return func(ctx *fasthttp.RequestCtx) {
			if errMsg := m.enrichInferenceFromDashboardSession(ctx); errMsg != "" {
				SendError(ctx, fasthttp.StatusForbidden, errMsg)
				return
			}
			if errMsg := m.enforceCommittedPromptModelForMember(ctx); errMsg != "" {
				SendError(ctx, fasthttp.StatusForbidden, errMsg)
				return
			}
			next(ctx)
		}
	}
}

// APIMiddleware is for API requests if authConfig is set, it will verify authentication based on the request type.
// Authentication methods:
//   - Bearer token: session validation via validateSession(). Used for dashboard calls.
//   - Cookie / WebSocket ticket: session validation for the dashboard UI.
//
// Basic auth (admin username/password) is intentionally rejected on dashboard
// API routes — it bypassed session revoke/logout and put long-lived credentials
// on every request. Inference uses virtual keys via InferenceMiddleware.
func (m *AuthMiddleware) APIMiddleware() schemas.GatewayHTTPMiddleware {
	systemWhitelistedRoutes := []string{
		"/api/session/is-auth-enabled",
		"/api/session/login",
		"/api/session/logout",
		"/api/session/register",
		"/api/session/register/verify",
		"/api/session/register/resend",
		"/api/session/register/set-password",
		"/api/session/forgot-password",
		"/api/session/verify-otp",
		"/api/session/reset-password",
		"/api/session/forgot-username",
		"/api/session/schedule-demo",
		"/api/session/teams",
		"/api/session/users/review",
		"/api/oauth/callback",
		"/health",
		"/login",
		"/favicon.ico",
		// SCIM OAuth callback/refresh/logout change stored IdP tokens: they need a dashboard
		// session (the callback page sends its cookie).
		"/api/scim/oauth/config",
		"/api/version",
	}
	whitelistedPrefixes := []string{
		"/assets/",
		// "/api/oauth/callback" is also in systemWhitelistedRoutes above as an
		// exact match — that's the only OAuth route that must be public (it's
		// hit by the browser after the upstream provider redirects back, with
		// no cookie context). DO NOT add a broad "/api/oauth" prefix here:
		// it would whitelist /api/oauth/per-user/* (auth-via-temp-token) and
		// /api/oauth/config/* (admin-only) and bypass the temp-token fallback
		// Skills serving endpoints are public — marketplace URLs cannot carry
		// credentials securely. Management endpoints under /api/skills (without
		// /serve/) remain authenticated.
		"/api/skills/serve/",
		// OAuth2 discovery endpoints (RFC 8414 AS metadata, RFC 9728 protected
		// resource metadata, RFC 7517 JWKS) must be reachable without auth so
		// clients can bootstrap the flow. Each handler still gates availability
		// behind discoveryEnabled() and serves 404 when OAuth mode is off.
		"/.well-known/",
	}
	return m.middleware(func(authConfig *configstore.AuthConfig, url string) bool {
		if slices.Contains(systemWhitelistedRoutes, url) ||
			slices.IndexFunc(whitelistedPrefixes, func(prefix string) bool {
				return strings.HasPrefix(url, prefix)
			}) != -1 {
			return true
		}
		// Check user-configured whitelisted routes
		if configuredRoutes := m.whitelistedRoutes.Load(); configuredRoutes != nil {
			if slices.Contains(*configuredRoutes, url) || slices.IndexFunc(*configuredRoutes, func(route string) bool {
				if before, ok := strings.CutSuffix(route, "*"); ok {
					return strings.HasPrefix(url, before)
				}
				return false
			}) != -1 {
				return true
			}
		}
		return false
	})
}

// isPublicBrowserAIRoute only allows the public PAC endpoints. Guard agent
// requests and administrative routes require a valid Guard key or session.
// Policy GETs (targets/rules/controls/fleet) are NOT public — Guard key or session required.
func isPublicBrowserAIRoute(method, path string) bool {
	method = strings.ToUpper(strings.TrimSpace(method))
	switch path {
	case "/api/browser-ai/proxy.pac", "/api/browser-ai/pac":
		return method == fasthttp.MethodGet
	default:
		return false
	}
}

// isGuardKeyBrowserAIRoute is reachable with a valid X-Gateway-Guard-Key (or session auth).
func isGuardKeyBrowserAIRoute(method, path string) bool {
	method = strings.ToUpper(strings.TrimSpace(method))
	switch path {
	case "/api/browser-ai/intercept", "/api/browser-ai/intercept-file",
		"/api/browser-ai/session/authorize", "/authorize_ai_session",
		"/api/browser-ai/search-logs",
		"/api/browser-ai/agents/heartbeat",
		"/api/browser-ai/agents/wait-command",
		"/api/browser-ai/agents/uninstall-verify",
		"/api/browser-ai/agents/uninstall",
		"/api/browser-ai/agents/uninstall-ack",
		"/api/browser-ai/agents/uninstall-status",
		"/api/browser-ai/agents/report-tamper":
		return method == fasthttp.MethodPost
	case "/api/browser-ai/targets",
		"/api/browser-ai/rules",
		"/api/browser-ai/controls",
		"/api/browser-ai/fleet-config":
		return method == fasthttp.MethodGet
	// Guard auto-update + admin Setup download: Guard secret OR dashboard session.
	case "/api/browser-ai/setup/download.zip",
		"/api/browser-ai/setup/download-windows.zip",
		"/api/browser-ai/setup/download-mac.zip",
		"/api/browser-ai/setup/download-extension.zip",
		"/api/browser-ai/setup/yp-raksha.crx",
		"/api/browser-ai/setup/YP_Raksha_Setup.exe",
		"/api/browser-ai/setup/YP_Raksha.exe",
		"/api/browser-ai/setup/Gateway_Guard_Setup.exe",
		"/api/browser-ai/setup/Raksha_Guard_Setup.exe":
		return method == fasthttp.MethodGet || method == fasthttp.MethodHead
	case "/api/browser-ai/setup/proxy-bundle.json",
		"/api/browser-ai/setup/proxy-bundle.zip":
		return method == fasthttp.MethodGet
	default:
		return false
	}
}

// middleware is the core authentication middleware that checks if the request should be authenticated or not.
func (m *AuthMiddleware) middleware(shouldSkip func(*configstore.AuthConfig, string) bool) schemas.GatewayHTTPMiddleware {
	return func(next fasthttp.RequestHandler) fasthttp.RequestHandler {
		return func(ctx *fasthttp.RequestCtx) {
			url := string(ctx.Path())
			method := string(ctx.Method())
			guardKeyRoute := isGuardKeyBrowserAIRoute(method, url)
			// We will first check if its API key auth
			// If yes; we will skip this middleware
			if isAPIKeyAuth, ok := ctx.UserValue(schemas.IsAPIKeyAuthContextKey).(bool); ok && isAPIKeyAuth && !guardKeyRoute {
				next(ctx)
				return
			}
			authConfig := m.authConfig.Load()
			if guardKeyRoute {
				secret := configuredGuardSecret()
				clientIP := clientIPAddress(ctx)
				isLoopback := clientIP == "127.0.0.1" || clientIP == "::1" || strings.HasPrefix(clientIP, "127.")
				if (secret != "" && guardSecretMatches(extractGuardKey(ctx), secret)) || (isLoopback && (url == "/api/browser-ai/intercept" || url == "/api/browser-ai/intercept-file")) {
					if isGuardSyncRateLimited(clientIP) {
						SendError(ctx, fasthttp.StatusTooManyRequests, "Too many requests: Browser AI rate limit exceeded. Please wait a minute.")
						return
					}
					next(ctx)
					return
				}
				// Guard requests fail closed when general session auth is disabled.
				if authConfig == nil || !authConfig.IsEnabled {
					if secret == "" {
						SendError(ctx, fasthttp.StatusServiceUnavailable, "Guard authentication is not configured")
					} else {
						SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
					}
					return
				}
			}
			// Public routes (login, register, health, branding, …) must pass even when
			// auth config is missing or disabled. The previous order returned
			// Unauthorized before the whitelist, which made Sign In impossible from
			// any non-loopback client whenever in-memory authConfig was nil/false.
			if url == "/api/branding" || url == "/api/system/branding" || (!guardKeyRoute && shouldSkip(authConfig, url)) || isPublicBrowserAIRoute(method, url) {
				next(ctx)
				return
			}
			if authConfig == nil || !authConfig.IsEnabled {
				if !allowOpenAuthWhenDisabled(ctx) {
					SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
					return
				}
				ctx.SetUserValue(schemas.GatewayContextKeySessionToken, "")
				// Mark as local admin so downstream RBAC bypasses cleanly when
				// auth is fully disabled on loopback / ALLOW_OPEN_AUTH bootstrap.
				ctx.SetUserValue(schemas.IsLocalAdminContextKey, true)
				next(ctx)
				return
			}
			// Missing/invalid Guard key falls through to normal session auth.
			if isRealtimeTransportEndpoint(url) {
				next(ctx)
				return
			}
			// If inference is disabled, we skip authorization
			// Get the authorization header
			authorization := string(ctx.Request.Header.Peek("Authorization"))
			if authorization == "" {
				if string(ctx.Request.Header.Peek("Upgrade")) == "websocket" {
					path := string(ctx.Path())
					if isInferenceWSEndpoint(path) {
						// Inference WS endpoints (/v1/responses, /v1/realtime) use the same
						// auth as HTTP inference: Bearer/Basic headers or governance VK validation.
						// If no Authorization header, fall through to return 401 below
						// (or the shouldSkip check above already passed them through).
					} else {
						// Prefer short-lived ticket-based auth (from POST /api/session/ws-ticket)
						ticket := string(ctx.Request.URI().QueryArgs().Peek("ticket"))
						if ticket != "" && m.wsTicketStore != nil {
							sessionToken := m.wsTicketStore.Consume(ticket)
							if sessionToken != "" && validateSession(ctx, m.store, sessionToken) {
								ctx.SetUserValue(schemas.GatewayContextKeySessionToken, sessionToken)
								markLocalAdminIfSessionAdmin(ctx, m.store, sessionToken)
								next(ctx)
								return
							}
							SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
							return
						}
						// Cookie-based WS auth only (legacy ?token= query auth removed — token leak risk).
						cookieToken := string(ctx.Request.Header.Cookie("token"))
						if cookieToken != "" && validateSession(ctx, m.store, cookieToken) {
							ctx.SetUserValue(schemas.GatewayContextKeySessionToken, cookieToken)
							markLocalAdminIfSessionAdmin(ctx, m.store, cookieToken)
							next(ctx)
							return
						}
						SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
						return
					}
				}
				// Cookie-based auth fallback: if no Authorization header, check for the HTTPOnly session cookie.
				// This supports the dashboard which relies on cookies instead of localStorage tokens.
				cookieToken := string(ctx.Request.Header.Cookie("token"))
				if cookieToken != "" {
					switch checkSession(ctx, m.store, cookieToken) {
					case sessionOK:
						ctx.SetUserValue(schemas.GatewayContextKeySessionToken, cookieToken)
						markLocalAdminIfSessionAdmin(ctx, m.store, cookieToken)
						next(ctx)
						return
					case sessionForbidden:
						// A non-admin browser on the MCP per-user OAuth page carries a scoped temp token.
						m.tryTempTokenOr(ctx, next, fasthttp.StatusForbidden, "Forbidden: your role does not have access to this resource")
						return
					}
				}
				// Last-resort: a scoped temp token (e.g. for the MCP per-user
				// OAuth auth page accessed by a non-admin browser) can rescue
				// this request when it targets a route the token authorizes.
				m.tryTempTokenOrUnauthorized(ctx, next)
				return
			}
			// Split the authorization header into the scheme and the token
			scheme, token, ok := strings.Cut(authorization, " ")
			if !ok {
				SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
				return
			}
			// Checking basic auth — rejected on dashboard API routes.
			// Admin username/password must not authenticate /api/* (no session
			// revoke/logout). Use cookie/Bearer session instead. Inference uses VK.
			if scheme == "Basic" {
				SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
				return
			}
			// Checking bearer auth for dashboard calls — session tokens only.
			// Password-as-Bearer (base64 user:pass) is intentionally removed: it
			// bypassed session revoke/logout and put credentials on every request.
			if scheme == "Bearer" {
				switch checkSession(ctx, m.store, token) {
				case sessionInvalid:
					SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
					return
				case sessionForbidden:
					SendError(ctx, fasthttp.StatusForbidden, "Forbidden: your role does not have access to this resource")
					return
				}
				ctx.SetUserValue(schemas.GatewayContextKeySessionToken, token)
				markLocalAdminIfSessionAdmin(ctx, m.store, token)
				next(ctx)
				return
			}
			SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
		}
	}
}

// TracingMiddleware creates distributed traces for requests and forwards completed traces
// to observability plugins after the response has been written.
//
// The middleware:
// 1. Extracts parent trace ID from incoming W3C traceparent header (if present)
// 2. Creates a new trace in the store (only the lightweight trace ID is stored in context)
// 3. Calls the next handler to process the request
// 4. After response is written, asynchronously completes the trace and forwards it to observability plugins
//
// This middleware should be placed early in the middleware chain to capture the full request lifecycle.
type TracingMiddleware struct {
	tracer atomic.Pointer[tracing.Tracer]
}

// collectDimensionHeaders gathers x-uf-dim-* request headers into a map keyed by
// the bare dimension name. TracingMiddleware runs before ConvertToGatewayContext,
// so it reads the headers directly rather than GatewayContextKeyDimensions.
func collectDimensionHeaders(ctx *fasthttp.RequestCtx) map[string]string {
	if ctx == nil {
		return nil
	}
	var dims map[string]string
	ctx.Request.Header.All()(func(key, value []byte) bool {
		keyStr := strings.ToLower(string(key))
		if labelName, ok := strings.CutPrefix(keyStr, "x-uf-dim-"); ok && labelName != "" {
			if dims == nil {
				dims = make(map[string]string)
			}
			dims[labelName] = string(value)
		}
		return true
	})
	return dims
}

// NewTracingMiddleware creates a new tracing middleware
func NewTracingMiddleware(tracer *tracing.Tracer) *TracingMiddleware {
	tm := &TracingMiddleware{
		tracer: atomic.Pointer[tracing.Tracer]{},
	}
	tm.tracer.Store(tracer)
	return tm
}

// SetObservabilityPlugins sets the observability plugins for the tracing middleware
func (m *TracingMiddleware) SetObservabilityPlugins(obsPlugins []schemas.ObservabilityPlugin) {
	if tracer := m.tracer.Load(); tracer != nil {
		tracer.SetObservabilityPlugins(obsPlugins)
	}
}

// SetTracer sets the tracer for the tracing middleware
func (m *TracingMiddleware) SetTracer(tracer *tracing.Tracer) {
	m.tracer.Store(tracer)
}

// Middleware returns the middleware function that creates distributed traces for requests and forwards completed traces
func (m *TracingMiddleware) Middleware() schemas.GatewayHTTPMiddleware {
	return func(next fasthttp.RequestHandler) fasthttp.RequestHandler {
		return func(ctx *fasthttp.RequestCtx) {
			// Pin the tracer for the lifetime of this request so that a concurrent
			// SetTracer() swap cannot split a trace across two instances.
			tracer := m.tracer.Load()
			if tracer == nil {
				next(ctx)
				return
			}
			requestID := string(ctx.Request.Header.Peek("x-request-id"))
			if requestID == "" {
				requestID = uuid.New().String()
				// Injecting this back to be picked up by the next middleware
				ctx.Request.Header.Set("x-request-id", requestID)
			}
			// Extract trace ID from W3C traceparent header (if present)
			// This is the 32-char trace ID that links all spans in a distributed trace
			inheritedTraceID := tracing.ExtractParentID(&ctx.Request.Header)
			// Create trace in store - only ID returned (trace data stays in store)
			traceID := tracer.CreateTrace(inheritedTraceID, requestID)
			// Store dimensions and session ID at the trace level (not as span
			// attributes) so connectors like BigQuery can export them without
			// changing the OTEL/Datadog span payloads.
			dimensions := collectDimensionHeaders(ctx)
			if len(dimensions) > 0 {
				// Hand the trace its own copy — connectors read the attribute
				// asynchronously and must never observe later mutations.
				tracer.SetTraceAttribute(traceID, schemas.TraceAttrDimensions, maps.Clone(dimensions))
			}
			if sessionID := strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-session-id"))); sessionID != "" {
				tracer.SetTraceAttribute(traceID, schemas.TraceAttrSessionID, sessionID)
			}
			// Only trace ID goes into context (lightweight, no bloat)
			ctx.SetUserValue(schemas.GatewayContextKeyTraceID, traceID)
			// Extract parent span ID from W3C traceparent header (if present)
			// This is the 16-char span ID from the upstream service that should be
			// set as the ParentID of our root span for proper trace linking in Datadog/etc.
			parentSpanID := tracing.ExtractTraceParentSpanID(&ctx.Request.Header)
			if parentSpanID != "" {
				ctx.SetUserValue(schemas.GatewayContextKeyParentSpanID, parentSpanID)
			}
			// Store a trace completion callback for streaming handlers to use.
			// Accepts transport plugin logs as a parameter so it never reads from
			// ctx.UserValue — ctx may be recycled by the time this runs in a goroutine.
			ctx.SetUserValue(schemas.GatewayContextKeyTraceCompleter, func(transportLogs []schemas.PluginLogEntry) {
				if len(transportLogs) > 0 {
					tracer.AttachPluginLogs(traceID, transportLogs)
				}
				// End the root HTTP span now that the stream has fully drained, so its
				// latency covers the entire streamed response. For deferred (streaming)
				// requests the TracingMiddleware defer below intentionally leaves the root
				// span open; ending it here keeps the parent from closing before its child
				// llm.call span (which is ended by completeDeferredSpan on the final chunk).
				// Status is always Ok: deferral is only set after the stream was set up with
				// HTTP 200, and mid-stream failures surface as SSE error frames / on the
				// llm.call span, not as an HTTP error on the root.
				if rootHandle := tracer.GetSpanHandleByID(traceID, nil); rootHandle != nil {
					tracer.EndSpan(rootHandle, schemas.SpanStatusOk, "")
				}
				tracer.CompleteAndFlushTrace(traceID)
				// Guaranteed end-of-stream backstop: force-reap the stream accumulator
				// now that the stream has fully drained and the trace is flushed. This
				// covers streams that ended without a clean terminal chunk (client abort,
				// broken SSE write, or a multi-plugin refcount imbalance), which would
				// otherwise leak their accumulated (deep-copied) chunks until the TTL
				// sweep. Safe after CompleteAndFlushTrace: span completion reads the
				// separately stored accumulated response, not the live accumulator.
				tracer.ForceCleanupStreamAccumulator(traceID)
			})
			// Create root span for the HTTP request
			spanCtx, rootSpan := tracer.StartSpan(ctx, string(ctx.RequestURI()), schemas.SpanKindHTTPRequest)
			if rootSpan != nil {
				for name, value := range dimensions {
					// "path" and "method" stay reserved for the standard http.* attributes.
					if name != "path" && name != "method" {
						tracer.SetAttribute(rootSpan, name, value)
					}
				}
				tracer.SetAttribute(rootSpan, "http.method", string(ctx.Method()))
				tracer.SetAttribute(rootSpan, "http.url", string(ctx.RequestURI()))
				tracer.SetAttribute(rootSpan, "http.user_agent", string(ctx.Request.Header.UserAgent()))
				// Set root span ID in context for child span creation
				if spanID, ok := spanCtx.Value(schemas.GatewayContextKeySpanID).(string); ok {
					ctx.SetUserValue(schemas.GatewayContextKeySpanID, spanID)
				}
			}
			// Capture request headers onto the trace when a connector has opted in.
			// Gated so there is no overhead when no observability plugin wants headers.
			if tracer.ShouldCaptureRequestHeaders() {
				headers := make(map[string]string)
				ctx.Request.Header.All()(func(key, value []byte) bool {
					headers[strings.ToLower(string(key))] = string(value)
					return true
				})
				tracer.SetTraceRequestHeaders(traceID, headers)
			}
			defer func() {
				deferred, _ := ctx.UserValue(schemas.GatewayContextKeyDeferTraceCompletion).(bool)
				// Record response status on the root span
				if rootSpan != nil {
					tracer.SetAttribute(rootSpan, "http.status_code", ctx.Response.StatusCode())
					// For deferred (streaming) requests, the trace completer ends the root
					// span after the stream fully drains, so its latency reflects the whole
					// streamed response. Ending it here (at handler return) would close the
					// parent before the deferred llm.call span finishes, making the child
					// span appear longer than its parent in trace viewers.
					if !deferred {
						if ctx.Response.StatusCode() >= 400 {
							tracer.EndSpan(rootSpan, schemas.SpanStatusError, fmt.Sprintf("HTTP %d", ctx.Response.StatusCode()))
						} else {
							tracer.EndSpan(rootSpan, schemas.SpanStatusOk, "")
						}
					}
				}
				// Check if trace completion is deferred (for streaming requests)
				// If deferred, the streaming handler will complete the trace (and end the
				// root span via the trace completer) after the stream ends.
				if deferred {
					return
				}
				// Attach transport plugin logs to trace before completion
				if transportLogs, ok := ctx.UserValue(schemas.GatewayContextKeyTransportPluginLogs).([]schemas.PluginLogEntry); ok && len(transportLogs) > 0 {
					tracer.AttachPluginLogs(traceID, transportLogs)
				}
				// After response written - async flush
				tracer.CompleteAndFlushTrace(traceID)
			}()

			next(ctx)
		}
	}
}

// GetTracer returns the tracer instance for use by streaming handlers
func (m *TracingMiddleware) GetTracer() *tracing.Tracer {
	return m.tracer.Load()
}

// GetObservabilityPlugins filters and returns only observability plugins from a list of plugins.
// Uses Go type assertion to identify plugins implementing the ObservabilityPlugin interface.
func GetObservabilityPlugins(plugins []schemas.BasePlugin) []schemas.ObservabilityPlugin {
	if len(plugins) == 0 {
		return nil
	}

	obsPlugins := make([]schemas.ObservabilityPlugin, 0)
	for _, plugin := range plugins {
		if obsPlugin, ok := plugin.(schemas.ObservabilityPlugin); ok {
			obsPlugins = append(obsPlugins, obsPlugin)
		}
	}

	return obsPlugins
}
