package handlers

import (
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/valyala/fasthttp"
)

func loginStatus(h *SessionHandler, username, password, ip string) int {
	ctx := makeFastHTTPCtx("POST", "/api/session/login", map[string]string{"username": username, "password": password}, ip)
	h.login(ctx)
	return ctx.Response.StatusCode()
}

// A locked-out user who proves email ownership via the reset code must be able to
// sign in with the new password immediately.
func TestResetPassword_LiftsLoginLockout(t *testing.T) {
	_ = os.Setenv("PASSWORD_RESET_SECRET", "super-secret-key-that-is-at-least-32-chars-long!")
	store := setupTestStore(t)
	handler := NewSessionHandler(store, nil)

	hashed, _ := encrypt.Hash("InitialPassword123!")
	_ = store.CreateUser(nil, &tables.TableUser{
		ID: uuid.New().String(), Username: "dave", Email: "dave@example.com", Password: hashed,
		Role: "user", Status: tables.UserStatusApproved, CreatedAt: time.Now(), UpdatedAt: time.Now(),
	})

	for i := 0; i < loginMaxFailedAttempts; i++ {
		loginStatus(handler, "dave", "WrongPassword1!", fmt.Sprintf("10.20.0.%d", i+1))
	}
	if code := loginStatus(handler, "dave", "InitialPassword123!", "10.20.0.50"); code != http.StatusTooManyRequests {
		t.Fatalf("expected account to be locked (429), got %d", code)
	}

	fp := makeFastHTTPCtx("POST", "/api/session/forgot-password", map[string]string{"email": "dave@example.com"}, "10.20.1.1")
	handler.forgotPassword(fp)
	if fp.Response.StatusCode() != http.StatusTooManyRequests {
		t.Fatalf("expected forgot-password to be blocked (429) while account is locked, got %d", fp.Response.StatusCode())
	}

	// After lock window ends, forgot password sends OTP and password reset succeeds
	clearAccountLockouts(store, nil, "dave", "dave@example.com")
	fp2 := makeFastHTTPCtx("POST", "/api/session/forgot-password", map[string]string{"email": "dave@example.com"}, "10.20.1.1")
	handler.forgotPassword(fp2)
	otpRow, err := store.GetLatestPasswordResetOTP(nil, "dave")
	if err != nil || otpRow == nil {
		t.Fatalf("forgot-password must issue a code after lockout expires: %v", err)
	}
	otpRow.OTPHash, _ = encrypt.Hash("246810")
	_ = store.CreatePasswordResetOTP(nil, otpRow)

	verify := makeFastHTTPCtx("POST", "/api/session/verify-otp", map[string]string{"email": "dave@example.com", "otp": "246810"}, "10.20.1.2")
	handler.verifyOTP(verify)
	if verify.Response.StatusCode() != http.StatusOK {
		t.Fatalf("verify-otp failed: %d %s", verify.Response.StatusCode(), verify.Response.Body())
	}
	var vr map[string]any
	_ = json.Unmarshal(verify.Response.Body(), &vr)

	reset := makeFastHTTPCtx("POST", "/api/session/reset-password", map[string]string{
		"email": "dave@example.com", "reset_token": fmt.Sprint(vr["reset_token"]), "new_password": "BrandNewPass456!",
	}, "10.20.1.3")
	handler.resetPassword(reset)
	if reset.Response.StatusCode() != http.StatusOK {
		t.Fatalf("reset failed: %d %s", reset.Response.StatusCode(), reset.Response.Body())
	}

	if code := loginStatus(handler, "dave", "BrandNewPass456!", "10.20.0.60"); code != http.StatusOK {
		t.Fatalf("expected login with new password right after reset, got %d", code)
	}
}

// Built-in Super Admin (from env / Security settings) is exempt from account lockout
// to prevent denial-of-service against the platform owner.
func TestLogin_SuperAdminExemptFromAccountLockout(t *testing.T) {
	store := setupTestStore(t)
	cfg, _ := store.GetAuthConfig(nil)
	cfg.AdminEmail = schemas.NewSecretVar("owner@example.com")
	_ = store.UpdateAuthConfig(nil, cfg)
	handler := NewSessionHandler(store, nil)
	t.Cleanup(func() {
		clearAccountLockouts(store, nil, "admin", "owner@example.com")
	})

	aliases := []string{"admin", "owner@example.com", "ADMIN"}
	for i := 0; i < 5; i++ {
		code := loginStatus(handler, aliases[i%len(aliases)], "WrongPassword1!", fmt.Sprintf("10.30.0.%d", i+1))
		if code != http.StatusUnauthorized {
			t.Fatalf("expected 401 Unauthorized for super admin wrong password attempt %d, got %d", i+1, code)
		}
	}
	if code := loginStatus(handler, "owner@example.com", "AdminPass123!", "10.30.0.50"); code != http.StatusOK {
		t.Fatalf("expected super admin to log in with 200 OK after multiple wrong password attempts, got %d", code)
	}
}

func TestRegister_RejectsAdminIdentifiers(t *testing.T) {
	store := setupTestStore(t)
	cfg, _ := store.GetAuthConfig(nil)
	cfg.AdminEmail = schemas.NewSecretVar("owner@example.com")
	_ = store.UpdateAuthConfig(nil, cfg)
	handler := NewSessionHandler(store, nil)

	cases := []map[string]string{
		{"username": "owner@example.com", "email": "someone@example.com", "password": "StrongPassword123!"},
		{"username": "mallory", "email": "OWNER@example.com", "password": "StrongPassword123!"},
	}
	for i, body := range cases {
		ctx := makeFastHTTPCtx("POST", "/api/session/register", body, fmt.Sprintf("10.40.0.%d", i+1))
		handler.register(ctx)
		if ctx.Response.StatusCode() != http.StatusConflict {
			t.Errorf("case %d: expected 409 for admin identifier, got %d %s", i, ctx.Response.StatusCode(), ctx.Response.Body())
		}
	}
}

// A sign-up still waiting for its email code must not be overwritten by another
// registration of the same username; once the code window has passed it can be reclaimed.
func TestRegister_UnverifiedSignupIsReservedWhileCodeIsValid(t *testing.T) {
	store := setupTestStore(t)
	enableTestSMTP(store)
	captureAuthMail(t)
	handler := NewSessionHandler(store, nil)

	register := func(email, password, ip string) int {
		ctx := makeFastHTTPCtx("POST", "/api/session/register", map[string]string{
			"username": "frank", "email": email, "password": password,
		}, ip)
		handler.register(ctx)
		return ctx.Response.StatusCode()
	}

	if code := register("frank@example.com", "OwnerPassword123!", "10.60.0.1"); code != http.StatusOK {
		t.Fatalf("first sign-up: expected 200, got %d", code)
	}
	for i, email := range []string{"attacker@example.com", "frank@example.com"} {
		if code := register(email, "AttackerPassword123!", fmt.Sprintf("10.60.1.%d", i+1)); code != http.StatusConflict {
			t.Fatalf("overwrite with %s while code is valid: expected 409, got %d", email, code)
		}
	}
	user, _ := store.GetUserByUsername(nil, "frank")
	if ok, _ := encrypt.CompareHash(user.Password, "OwnerPassword123!"); !ok || user.Email != "frank@example.com" {
		t.Fatalf("pending sign-up was modified: email=%s", user.Email)
	}

	user.UpdatedAt = time.Now().Add(-passwordResetOTPTTL - time.Minute)
	_ = store.UpdateUser(nil, user)
	if code := register("newowner@example.com", "NewOwnerPassword123!", "10.60.2.1"); code != http.StatusOK {
		t.Fatalf("abandoned sign-up should be reclaimable after the code window, got %d", code)
	}
}

func TestClientIPAddress_IgnoresSpoofedForwardedFor(t *testing.T) {
	t.Setenv("TRUST_PROXY_HEADERS", "1")
	t.Setenv("TRUSTED_PROXIES", "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12")
	newCtx := func(xff string) *fasthttp.RequestCtx {
		ctx := &fasthttp.RequestCtx{}
		ctx.Init(&fasthttp.Request{}, &net.TCPAddr{IP: net.ParseIP("172.18.0.2"), Port: 443}, nil)
		ctx.Request.Header.Set("X-Forwarded-For", xff)
		return ctx
	}
	cases := map[string]string{
		"203.0.113.9":                         "203.0.113.9",
		"127.0.0.1, 203.0.113.9":              "203.0.113.9",
		"1.2.3.4, 203.0.113.9":                "203.0.113.9",
		"127.0.0.1, 10.0.0.5":                 "10.0.0.5",
		"198.51.100.7, 203.0.113.9, 10.0.0.1": "203.0.113.9",
	}
	for xff, want := range cases {
		if got := clientIPAddress(newCtx(xff)); got != want {
			t.Errorf("XFF %q: got %q, want %q", xff, got, want)
		}
	}
}

// The bootstrap admin session must survive the session check when no explicit admin
// username is configured (login names that session "admin").
func TestCheckSession_BootstrapAdminWithoutUsername(t *testing.T) {
	store := setupTestStore(t)
	pw, _ := encrypt.Hash("AdminPass123!")
	_ = store.UpdateAuthConfig(nil, &configstore.AuthConfig{IsEnabled: true, AdminPassword: schemas.NewSecretVar(pw)})
	_ = store.CreateSession(nil, &tables.SessionsTable{
		Token: "boot-token", Username: "admin", Role: "admin",
		ExpiresAt: time.Now().Add(time.Hour), CreatedAt: time.Now(), UpdatedAt: time.Now(),
	})
	ctx := makeFastHTTPCtx("GET", "/api/config", nil, "10.50.0.1")
	if got := checkSession(ctx, store, "boot-token"); got != sessionOK {
		t.Fatalf("expected bootstrap admin session to be valid, got %v", got)
	}
}

func TestAPIMiddleware_AllowsLoginWhenAuthConfigNil(t *testing.T) {
	// Regression: public login must not 401 when in-memory authConfig is nil/disabled.
	// Production showed Unauthorized on /api/session/login before whitelist ran.
	store := setupTestStore(t)
	am, err := InitAuthMiddleware(store, nil, nil)
	if err != nil {
		t.Fatalf("InitAuthMiddleware failed: %v", err)
	}
	am.UpdateAuthConfig(nil) // simulate missing/disabled in-memory auth

	called := false
	chain := am.APIMiddleware()(func(ctx *fasthttp.RequestCtx) {
		called = true
		ctx.SetStatusCode(fasthttp.StatusOK)
		_, _ = ctx.WriteString(`{"ok":true}`)
	})
	loginCtx := makeFastHTTPCtx("POST", "/api/session/login", map[string]string{"username": "x", "password": "y"}, "203.0.113.50")
	chain(loginCtx)
	if !called || loginCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("expected login whitelist to pass with nil authConfig, got status=%d called=%v body=%s",
			loginCtx.Response.StatusCode(), called, string(loginCtx.Response.Body()))
	}

	healthCtx := makeFastHTTPCtx("GET", "/health", nil, "203.0.113.50")
	called = false
	chain(healthCtx)
	if !called || healthCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("expected /health whitelist to pass with nil authConfig, got status=%d called=%v",
			healthCtx.Response.StatusCode(), called)
	}
}

func TestAPIMiddleware_AllowsReviewAndLogoutWithoutCookie(t *testing.T) {
	_ = os.Setenv("PASSWORD_RESET_SECRET", "super-secret-key-that-is-at-least-32-chars-long!")
	store := setupTestStore(t)
	handler := NewSessionHandler(store, nil)
	am, err := InitAuthMiddleware(store, nil, nil)
	if err != nil {
		t.Fatalf("InitAuthMiddleware failed: %v", err)
	}
	// Simulate server.go ordering: APIMiddleware -> RBACMiddleware -> handler
	fullReview := am.APIMiddleware()(RBACMiddleware(store)(handler.reviewRegistrationByToken))

	hashed, _ := encrypt.Hash("Pass1234!")
	userID := uuid.NewString()
	_ = store.CreateUser(nil, &tables.TableUser{
		ID:        userID,
		Username:  "pending_review_user",
		Email:     "pending_review@example.com",
		Password:  hashed,
		Role:      "user",
		Status:    tables.UserStatusPending,
		CreatedAt: time.Now(),
		UpdatedAt: time.Now(),
	})
	tok, err := issueRegistrationReviewToken(userID, "approve")
	if err != nil {
		t.Fatalf("issue token: %v", err)
	}

	revCtx := makeFastHTTPCtx("GET", "/api/session/users/review?token="+url.QueryEscape(tok), nil, "203.0.113.10")
	fullReview(revCtx)
	if revCtx.Response.StatusCode() != http.StatusOK {
		t.Fatalf("review link through APIMiddleware+RBACMiddleware: expected 200, got %d (%s)", revCtx.Response.StatusCode(), string(revCtx.Response.Body()))
	}

	logoutChain := am.APIMiddleware()(RBACMiddleware(store)(handler.logout))
	logoutCtx := makeFastHTTPCtx("POST", "/api/session/logout", nil, "203.0.113.10")
	logoutCtx.Request.Header.SetCookie("token", "expired-or-missing-token")
	logoutChain(logoutCtx)
	if logoutCtx.Response.StatusCode() != http.StatusOK {
		t.Fatalf("logout with expired cookie through middleware: expected 200, got %d (%s)", logoutCtx.Response.StatusCode(), string(logoutCtx.Response.Body()))
	}
	if setCookie := string(logoutCtx.Response.Header.Peek("Set-Cookie")); !strings.Contains(setCookie, "token=;") {
		t.Errorf("expected Set-Cookie clearing token on logout, got %q", setCookie)
	}

	// Expired session cookie on a custom whitelisted /api/* route must be ignored by RBACMiddleware
	am.UpdateWhitelistedRoutes([]string{"/api/public-hook"})
	_ = store.CreateUser(nil, &tables.TableUser{
		ID: uuid.NewString(), Username: "expired_must_change", Email: "exp@example.com",
		Password: hashed, Role: "user", Status: tables.UserStatusApproved,
		MustChangePassword: true, CreatedAt: time.Now(), UpdatedAt: time.Now(),
	})
	_ = store.CreateSession(nil, &tables.SessionsTable{
		Token: "expired-tok-rbac", Username: "expired_must_change", Role: "user",
		ExpiresAt: time.Now().Add(-time.Hour), CreatedAt: time.Now().Add(-2 * time.Hour), UpdatedAt: time.Now().Add(-2 * time.Hour),
	})
	okCalled := false
	hookChain := am.APIMiddleware()(RBACMiddleware(store)(func(ctx *fasthttp.RequestCtx) {
		okCalled = true
		ctx.SetStatusCode(fasthttp.StatusOK)
	}))
	hookCtx := makeFastHTTPCtx("POST", "/api/public-hook", nil, "203.0.113.10")
	hookCtx.Request.Header.SetCookie("token", "expired-tok-rbac")
	hookChain(hookCtx)
	if !okCalled || hookCtx.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("expected custom whitelisted route with expired cookie to pass RBACMiddleware, got status=%d called=%v", hookCtx.Response.StatusCode(), okCalled)
	}
}

func TestAuthCache_InvalidatedOnResetAndFlush(t *testing.T) {
	_ = os.Setenv("PASSWORD_RESET_SECRET", "super-secret-key-that-is-at-least-32-chars-long!")
	store := setupTestStore(t)
	handler := NewSessionHandler(store, nil)
	hashed, _ := encrypt.Hash("OldPass123!")
	_ = store.CreateUser(nil, &tables.TableUser{
		ID: uuid.NewString(), Username: "cache_user", Email: "cache_user@example.com",
		Password: hashed, Role: "user", Status: tables.UserStatusApproved,
		CreatedAt: time.Now(), UpdatedAt: time.Now(),
	})

	loginCtx := makeFastHTTPCtx("POST", "/api/session/login", map[string]string{
		"username": "cache_user", "password": "OldPass123!",
	}, "10.70.0.1")
	handler.login(loginCtx)
	tok, _ := extractResponseCookie(loginCtx, "token")
	if tok == "" {
		t.Fatal("expected login token")
	}

	// Populate AuthCache via checkSession
	checkCtx := makeFastHTTPCtx("GET", "/api/prompt-repo", nil, "10.70.0.1")
	if res := checkSession(checkCtx, store, tok); res != sessionOK {
		t.Fatalf("expected initial checkSession=sessionOK, got %v", res)
	}
	if _, hit := GetAuthCache().GetSession(tok); !hit {
		t.Fatal("expected AuthCache hit before reset")
	}

	fpCtx := makeFastHTTPCtx("POST", "/api/session/forgot-password", map[string]string{"email": "cache_user@example.com"}, "10.70.0.1")
	handler.forgotPassword(fpCtx)
	otpRow, _ := store.GetLatestPasswordResetOTP(nil, "cache_user")
	resetToken, err := issuePasswordResetToken(otpRow.ID, "cache_user", "cache_user@example.com")
	if err != nil {
		t.Fatalf("issuePasswordResetToken: %v", err)
	}
	rpCtx := makeFastHTTPCtx("POST", "/api/session/reset-password", map[string]string{
		"email": "cache_user@example.com", "reset_token": resetToken, "new_password": "NewStrongPass123!",
	}, "10.70.0.1")
	handler.resetPassword(rpCtx)
	if rpCtx.Response.StatusCode() != http.StatusOK {
		t.Fatalf("resetPassword failed: %d %s", rpCtx.Response.StatusCode(), string(rpCtx.Response.Body()))
	}

	if _, hit := GetAuthCache().GetSession(tok); hit {
		t.Fatal("expected AuthCache entry to be evicted immediately after resetPassword")
	}
	if res := checkSession(checkCtx, store, tok); res != sessionInvalid {
		t.Fatalf("expected stale session to be rejected after resetPassword, got %v", res)
	}

	// Also verify FlushSessions clears RAM cache
	GetAuthCache().SetSession("dummy-flush-tok", &tables.SessionsTable{Token: "dummy-flush-tok", Username: "x", Role: "user", ExpiresAt: time.Now().Add(time.Minute)}, nil, false, time.Minute)
	GetAuthCache().FlushSessions()
	if _, hit := GetAuthCache().GetSession("dummy-flush-tok"); hit {
		t.Fatal("expected FlushSessions to clear AuthCache")
	}
}

func TestChangeTemporaryPassword_RotatesTokenAndEnforcesLength(t *testing.T) {
	store := setupTestStore(t)
	handler := NewSessionHandler(store, nil)
	hashed, _ := encrypt.Hash("TempPass123!")
	_ = store.CreateUser(nil, &tables.TableUser{
		ID: uuid.NewString(), Username: "temp_rot_user", Email: "temprot@example.com",
		Password: hashed, Role: "user", Status: tables.UserStatusApproved,
		MustChangePassword: true, CreatedAt: time.Now(), UpdatedAt: time.Now(),
	})

	loginCtx := makeFastHTTPCtx("POST", "/api/session/login", map[string]string{
		"username": "temp_rot_user", "password": "TempPass123!",
	}, "10.71.0.1")
	handler.login(loginCtx)
	oldTok, _ := extractResponseCookie(loginCtx, "token")
	if oldTok == "" {
		t.Fatal("expected temp-password session token")
	}

	// Over-length (>128) rejected
	tooLong := strings.Repeat("Aa1!", 33) // 132 chars
	badCtx := makeFastHTTPCtx("POST", "/api/session/change-temporary-password", map[string]string{
		"new_password": tooLong, "confirm_password": tooLong,
	}, "10.71.0.1")
	badCtx.Request.Header.SetCookie("token", oldTok)
	handler.changeTemporaryPassword(badCtx)
	if badCtx.Response.StatusCode() != http.StatusBadRequest {
		t.Fatalf("expected 400 for >128 char password, got %d", badCtx.Response.StatusCode())
	}

	// Valid change rotates session token cleanly
	okCtx := makeFastHTTPCtx("POST", "/api/session/change-temporary-password", map[string]string{
		"new_password": "PermPassword123!", "confirm_password": "PermPassword123!",
	}, "10.71.0.1")
	okCtx.Request.Header.SetCookie("token", oldTok)
	handler.changeTemporaryPassword(okCtx)
	if okCtx.Response.StatusCode() != http.StatusOK {
		t.Fatalf("changeTemporaryPassword failed: %d %s", okCtx.Response.StatusCode(), string(okCtx.Response.Body()))
	}
	newTok, _ := extractResponseCookie(okCtx, "token")
	if newTok == "" || newTok == oldTok {
		t.Fatalf("expected rotated session cookie token != %q, got %q", oldTok, newTok)
	}
	if oldSess, _ := store.GetSession(nil, oldTok); oldSess != nil {
		t.Fatal("expected old pre-password-change token to be revoked")
	}
	if newSess, _ := store.GetSession(nil, newTok); newSess == nil {
		t.Fatal("expected rotated token to exist in store")
	}
}

func TestUnblockUser_ClearsDBLockout_AndQuietDecay_AndDeletedUserSession(t *testing.T) {
	store := setupTestStore(t)
	handler := NewSessionHandler(store, nil)
	adminTok := getAdminSessionToken(t, handler)

	hashed, _ := encrypt.Hash("UserPass123!")
	userID := uuid.NewString()
	_ = store.CreateUser(nil, &tables.TableUser{
		ID: userID, Username: "locked_blocked", Email: "lb@example.com",
		Password: hashed, Role: "user", Status: tables.UserStatusApproved,
		CreatedAt: time.Now(), UpdatedAt: time.Now(),
	})

	// Lock account via 3 bad passwords, then block + unblock by admin
	for i := 0; i < loginMaxFailedAttempts; i++ {
		loginStatus(handler, "locked_blocked", "WrongPass1!", fmt.Sprintf("10.72.0.%d", i+1))
	}
	blockCtx := makeFastHTTPCtx("POST", "/api/session/users/"+userID+"/block", nil, "192.168.1.1")
	blockCtx.SetUserValue("id", userID)
	blockCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	handler.blockUser(blockCtx)
	if blockCtx.Response.StatusCode() != http.StatusOK {
		t.Fatalf("blockUser failed: %d %s", blockCtx.Response.StatusCode(), string(blockCtx.Response.Body()))
	}

	unblockCtx := makeFastHTTPCtx("POST", "/api/session/users/"+userID+"/unblock", nil, "192.168.1.1")
	unblockCtx.SetUserValue("id", userID)
	unblockCtx.Request.Header.Set("Authorization", "Bearer "+adminTok)
	handler.unblockUser(unblockCtx)
	if unblockCtx.Response.StatusCode() != http.StatusOK {
		t.Fatalf("unblockUser failed: %d %s", unblockCtx.Response.StatusCode(), string(unblockCtx.Response.Body()))
	}
	if code := loginStatus(handler, "locked_blocked", "UserPass123!", "10.72.1.1"); code != http.StatusOK {
		t.Fatalf("expected unblocked user to sign in immediately even if previously locked in DB, got %d", code)
	}

	// Verify deleted DB user session reports has_valid_token=false in isAuthEnabled
	loginTok, _ := extractResponseCookie(func() *fasthttp.RequestCtx {
		c := makeFastHTTPCtx("POST", "/api/session/login", map[string]string{"username": "locked_blocked", "password": "UserPass123!"}, "10.72.1.2")
		handler.login(c)
		return c
	}(), "token")
	_ = store.DeleteUser(nil, userID)
	authCtx := makeFastHTTPCtx("GET", "/api/session/is-auth-enabled", nil, "10.72.1.2")
	authCtx.Request.Header.SetCookie("token", loginTok)
	handler.isAuthEnabled(authCtx)
	var authResp map[string]any
	_ = json.Unmarshal(authCtx.Response.Body(), &authResp)
	if authResp["has_valid_token"] != false {
		t.Fatalf("expected deleted user token to report has_valid_token=false, got %v", authResp["has_valid_token"])
	}

	// Verify recordLoginFailure resets old failed count after loginLockoutDuration quiet window
	oldFail := time.Now().Add(-loginLockoutDuration - time.Minute)
	_ = store.UpsertLoginLockout(nil, &tables.TableLoginLockout{
		UsernameKey: "decay_user", FailedCount: 2, LastFailedAt: &oldFail,
	})
	if locked, _ := recordLoginFailure(store, nil, "decay_user"); locked {
		t.Fatal("expected failure after >20m quiet period not to lock on first new typo")
	}
	clearAccountLockouts(store, nil, "decay_user")
}

func TestIsSuperAdmin_OpenAuthLoopback_And_RegisterCaseHold(t *testing.T) {
	store := setupTestStore(t)
	_ = store.UpdateAuthConfig(nil, &configstore.AuthConfig{IsEnabled: false})
	handler := NewSessionHandler(store, nil)

	loopCtx := makeFastHTTPCtx("POST", "/api/session/users", map[string]any{
		"username": "second_admin", "email": "admin2@example.com", "password": "AdminPass123!", "role": "admin",
	}, "127.0.0.1")
	handler.createUser(loopCtx)
	if loopCtx.Response.StatusCode() != http.StatusOK {
		t.Fatalf("expected create admin in open-auth loopback mode to succeed, got %d (%s)", loopCtx.Response.StatusCode(), string(loopCtx.Response.Body()))
	}

	// Re-enable auth + SMTP and verify case-insensitive unverified registration resend hold works
	_ = store.UpdateAuthConfig(nil, &configstore.AuthConfig{IsEnabled: true})
	enableTestSMTP(store)
	mails := captureAuthMail(t)

	reg1 := makeFastHTTPCtx("POST", "/api/session/register", map[string]string{
		"username": "AliceCase", "email": "alicecase@example.com", "password": "StrongPass123!",
	}, "10.73.0.1")
	handler.register(reg1)
	if reg1.Response.StatusCode() != http.StatusOK {
		t.Fatalf("initial unverified registration failed: %d %s", reg1.Response.StatusCode(), string(reg1.Response.Body()))
	}
	reg2 := makeFastHTTPCtx("POST", "/api/session/register", map[string]string{
		"username": "alicecase", "email": "alicecase@example.com", "password": "StrongPass123!",
	}, "10.73.0.2")
	handler.register(reg2)
	if reg2.Response.StatusCode() != http.StatusOK {
		t.Fatalf("expected different-case unverified owner retry to succeed instead of false 409, got %d (%s)", reg2.Response.StatusCode(), string(reg2.Response.Body()))
	}

	sentBefore := len(*mails)
	resend1 := makeFastHTTPCtx("POST", "/api/session/register/resend", map[string]string{"username": "AliceCase"}, "10.73.0.3")
	handler.resendRegistrationCode(resend1)
	resend2 := makeFastHTTPCtx("POST", "/api/session/register/resend", map[string]string{"username": "alicecase"}, "10.73.0.4")
	handler.resendRegistrationCode(resend2)
	if len(*mails) > sentBefore+1 {
		t.Fatalf("expected case-insensitive resend cooldown to allow at most 1 resend, sent %d", len(*mails)-sentBefore)
	}
}
