package handlers

import (
	"bytes"
	"context"
	"encoding/json"
	"strings"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/valyala/fasthttp"
)

// Prompt Repository is VK-only: a member session must never receive a virtual key secret or
// provider key metadata. Two layers enforce that:
//
//  1. scrubMemberAPIResponse rewrites every JSON /api response for non-admin dashboard sessions,
//     masking anything that looks like a VK secret (sk-uf-...) and dropping provider key lists.
//  2. memberMayReadProviderKeys gates /api/keys, which Prompt Repository no longer needs.
//
// Both are defence in depth on top of the handler-level filters, so a response added later
// cannot leak a secret by accident.

// maskVirtualKeyValue hides a VK secret but keeps enough to recognise it ("sk-uf-****abcd").
func maskVirtualKeyValue(value string) string {
	prefix := governance.VirtualKeyPrefix
	tail := ""
	if len(value) > len(prefix)+8 {
		tail = value[len(value)-4:]
	}
	return prefix + "****" + tail
}

func looksLikeVirtualKeySecret(s string) bool {
	return len(s) >= len(governance.VirtualKeyPrefix) && strings.EqualFold(s[:len(governance.VirtualKeyPrefix)], governance.VirtualKeyPrefix)
}

// scrubJSONValue masks VK secrets in-place and reports whether anything changed.
// dropProviderKeys additionally removes "keys" arrays from provider objects.
func scrubJSONValue(v any, dropProviderKeys bool) (any, bool) {
	changed := false
	switch t := v.(type) {
	case string:
		if looksLikeVirtualKeySecret(t) {
			return maskVirtualKeyValue(t), true
		}
		// Secrets embedded in longer strings (e.g. "Bearer sk-uf-...", curl snippets).
		if idx := strings.Index(strings.ToLower(t), governance.VirtualKeyPrefix); idx >= 0 {
			return redactEmbeddedVirtualKeys(t), true
		}
		return t, false
	case []any:
		for i := range t {
			if nv, c := scrubJSONValue(t[i], dropProviderKeys); c {
				t[i] = nv
				changed = true
			}
		}
		return t, changed
	case map[string]any:
		if dropProviderKeys {
			if _, ok := t["keys"]; ok {
				if _, hasProviderShape := t["provider"]; hasProviderShape || len(t) > 1 {
					delete(t, "keys")
					changed = true
				}
			}
		}
		for k, val := range t {
			if nv, c := scrubJSONValue(val, dropProviderKeys); c {
				t[k] = nv
				changed = true
			}
		}
		return t, changed
	}
	return v, false
}

// redactEmbeddedVirtualKeys masks every sk-uf-<token> occurrence inside a longer string.
func redactEmbeddedVirtualKeys(s string) string {
	lower := strings.ToLower(s)
	prefix := governance.VirtualKeyPrefix
	var b strings.Builder
	i := 0
	for {
		idx := strings.Index(lower[i:], prefix)
		if idx < 0 {
			b.WriteString(s[i:])
			break
		}
		start := i + idx
		b.WriteString(s[i:start])
		end := start + len(prefix)
		for end < len(s) && isVKTokenChar(s[end]) {
			end++
		}
		b.WriteString(maskVirtualKeyValue(s[start:end]))
		i = end
	}
	return b.String()
}

func isVKTokenChar(c byte) bool {
	return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.'
}

// vkSecretRevealAllowed reports whether a response is the one-time reveal of a key the caller
// just created or rotated.
func vkSecretRevealAllowed(method, path string) bool {
	if method != fasthttp.MethodPost {
		return false
	}
	if path == "/api/governance/virtual-keys" {
		return true
	}
	return strings.HasPrefix(path, "/api/governance/virtual-keys/") && strings.HasSuffix(path, "/rotate")
}

// isMemberDashboardSession is true for a signed-in dashboard session that is not an admin.
func isMemberDashboardSession(ctx *fasthttp.RequestCtx) bool {
	if ctx == nil {
		return false
	}
	if isAPIKey, _ := ctx.UserValue(schemas.IsAPIKeyAuthContextKey).(bool); isAPIKey {
		return false
	}
	if isAdmin, _ := ctx.UserValue(schemas.IsLocalAdminContextKey).(bool); isAdmin {
		return false
	}
	token, _ := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string)
	return strings.TrimSpace(token) != ""
}

// scrubMemberAPIResponse masks VK secrets in JSON /api responses sent to non-admin sessions.
func scrubMemberAPIResponse(ctx *fasthttp.RequestCtx) {
	if !isMemberDashboardSession(ctx) {
		return
	}
	path := string(ctx.Path())
	if !strings.HasPrefix(path, "/api/") {
		return
	}
	if vkSecretRevealAllowed(string(ctx.Method()), path) {
		return
	}
	status := ctx.Response.StatusCode()
	if status < 200 || status >= 300 || ctx.Response.IsBodyStream() {
		return
	}
	if !bytes.Contains(bytes.ToLower(ctx.Response.Header.ContentType()), []byte("json")) {
		return
	}
	dropProviderKeys := path == "/api/providers" || strings.HasPrefix(path, "/api/providers/")

	body := ctx.Response.Body()
	compressed := len(ctx.Response.Header.ContentEncoding()) > 0
	if compressed {
		plain, err := ctx.Response.BodyUncompressed()
		if err != nil {
			// Cannot inspect the body: fail closed rather than risk leaking a secret.
			ctx.Response.SetStatusCode(fasthttp.StatusInternalServerError)
			ctx.Response.ResetBody()
			ctx.Response.Header.Del("Content-Encoding")
			return
		}
		body = plain
	}
	if !dropProviderKeys && !bytes.Contains(bytes.ToLower(body), []byte(governance.VirtualKeyPrefix)) {
		return
	}

	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	var parsed any
	if err := dec.Decode(&parsed); err != nil {
		return
	}
	scrubbed, changed := scrubJSONValue(parsed, dropProviderKeys)
	if !changed {
		return
	}
	var out bytes.Buffer
	enc := json.NewEncoder(&out)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(scrubbed); err != nil {
		return
	}
	ctx.Response.Header.Del("Content-Encoding")
	ctx.Response.SetBodyRaw(bytes.TrimRight(out.Bytes(), "\n"))
	ctx.Response.Header.SetContentLength(len(ctx.Response.Body()))
}

// memberMayReadProviderKeys gates GET /api/keys. Admins and roles that were explicitly granted a
// models/governance section keep access; plain Prompt Repository members do not.
func memberMayReadProviderKeys(ctx *fasthttp.RequestCtx, store configstore.ConfigStore) bool {
	if !isMemberDashboardSession(ctx) {
		return true
	}
	if store == nil {
		return false
	}
	token, _ := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string)
	session, err := store.GetSession(context.Background(), token)
	if err != nil || session == nil {
		return false
	}
	if isWorkspaceAdminRole(session.Role) {
		return true
	}
	dbUser, err := store.GetUserByUsername(context.Background(), session.Username)
	if err != nil || dbUser == nil {
		return false
	}
	granted := effectiveAllowedSections(context.Background(), store, dbUser)
	return isSectionGrantedForPath(granted, "/api/keys")
}
