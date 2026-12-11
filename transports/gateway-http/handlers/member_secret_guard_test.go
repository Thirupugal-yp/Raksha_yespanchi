package handlers

import (
	"strings"
	"testing"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/valyala/fasthttp"
)

const guardTestSecret = "sk-uf-abcdef0123456789abcdef0123456789"

func memberCtx(method, path string) *fasthttp.RequestCtx {
	ctx := newRegHTTPCtx(method, path, nil)
	ctx.SetUserValue(schemas.GatewayContextKeySessionToken, "member-token")
	return ctx
}

func writeJSONBody(ctx *fasthttp.RequestCtx, body string) {
	ctx.Response.SetStatusCode(fasthttp.StatusOK)
	ctx.Response.Header.SetContentType("application/json")
	ctx.Response.SetBodyString(body)
}

func TestScrubMemberAPIResponse_MasksNestedAndEmbeddedSecrets(t *testing.T) {
	ctx := memberCtx("GET", "/api/governance/virtual-keys")
	writeJSONBody(ctx, `{"virtual_keys":[{"id":"vk1","name":"Key","value":"`+guardTestSecret+`","users":[{"snippet":"curl -H 'Authorization: Bearer `+guardTestSecret+`' x"}]}],"count":1}`)
	scrubMemberAPIResponse(ctx)
	body := string(ctx.Response.Body())
	if strings.Contains(body, guardTestSecret) || strings.Contains(body, "abcdef0123456789abcdef0123456789") {
		t.Fatalf("secret still present: %s", body)
	}
	if !strings.Contains(body, "sk-uf-****6789") {
		t.Fatalf("expected masked value, got %s", body)
	}
	if !strings.Contains(body, `"count":1`) || !strings.Contains(body, `"id":"vk1"`) {
		t.Fatalf("non-secret fields must survive: %s", body)
	}
}

func TestScrubMemberAPIResponse_AdminAndCreateAreUntouched(t *testing.T) {
	admin := memberCtx("GET", "/api/governance/virtual-keys")
	admin.SetUserValue(schemas.IsLocalAdminContextKey, true)
	writeJSONBody(admin, `{"value":"`+guardTestSecret+`"}`)
	scrubMemberAPIResponse(admin)
	if !strings.Contains(string(admin.Response.Body()), guardTestSecret) {
		t.Fatalf("admin responses must keep the secret")
	}

	create := memberCtx("POST", "/api/governance/virtual-keys")
	writeJSONBody(create, `{"virtual_key":{"value":"`+guardTestSecret+`"}}`)
	scrubMemberAPIResponse(create)
	if !strings.Contains(string(create.Response.Body()), guardTestSecret) {
		t.Fatalf("one-time reveal on create must keep the secret")
	}

	rotate := memberCtx("POST", "/api/governance/virtual-keys/vk1/rotate")
	writeJSONBody(rotate, `{"value":"`+guardTestSecret+`"}`)
	scrubMemberAPIResponse(rotate)
	if !strings.Contains(string(rotate.Response.Body()), guardTestSecret) {
		t.Fatalf("one-time reveal on rotate must keep the secret")
	}

	apiKey := newRegHTTPCtx("GET", "/api/governance/virtual-keys", nil)
	apiKey.SetUserValue(schemas.IsAPIKeyAuthContextKey, true)
	writeJSONBody(apiKey, `{"value":"`+guardTestSecret+`"}`)
	scrubMemberAPIResponse(apiKey)
	if !strings.Contains(string(apiKey.Response.Body()), guardTestSecret) {
		t.Fatalf("API-key authenticated calls are not member dashboard sessions")
	}
}

func TestScrubMemberAPIResponse_DropsProviderKeysAndIgnoresNonJSON(t *testing.T) {
	ctx := memberCtx("GET", "/api/providers")
	writeJSONBody(ctx, `{"providers":[{"name":"openai","keys":[{"key_id":"k1","value":"redacted"}],"status":"ok"}],"total":1}`)
	scrubMemberAPIResponse(ctx)
	body := string(ctx.Response.Body())
	if strings.Contains(body, `"keys"`) || strings.Contains(body, "k1") {
		t.Fatalf("provider keys must be dropped for members: %s", body)
	}
	if !strings.Contains(body, `"openai"`) || !strings.Contains(body, `"total":1`) {
		t.Fatalf("provider names must survive: %s", body)
	}

	text := memberCtx("GET", "/api/governance/virtual-keys")
	text.Response.SetStatusCode(fasthttp.StatusOK)
	text.Response.Header.SetContentType("text/plain")
	text.Response.SetBodyString(guardTestSecret)
	scrubMemberAPIResponse(text)
	if string(text.Response.Body()) != guardTestSecret {
		t.Fatalf("non-JSON responses are not rewritten")
	}
}

func TestAPIMiddleware_MemberNeverReceivesVirtualKeySecret(t *testing.T) {
	store := setupTestStore(t)
	_ = store.UpdateAuthConfig(nil, &configstore.AuthConfig{IsEnabled: true})
	am, err := InitAuthMiddleware(store, nil, nil)
	if err != nil {
		t.Fatalf("InitAuthMiddleware: %v", err)
	}
	_, memberTok := seedApprovedUserAndSession(t, store, "guard_member", "user", "")
	_, adminTok := seedApprovedUserAndSession(t, store, "guard_root", "admin", "")

	leaky := func(ctx *fasthttp.RequestCtx) {
		writeJSONBody(ctx, `{"virtual_keys":[{"id":"vk1","value":"`+guardTestSecret+`"}]}`)
	}
	chain := am.APIMiddleware()(leaky)

	memberReq := newRegHTTPCtx("GET", "/api/governance/virtual-keys", nil)
	memberReq.Request.Header.SetCookie("token", memberTok)
	chain(memberReq)
	if memberReq.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("member status: %d %s", memberReq.Response.StatusCode(), memberReq.Response.Body())
	}
	if strings.Contains(string(memberReq.Response.Body()), "abcdef0123456789") {
		t.Fatalf("member received VK secret: %s", memberReq.Response.Body())
	}

	adminReq := newRegHTTPCtx("GET", "/api/governance/virtual-keys", nil)
	adminReq.Request.Header.SetCookie("token", adminTok)
	chain(adminReq)
	if !strings.Contains(string(adminReq.Response.Body()), guardTestSecret) {
		t.Fatalf("admin must still see the key: %s", adminReq.Response.Body())
	}
}

func TestMemberCannotReachProviderKeys(t *testing.T) {
	store := setupTestStore(t)
	_ = store.UpdateAuthConfig(nil, &configstore.AuthConfig{IsEnabled: true})
	_, memberTok := seedApprovedUserAndSession(t, store, "keys_member", "user", "")

	keysCtx := makeFastHTTPCtx("GET", "/api/keys", nil, "10.0.0.5")
	if res := checkSession(keysCtx, store, memberTok); res != sessionForbidden {
		t.Fatalf("member must not reach /api/keys through session gate, got %v", res)
	}
	provCtx := makeFastHTTPCtx("GET", "/api/providers", nil, "10.0.0.5")
	if res := checkSession(provCtx, store, memberTok); res != sessionOK {
		t.Fatalf("member keeps provider names for dropdowns, got %v", res)
	}

	guarded := memberCtx("GET", "/api/keys")
	guarded.Request.Header.SetCookie("token", memberTok)
	guarded.SetUserValue(schemas.GatewayContextKeySessionToken, memberTok)
	if memberMayReadProviderKeys(guarded, store) {
		t.Fatalf("handler guard must deny plain members")
	}
	adminCtx := memberCtx("GET", "/api/keys")
	adminCtx.SetUserValue(schemas.IsLocalAdminContextKey, true)
	if !memberMayReadProviderKeys(adminCtx, store) {
		t.Fatalf("admin must keep access")
	}
}
