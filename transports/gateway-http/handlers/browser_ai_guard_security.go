package handlers

import (
	"bytes"
	"crypto/subtle"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/valyala/fasthttp"
)

// In-memory token-bucket rate limiter for Browser AI endpoints
// to protect against DDoS, automated prompt flooding, and wallet drainage.
const (
	browserAIRateLimitWindow  = 1 * time.Minute
	browserAIMaxRequestsPerIP = 120 // 120 requests/min per IP (~2 req/sec, plenty for normal employees)
	// Requests carrying the valid Guard secret: many laptops can share one office NAT IP,
	// and each Guard sends intercepts + heartbeats + uninstall checks.
	// Sized for ~1k agents behind one egress when agent_id is missing.
	browserAIMaxKeyedRequestsPerIP = 20000
	// Per-agent budget for non-intercept Guard POSTs that still call verifyGuardSecurity
	// (search logs, file-text, etc.). Intercept uses its own higher dedicated tracker.
	browserAIMaxKeyedRequestsPerAgent = 600
	// Dedicated intercept/prompt-log budget — heavy file+predict Sends must not share
	// the 600 bucket with search/file-text under the same agent_id.
	browserAIMaxInterceptRequestsPerAgent = 1200
	browserAIMaxInterceptRequestsPerIP    = 20000
	// Guard policy sync / heartbeat / wait-command: prefer per-agent buckets when
	// agent_id is present so a 1k-seat office NAT is not one shared IP budget.
	guardSyncMaxRequestsPerAgent = 180
	// Fallback when agent_id is missing (old clients / GETs without id).
	guardSyncMaxRequestsPerIP = 60000
	browserAIMaxPromptChars   = 300000 // 300k chars max to prevent memory exhaustion
)

type ipRateTracker struct {
	mu        sync.Mutex
	counts    map[string]*ipWindowRecord
	lastPurge time.Time
}

type ipWindowRecord struct {
	windowStart time.Time
	count       int
}

func newIPRateTracker() *ipRateTracker {
	return &ipRateTracker{counts: make(map[string]*ipWindowRecord), lastPurge: time.Now()}
}

var (
	browserAIRateTracker          = newIPRateTracker()
	browserAIKeyedRateTracker     = newIPRateTracker()
	browserAIInterceptRateTracker = newIPRateTracker()
	guardSyncRateTracker          = newIPRateTracker()
)

func (t *ipRateTracker) exceeded(ip string, limit int) bool {
	if ip == "" {
		return false
	}
	now := time.Now()

	t.mu.Lock()
	defer t.mu.Unlock()

	// Periodic cleanup of expired records every 5 minutes
	if now.Sub(t.lastPurge) > 5*time.Minute {
		for k, rec := range t.counts {
			if now.Sub(rec.windowStart) > browserAIRateLimitWindow {
				delete(t.counts, k)
			}
		}
		t.lastPurge = now
	}

	rec, exists := t.counts[ip]
	if !exists || now.Sub(rec.windowStart) > browserAIRateLimitWindow {
		t.counts[ip] = &ipWindowRecord{windowStart: now, count: 1}
		return false
	}

	rec.count++
	return rec.count > limit
}

// isBrowserAIRateLimited checks if the client IP has exceeded the allowed request threshold.
func isBrowserAIRateLimited(ip string) bool {
	return browserAIRateTracker.exceeded(ip, browserAIMaxRequestsPerIP)
}

func peekJSONStringField(body []byte, field string) string {
	if len(body) == 0 || field == "" {
		return ""
	}
	key := []byte(`"` + field + `"`)
	idx := bytes.Index(body, key)
	if idx < 0 {
		return ""
	}
	rest := body[idx+len(key):]
	colon := bytes.IndexByte(rest, ':')
	if colon < 0 || colon > 8 {
		return ""
	}
	rest = bytes.TrimSpace(rest[colon+1:])
	if len(rest) == 0 || rest[0] != '"' {
		return ""
	}
	rest = rest[1:]
	end := bytes.IndexByte(rest, '"')
	if end <= 0 {
		return ""
	}
	return strings.TrimSpace(string(rest[:end]))
}

// peekAgentID extracts agent_id from query or a small JSON body without failing closed.
// Heartbeat uses top-level "id"; wait-command / many GETs use "agent_id".
// Used only for rate-limit bucketing (authenticated Guard secret is already verified).
func peekAgentID(ctx *fasthttp.RequestCtx) string {
	if ctx == nil {
		return ""
	}
	if v := strings.TrimSpace(string(ctx.QueryArgs().Peek("agent_id"))); v != "" {
		return v
	}
	if v := strings.TrimSpace(string(ctx.QueryArgs().Peek("id"))); v != "" {
		return v
	}
	body := ctx.PostBody()
	if len(body) == 0 || len(body) > 1<<20 {
		return ""
	}
	if v := peekJSONStringField(body, "agent_id"); v != "" {
		return v
	}
	// Heartbeat payload: {"id":"<uuid>", ...}
	return peekJSONStringField(body, "id")
}

func isGuardSyncRateLimited(ctx *fasthttp.RequestCtx, ip string) bool {
	if id := peekAgentID(ctx); id != "" {
		return guardSyncRateTracker.exceeded("a:"+id, guardSyncMaxRequestsPerAgent)
	}
	if ip == "" {
		return false
	}
	return guardSyncRateTracker.exceeded("ip:"+ip, guardSyncMaxRequestsPerIP)
}

func configuredGuardSecret() string {
	secret := strings.TrimSpace(os.Getenv("GATEWAY_GUARD_SECRET"))
	if len([]byte(secret)) < 32 {
		return ""
	}
	return secret
}

func guardSecretRequired() bool {
	return true
}

func guardSecretMatches(provided, configured string) bool {
	if provided == "" || configured == "" {
		return false
	}
	return subtle.ConstantTimeCompare([]byte(provided), []byte(configured)) == 1
}

const guardKeyHeader = "X-Gateway-Guard-Key"

// guardKeyHeaderPrefix returns "X-<Brand>-" for a request authenticated with an
// X-<Brand>-Guard-Key header. Older Guard builds use a different brand in the header
// name; accepting any brand lets them authenticate and auto-update to the current build.
func guardKeyHeaderPrefix(ctx *fasthttp.RequestCtx) (prefix, key string) {
	return guardKeyFromHeader(&ctx.Request.Header)
}

// GuardUploadBodyLimit returns the request body limit for one request. File uploads from an
// authenticated Guard may be as large as the View store accepts; everything else, including an
// upload without a valid Guard key, keeps the configured limit.
func GuardUploadBodyLimit(h *fasthttp.RequestHeader, configured int) int {
	const uploadLimit = browserAIAttachmentMaxBytes + 64<<20 // file + extracted text and form fields
	if h == nil || configured >= uploadLimit || !h.IsPost() {
		return configured
	}
	path, _, _ := strings.Cut(string(h.RequestURI()), "?")
	if path != "/api/browser-ai/intercept-file" && path != browserAIFileTextPath {
		return configured
	}
	if _, key := guardKeyFromHeader(h); !guardSecretMatches(key, configuredGuardSecret()) {
		return configured
	}
	return uploadLimit
}

func guardKeyFromHeader(h *fasthttp.RequestHeader) (prefix, key string) {
	if v := strings.TrimSpace(string(h.Peek(guardKeyHeader))); v != "" {
		return "X-Gateway-", v
	}
	for name, value := range h.All() {
		n := string(name)
		if len(n) <= len("X--Guard-Key") || !strings.EqualFold(n[:2], "X-") || !strings.EqualFold(n[len(n)-len("-Guard-Key"):], "-Guard-Key") {
			continue
		}
		brand := n[2 : len(n)-len("-Guard-Key")]
		if strings.ContainsAny(brand, "-_ ") {
			continue
		}
		if v := strings.TrimSpace(string(value)); v != "" {
			return n[:2+len(brand)+1], v
		}
	}
	return "", ""
}

// setGuardVersionHeaders advertises the release version under the current header name and,
// for an older Guard, under the header name that build reads.
func setGuardVersionHeaders(ctx *fasthttp.RequestCtx, version string) {
	ctx.Response.Header.Set("X-Gateway-Guard-Version", version)
	if prefix, _ := guardKeyHeaderPrefix(ctx); prefix != "" && !strings.EqualFold(prefix, "X-Gateway-") {
		ctx.Response.Header.Set(prefix+"Guard-Version", version)
	}
}

func extractGuardKey(ctx *fasthttp.RequestCtx) string {
	if _, key := guardKeyHeaderPrefix(ctx); key != "" {
		return key
	}
	auth := string(ctx.Request.Header.Peek("Authorization"))
	if strings.HasPrefix(auth, "Bearer ") {
		return strings.TrimSpace(strings.TrimPrefix(auth, "Bearer "))
	}
	return ""
}

// verifyGuardSecurity checks the general (non-intercept) Guard rate limit. Agent routes
// are authenticated by the middleware before they reach this handler.
func (h *BrowserAIHandler) verifyGuardSecurity(ctx *fasthttp.RequestCtx) bool {
	clientIP := clientIPAddress(ctx)
	if extractGuardKey(ctx) != "" || clientIP == "127.0.0.1" || clientIP == "::1" || strings.HasPrefix(clientIP, "127.") {
		// Prefer per-agent bucket when present so office NAT does not share one IP quota.
		bucket := clientIP
		limit := browserAIMaxKeyedRequestsPerIP
		if id := peekAgentID(ctx); id != "" {
			bucket = "a:" + id
			limit = browserAIMaxKeyedRequestsPerAgent
		}
		if browserAIKeyedRateTracker.exceeded(bucket, limit) {
			SendError(ctx, fasthttp.StatusTooManyRequests, "Too many requests: Browser AI rate limit exceeded. Please wait a minute.")
			return false
		}
		return true
	}
	if isBrowserAIRateLimited(clientIP) {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many requests: Browser AI rate limit exceeded. Please wait a minute.")
		return false
	}
	return true
}

// verifyInterceptSecurity rate-limits /api/browser-ai/intercept with a dedicated
// per-agent budget so prompt/file floods do not share the general Guard keyed bucket.
func (h *BrowserAIHandler) verifyInterceptSecurity(ctx *fasthttp.RequestCtx) bool {
	clientIP := clientIPAddress(ctx)
	if extractGuardKey(ctx) != "" || clientIP == "127.0.0.1" || clientIP == "::1" || strings.HasPrefix(clientIP, "127.") {
		bucket := clientIP
		limit := browserAIMaxInterceptRequestsPerIP
		if id := peekAgentID(ctx); id != "" {
			bucket = "a:" + id
			limit = browserAIMaxInterceptRequestsPerAgent
		}
		if browserAIInterceptRateTracker.exceeded(bucket, limit) {
			SendError(ctx, fasthttp.StatusTooManyRequests, "Too many requests: Browser AI rate limit exceeded. Please wait a minute.")
			return false
		}
		return true
	}
	if isBrowserAIRateLimited(clientIP) {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many requests: Browser AI rate limit exceeded. Please wait a minute.")
		return false
	}
	return true
}
