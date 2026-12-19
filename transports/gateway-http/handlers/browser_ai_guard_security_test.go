package handlers

import (
	"testing"

	"github.com/valyala/fasthttp"
)

func TestGuardSecretMustMatch(t *testing.T) {
	if !guardSecretRequired() {
		t.Fatal("Guard authentication must fail closed when no secret is configured")
	}
	if !guardSecretMatches("correct-secret", "correct-secret") {
		t.Fatal("matching Guard secret was rejected")
	}
	if guardSecretMatches("wrong-secret", "correct-secret") {
		t.Fatal("mismatched Guard secret was accepted")
	}
	if guardSecretMatches("", "correct-secret") || guardSecretMatches("anything", "") {
		t.Fatal("empty Guard secret must never authenticate")
	}
}

func TestConfiguredGuardSecretReadsEnvironment(t *testing.T) {
	testSecret := "test-shared-secret-that-is-at-least-32-bytes"
	t.Setenv("GATEWAY_GUARD_SECRET", "  "+testSecret+"  ")
	if got := configuredGuardSecret(); got != testSecret {
		t.Fatalf("configuredGuardSecret() = %q, want trimmed environment value", got)
	}
	t.Setenv("GATEWAY_GUARD_SECRET", "too-short")
	if got := configuredGuardSecret(); got != "" {
		t.Fatalf("configuredGuardSecret() accepted a weak secret")
	}
}

func TestGuardSyncPollingDoesNotStarveIntercepts(t *testing.T) {
	ip := "203.0.113.77"
	var ctx fasthttp.RequestCtx
	ctx.Request.SetRequestURI("/api/browser-ai/agents/heartbeat")
	for i := 0; i < 500; i++ {
		if isGuardSyncRateLimited(&ctx, ip) {
			t.Fatalf("policy sync limited after %d requests", i)
		}
	}
	if isBrowserAIRateLimited(ip) {
		t.Fatal("policy sync polling must not consume the intercept bucket")
	}
}

func TestGuardSyncRateLimitUsesPerAgentBucket(t *testing.T) {
	ip := "203.0.113.79"
	var ctx fasthttp.RequestCtx
	ctx.Request.Header.SetMethod("POST")
	ctx.Request.SetRequestURI("/api/browser-ai/agents/wait-command")
	ctx.Request.SetBodyString(`{"agent_id":"agent-nat-1"}`)
	for i := 0; i < guardSyncMaxRequestsPerAgent; i++ {
		if isGuardSyncRateLimited(&ctx, ip) {
			t.Fatalf("per-agent sync limited early at %d", i)
		}
	}
	if !isGuardSyncRateLimited(&ctx, ip) {
		t.Fatal("per-agent sync must eventually rate limit")
	}
	// A second agent behind the same NAT must keep its own budget.
	var ctx2 fasthttp.RequestCtx
	ctx2.Request.Header.SetMethod("POST")
	ctx2.Request.SetRequestURI("/api/browser-ai/agents/wait-command")
	ctx2.Request.SetBodyString(`{"agent_id":"agent-nat-2"}`)
	if isGuardSyncRateLimited(&ctx2, ip) {
		t.Fatal("second agent behind same NAT must not share the first agent's bucket")
	}
}

func TestPeekAgentIDFromJSONAndQuery(t *testing.T) {
	var ctx fasthttp.RequestCtx
	ctx.Request.SetRequestURI("/api/browser-ai/targets?agent_id=from-query")
	if got := peekAgentID(&ctx); got != "from-query" {
		t.Fatalf("peekAgentID query = %q", got)
	}
	var ctx2 fasthttp.RequestCtx
	ctx2.Request.Header.SetMethod("POST")
	ctx2.Request.SetBodyString(`{"status":"active","agent_id":"uuid-abc-123"}`)
	if got := peekAgentID(&ctx2); got != "uuid-abc-123" {
		t.Fatalf("peekAgentID body = %q", got)
	}
	var ctx3 fasthttp.RequestCtx
	ctx3.Request.Header.SetMethod("POST")
	ctx3.Request.SetBodyString(`{"id":"hb-agent-9","status":"active","hostname":"lap"}`)
	if got := peekAgentID(&ctx3); got != "hb-agent-9" {
		t.Fatalf("peekAgentID heartbeat id = %q", got)
	}
}

func TestBrowserAIRateLimitStillCapsUnkeyedFlood(t *testing.T) {
	ip := "203.0.113.78"
	limited := false
	for i := 0; i < browserAIMaxRequestsPerIP+5; i++ {
		limited = isBrowserAIRateLimited(ip)
	}
	if !limited {
		t.Fatal("unkeyed flood must be rate limited")
	}
}

func TestInterceptRateLimitUsesDedicatedBucket(t *testing.T) {
	h := &BrowserAIHandler{}
	var ctx fasthttp.RequestCtx
	ctx.Request.Header.SetMethod("POST")
	ctx.Request.Header.Set("X-Gateway-Guard-Key", "test-shared-secret-that-is-at-least-32-bytes")
	ctx.Request.SetRequestURI("/api/browser-ai/intercept")
	ctx.Request.SetBodyString(`{"agent_id":"agent-intercept-1","prompt":"hi"}`)
	// Dedicated intercept budget is higher than the general keyed 600 bucket.
	for i := 0; i < browserAIMaxKeyedRequestsPerAgent+10; i++ {
		if !h.verifyInterceptSecurity(&ctx) {
			t.Fatalf("intercept limited early at %d (dedicated budget should be %d)", i, browserAIMaxInterceptRequestsPerAgent)
		}
	}
}
