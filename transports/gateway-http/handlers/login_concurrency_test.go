package handlers

import (
	"context"
	"net"
	"sync"
	"testing"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/valyala/fasthttp"
)

// Without TRUSTED_PROXIES, a LAN/container peer must not be able to pick its own IP.
func TestClientIPAddress_PrivatePeerNotTrustedByDefault(t *testing.T) {
	t.Setenv("TRUST_PROXY_HEADERS", "1")
	t.Setenv("TRUSTED_PROXIES", "")
	ctx := &fasthttp.RequestCtx{}
	ctx.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("192.168.1.50"), Port: 443}, nil)
	ctx.Request.Header.Set("X-Forwarded-For", "203.0.113.77")
	if got := clientIPAddress(ctx); got != "192.168.1.50" {
		t.Fatalf("private peer without TRUSTED_PROXIES should not be trusted, got %q", got)
	}

	loop := &fasthttp.RequestCtx{}
	loop.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("127.0.0.1"), Port: 443}, nil)
	loop.Request.Header.Set("X-Forwarded-For", "203.0.113.77")
	if got := clientIPAddress(loop); got != "203.0.113.77" {
		t.Fatalf("loopback proxy should still be trusted, got %q", got)
	}
}

// Parallel wrong-password requests for one account must not get more guesses than the
// lockout allows.
func TestLogin_ParallelGuessesRespectAccountLockout(t *testing.T) {
	store := setupTestStore(t)
	pw, _ := encrypt.Hash("RightPassword123!")
	_ = store.UpdateAuthConfig(context.Background(), &configstore.AuthConfig{IsEnabled: true, AdminUserName: schemas.NewSecretVar("root"), AdminPassword: schemas.NewSecretVar(pw)})
	userPw, _ := encrypt.Hash("UserPassword123!")
	store.AddUser(&tables.TableUser{Username: "victim", Email: "victim@example.com", Password: userPw, Role: "user", Status: tables.UserStatusApproved})
	handler := NewSessionHandler(store, nil)

	const n = 20
	var wg sync.WaitGroup
	codes := make([]int, n)
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			ctx := makeFastHTTPCtx("POST", "/api/session/login", map[string]string{
				"username": "victim", "password": "wrong-guess",
			}, "10.9.0.1")
			handler.login(ctx)
			codes[i] = ctx.Response.StatusCode()
		}(i)
	}
	wg.Wait()

	unauthorized := 0
	for _, c := range codes {
		if c == fasthttp.StatusUnauthorized {
			unauthorized++
		}
	}
	// Only attempts before the lock fire get a plain "wrong password"; the one that hits
	// the cap and every later one get 429.
	if unauthorized > loginMaxFailedAttempts-1 {
		t.Fatalf("expected at most %d plain failures before lockout, got %d (codes %v)", loginMaxFailedAttempts-1, unauthorized, codes)
	}
}
