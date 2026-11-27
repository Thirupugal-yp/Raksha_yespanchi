package handlers

import (
	"context"
	"crypto/rsa"
	"fmt"
	"slices"
	"strings"
	"sync"

	"github.com/golang-jwt/jwt/v5"
	"github.com/gateway/gateway/core/schemas"
	configtables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

// mcpJWTPublicKeys caches the parsed RSA public key so verification can skip
// re-parsing the PEM on every request. Keyed by the public-key PEM (its content)
// rather than the kid: the content uniquely identifies the keypair, so a rotated
// key materializes a fresh entry while a reused kid across distinct keys can
// never alias the wrong key. The signing key is immutable for the process
// lifetime, so an entry never goes stale.
var mcpJWTPublicKeys sync.Map // publicKeyPEM (string) -> *rsa.PublicKey

// mcpJWTPublicKey returns the verification public key for the given signing key,
// parsing and caching it on first use.
func mcpJWTPublicKey(signingKey *configtables.OAuth2SigningKey) (*rsa.PublicKey, error) {
	if cached, ok := mcpJWTPublicKeys.Load(signingKey.PublicKeyPEM); ok {
		return cached.(*rsa.PublicKey), nil
	}
	pubKey, err := parseRSAPublicKeyPEM(signingKey.PublicKeyPEM)
	if err != nil {
		return nil, fmt.Errorf("invalid signing key: %w", err)
	}
	mcpJWTPublicKeys.Store(signingKey.PublicKeyPEM, pubKey)
	return pubKey, nil
}

// jwtMCPClaims are the custom claims embedded in Gateway-issued /mcp JWTs.
type jwtMCPClaims struct {
	jwt.RegisteredClaims
	BfMode string `json:"uf_mode"` // user | vk | session
	Scope  string `json:"scope"`
}

// extractBearerJWT returns the raw JWT string from an Authorization: Bearer
// header when the token looks like a JWT (starts with "eyJ"). Returns empty
// string when the header is absent or the token is a VK (starts with "sk-uf-").
func extractBearerJWT(ctx *fasthttp.RequestCtx) string {
	auth := strings.TrimSpace(string(ctx.Request.Header.Peek("Authorization")))
	if auth == "" {
		return ""
	}
	if !strings.HasPrefix(strings.ToLower(auth), "bearer ") {
		return ""
	}
	token := strings.TrimSpace(auth[7:])
	// JWTs are base64url-encoded JSON starting with '{', which encodes to "eyJ".
	// VKs start with the "sk-uf-" prefix. Anything not starting with "eyJ" is
	// treated as a non-JWT credential and left to the VK path.
	if !strings.HasPrefix(token, "eyJ") {
		return ""
	}
	return token
}

// verifyMCPJWT parses and verifies a Gateway-issued JWT for the /mcp endpoint.
// It validates the RS256 signature using the supplied signing key, checks the
// audience matches the canonical /mcp resource URL (RFC 8707), and returns
// the verified claims. The caller provides the signing key (typically from a
// process-lifetime cache) so verification need not read it per request.
func verifyMCPJWT(ctx *fasthttp.RequestCtx, rawToken string, store *lib.Config, signingKey *configtables.OAuth2SigningKey) (*jwtMCPClaims, error) {
	if signingKey == nil {
		return nil, fmt.Errorf("signing key unavailable")
	}

	pubKey, err := mcpJWTPublicKey(signingKey)
	if err != nil {
		return nil, err
	}

	// Pin the issuer to this instance: the kid + signature checks only prove the
	// token was signed by our key, so a different authorization server sharing
	// the same keypair would otherwise pass. Issuance stamps iss from the same
	// oauth2IssuerURL, so the two always agree.
	issuer := oauth2IssuerURL(ctx, store)

	claims := &jwtMCPClaims{}
	tok, err := jwt.ParseWithClaims(rawToken, claims, func(t *jwt.Token) (any, error) {
		if _, ok := t.Method.(*jwt.SigningMethodRSA); !ok {
			return nil, fmt.Errorf("unexpected signing method: %v", t.Header["alg"])
		}
		if kid, _ := t.Header["kid"].(string); kid != signingKey.KID {
			return nil, fmt.Errorf("unknown key id %q", kid)
		}
		return pubKey, nil
	}, jwt.WithExpirationRequired(), jwt.WithIssuedAt(), jwt.WithIssuer(issuer),
		// Accept exactly the algorithm we issue. The SigningMethodRSA type
		// assertion above admits the whole RS family (RS256/384/512); pin to
		// RS256 so verification matches issuance.
		jwt.WithValidMethods([]string{jwt.SigningMethodRS256.Alg()}))
	if err != nil {
		return nil, fmt.Errorf("invalid token: %w", err)
	}
	if !tok.Valid {
		return nil, fmt.Errorf("token is not valid")
	}
	// WithIssuedAt only validates iat when present; require it, since every
	// token we issue stamps one.
	if claims.IssuedAt == nil {
		return nil, fmt.Errorf("token missing iat claim")
	}

	// RFC 8707: the token must have been issued for this specific resource.
	resource := oauth2MCPResourceURL(ctx, store)
	aud, err := claims.GetAudience()
	if err != nil || !slices.Contains(aud, resource) {
		return nil, fmt.Errorf("token audience does not match this resource")
	}

	// Enforce live session revocation when the JWT carries a refresh-token session ID (jti).
	if claims.ID != "" && store != nil && store.ConfigStore != nil {
		if checker, ok := store.ConfigStore.(interface {
			IsOAuth2SessionActive(context.Context, string) (bool, error)
		}); ok {
			active, activeErr := checker.IsOAuth2SessionActive(ctx, claims.ID)
			if activeErr != nil {
				return nil, fmt.Errorf("failed to verify token session: %w", activeErr)
			}
			if !active {
				return nil, fmt.Errorf("token session has been revoked")
			}
		}
	}

	return claims, nil
}

// injectJWTContext sets the identity context keys from verified JWT claims,
// mirroring what header auth sets today so everything downstream (governance,
// per-user upstream OAuth, tool-group filtering) works unchanged.
//
// uf_mode=user    → GatewayContextKeyUserID
// uf_mode=vk      → GatewayContextKeyVirtualKey (governance derives the VK row ID from it)
// uf_mode=session → GatewayContextKeyMCPSessionID
func injectJWTContext(gatewayCtx *schemas.GatewayContext, claims *jwtMCPClaims, vk *configtables.TableVirtualKey) error {
	sub := claims.Subject
	if sub == "" {
		return fmt.Errorf("JWT missing sub claim")
	}
	switch schemas.MCPAuthMode(claims.BfMode) {
	case schemas.MCPAuthModeUser:
		gatewayCtx.SetValue(schemas.GatewayContextKeyUserID, sub)
	case schemas.MCPAuthModeVK:
		if vk == nil {
			return fmt.Errorf("VK not provided for vk-mode JWT injection")
		}
		// Set the VK value only. Governance's PreMCPConnectionHook resolves it to
		// the VK row ID (GatewayContextKeyGovernanceVirtualKeyID) on the connect
		// path before the per-user credential resolver needs it — the same way the
		// x-uf-vk header path does, which never stamps the row ID at ingress either.
		gatewayCtx.SetValue(schemas.GatewayContextKeyVirtualKey, vk.Value.GetValue())
	case schemas.MCPAuthModeSession:
		gatewayCtx.SetValue(schemas.GatewayContextKeyMCPSessionID, sub)
	default:
		return fmt.Errorf("unknown uf_mode %q in JWT", claims.BfMode)
	}
	return nil
}

// wwwAuthenticateValue returns the WWW-Authenticate header value pointing at
// the /mcp resource metadata endpoint, per RFC 9728 §5.
func wwwAuthenticateValue(ctx *fasthttp.RequestCtx, store *lib.Config) string {
	base := oauth2IssuerURL(ctx, store)
	return fmt.Sprintf(`Bearer resource_metadata="%s/.well-known/oauth-protected-resource/mcp"`, base)
}
