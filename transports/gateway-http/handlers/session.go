package handlers

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"net/mail"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/fasthttp/router"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

// SessionHandler manages HTTP requests for session operations
type SessionHandler struct {
	configStore     configstore.ConfigStore
	wsTicketStore   *WSTicketStore
	userGovernance  UserGovernanceSyncer
	promptLifecycle *PromptLifecycleManager
}

// SetPromptCacheReloader attaches an optional prompts plugin cache reloader to user lifecycle sync.
func (h *SessionHandler) SetPromptCacheReloader(reloader PromptCacheReloader) {
	if h != nil && h.promptLifecycle != nil {
		h.promptLifecycle.SetCacheReloader(reloader)
	}
}
// Optional userGovernance syncs Users.Budget into the live governance meter.
func NewSessionHandler(configStore configstore.ConfigStore, wsTicketStore *WSTicketStore, userGovernance ...UserGovernanceSyncer) *SessionHandler {
	h := &SessionHandler{
		configStore:     configStore,
		wsTicketStore:   wsTicketStore,
		promptLifecycle: NewPromptLifecycleManager(configStore),
	}
	if len(userGovernance) > 0 {
		h.userGovernance = userGovernance[0]
	}
	// Validate PASSWORD_RESET_SECRET at startup — automatically falls back to GATEWAY_ENCRYPTION_KEY if unset.
	if secret := strings.TrimSpace(os.Getenv("PASSWORD_RESET_SECRET")); len(secret) < 32 {
		if encKey := strings.TrimSpace(gatewayEnv("ENCRYPTION_KEY")); len(encKey) < 16 {
			logger.Warn("PASSWORD_RESET_SECRET is missing or shorter than 32 characters — password reset via OTP will return 500 errors. Set this env var or GATEWAY_ENCRYPTION_KEY to enable the feature.")
		}
	}
	return h
}

var (
	resetTokenSecretKey []byte
	resetTokenOnce      sync.Once
	resetTokenInitErr   error
)

const (
	maxOTPAttempts                 = 5
	forgotPasswordCooldown         = 2 * time.Minute
	maxForgotPasswordPerHourTarget = 5
	maxForgotPasswordPerHourIP     = 10
	maxRegistrationsPerHour        = 25
	maxDemoRequestsPerHour         = 10
	maxDemoNameLen                 = 120
	maxDemoCompanyLen              = 160
	maxDemoNotesLen                = 2000
)

type passwordResetTokenClaims struct {
	OTPID    uint   `json:"oid"`
	Username string `json:"usr"`
	Email    string `json:"eml"`
	Exp      int64  `json:"exp"`
}

func getResetTokenSecretKey() ([]byte, error) {
	resetTokenOnce.Do(func() {
		secret := strings.TrimSpace(os.Getenv("PASSWORD_RESET_SECRET"))
		if len(secret) < 32 {
			if guardSecret := strings.TrimSpace(gatewayEnv("GUARD_SECRET")); len(guardSecret) >= 16 {
				secret = guardSecret + "-password-reset-token-fallback-key-32b"
			} else if encKey := strings.TrimSpace(gatewayEnv("ENCRYPTION_KEY")); len(encKey) >= 16 {
				secret = encKey + "-password-reset-token-fallback-key-32b"
			}
		}
		if len(secret) < 32 {
			resetTokenInitErr = errors.New("PASSWORD_RESET_SECRET must be set to at least 32 characters")
			return
		}
		h := sha256.Sum256([]byte(secret + "_pwd_reset_salt_v1"))
		resetTokenSecretKey = h[:]
	})
	if resetTokenInitErr != nil {
		return nil, resetTokenInitErr
	}
	if len(resetTokenSecretKey) == 0 {
		return nil, errors.New("PASSWORD_RESET_SECRET is not configured")
	}
	return resetTokenSecretKey, nil
}

func issuePasswordResetToken(otpID uint, username, email string) (string, error) {
	key, err := getResetTokenSecretKey()
	if err != nil {
		return "", err
	}
	claims := passwordResetTokenClaims{
		OTPID:    otpID,
		Username: username,
		Email:    email,
		Exp:      time.Now().Add(10 * time.Minute).Unix(),
	}
	data, err := json.Marshal(claims)
	if err != nil {
		return "", err
	}
	payloadB64 := base64.RawURLEncoding.EncodeToString(data)
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(payloadB64))
	sigB64 := base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	return payloadB64 + "." + sigB64, nil
}

func verifyPasswordResetToken(tokenStr string) (*passwordResetTokenClaims, error) {
	key, err := getResetTokenSecretKey()
	if err != nil {
		return nil, err
	}
	parts := strings.Split(tokenStr, ".")
	if len(parts) != 2 {
		return nil, errors.New("malformed reset token")
	}
	payloadB64, sigB64 := parts[0], parts[1]
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(payloadB64))
	expectedSig := mac.Sum(nil)
	actualSig, err := base64.RawURLEncoding.DecodeString(sigB64)
	if err != nil || !hmac.Equal(expectedSig, actualSig) {
		return nil, errors.New("invalid token signature")
	}
	data, err := base64.RawURLEncoding.DecodeString(payloadB64)
	if err != nil {
		return nil, errors.New("invalid token payload")
	}
	var claims passwordResetTokenClaims
	if err := json.Unmarshal(data, &claims); err != nil {
		return nil, errors.New("invalid claims format")
	}
	if time.Now().Unix() > claims.Exp {
		return nil, errors.New("reset token has expired")
	}
	return &claims, nil
}

// normalizeUserRole accepts admin/user or a custom RBAC role that exists in the workspace store.
// Returns ("", false) when the role is invalid so callers can 400 instead of silently coercing to "user".
func (h *SessionHandler) normalizeUserRole(ctx *fasthttp.RequestCtx, role string) (string, bool) {
	role = strings.TrimSpace(role)
	if role == "" {
		return "user", true
	}
	if role == "admin" || role == "user" {
		return role, true
	}
	ws, ok := configstore.AsWorkspaceStore(h.configStore)
	if !ok || ws == nil {
		return "", false
	}
	_ = ws.EnsureRBACRoles(ctx)
	rows, err := ws.ListRBACRoles(ctx)
	if err != nil {
		return "", false
	}
	for _, row := range rows {
		if strings.EqualFold(strings.TrimSpace(row.Name), role) {
			return row.Name, true
		}
	}
	return "", false
}

// RegisterRoutes registers the session-related routes
func (h *SessionHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	r.POST("/api/session/login", lib.ChainMiddlewares(h.login, middlewares...))
	r.POST("/api/session/logout", lib.ChainMiddlewares(h.logout, middlewares...))
	r.GET("/api/session/is-auth-enabled", lib.ChainMiddlewares(h.isAuthEnabled, middlewares...))
	r.POST("/api/session/ws-ticket", lib.ChainMiddlewares(h.issueWSTicket, middlewares...))
	r.POST("/api/session/register", lib.ChainMiddlewares(h.register, middlewares...))
	r.POST("/api/session/register/verify", lib.ChainMiddlewares(h.verifyRegistration, middlewares...))
	r.POST("/api/session/register/resend", lib.ChainMiddlewares(h.resendRegistrationCode, middlewares...))
	r.POST("/api/session/register/set-password", lib.ChainMiddlewares(h.setRegistrationPassword, middlewares...))
	r.POST("/api/session/forgot-password", lib.ChainMiddlewares(h.forgotPassword, middlewares...))
	r.POST("/api/session/verify-otp", lib.ChainMiddlewares(h.verifyOTP, middlewares...))
	r.POST("/api/session/reset-password", lib.ChainMiddlewares(h.resetPassword, middlewares...))
	r.POST("/api/session/forgot-username", lib.ChainMiddlewares(h.forgotUsername, middlewares...))
	r.POST("/api/session/schedule-demo", lib.ChainMiddlewares(h.scheduleDemo, middlewares...))
	r.GET("/api/session/teams", lib.ChainMiddlewares(h.listSignupTeams, middlewares...))
	r.GET("/api/session/users", lib.ChainMiddlewares(h.getUsers, middlewares...))
	r.GET("/api/session/users/quota", lib.ChainMiddlewares(h.getProductUserQuota, middlewares...))
	r.POST("/api/session/users", lib.ChainMiddlewares(h.createUser, middlewares...))
	r.PUT("/api/session/users/{id}", lib.ChainMiddlewares(h.updateUser, middlewares...))
	r.DELETE("/api/session/users/{id}", lib.ChainMiddlewares(h.deleteUser, middlewares...))
	r.POST("/api/session/users/{id}/approve", lib.ChainMiddlewares(h.approveUser, middlewares...))
	r.POST("/api/session/users/{id}/reject", lib.ChainMiddlewares(h.rejectUser, middlewares...))
	r.POST("/api/session/users/{id}/block", lib.ChainMiddlewares(h.blockUser, middlewares...))
	r.POST("/api/session/users/{id}/unblock", lib.ChainMiddlewares(h.unblockUser, middlewares...))
	// Signed Accept/Deny links from admin notification email (token auth; no session required).
	r.GET("/api/session/users/review", lib.ChainMiddlewares(h.reviewRegistrationByToken, middlewares...))
	r.POST("/api/session/change-temporary-password", lib.ChainMiddlewares(h.changeTemporaryPassword, middlewares...))
}

// isAuthEnabled handles GET /api/session/is-auth-enabled - Check if auth is enabled
func (h *SessionHandler) isAuthEnabled(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendJSON(ctx, map[string]any{
			"is_auth_enabled": false,
			"has_valid_token": false,
			"auth_type":       "none",
			"role":            "",
			"username":        "",
		})
		return
	}
	authConfig, err := h.configStore.GetAuthConfig(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get auth config: %v", err))
		return
	}
	if authConfig == nil {
		SendJSON(ctx, map[string]any{
			"is_auth_enabled": false,
			"has_valid_token": false,
			"auth_type":       "none",
			"role":            "",
			"username":        "",
		})
		return
	}
	// Check if the header has a token and is valid (Authorization header or cookie)
	token := ""
	if authHeader := string(ctx.Request.Header.Peek("Authorization")); strings.HasPrefix(authHeader, "Bearer ") {
		token = strings.TrimPrefix(authHeader, "Bearer ")
	}
	if token == "" {
		token = string(ctx.Request.Header.Cookie("token"))
	}
	hasValidToken := false
	role := ""
	username := ""
	email := ""
	userID := ""
	allowedSections := ""
	userBudget := 0.0
	budgetUsage := 0.0
	userRateLimit := 0
	var rateLimitUsage int64
	var tokenUsage int64
	var requestUsage int64
	var tokenMaxLimit *int64
	var requestMaxLimit *int64
	var tokenResetDuration *string
	var requestResetDuration *string
	mustChangePassword := false
	if token != "" {
		session, err := h.configStore.GetSession(ctx, token)
		if err == nil && session != nil && session.ExpiresAt.After(time.Now()) {
			adminName, _ := h.getAdminCredentials(ctx)
			hasValidToken = true
			role = session.Role
			username = session.Username
			if username != "" {
				if dbUser, err := h.configStore.GetUserByUsername(ctx, username); err == nil && dbUser != nil {
					if !dbUser.IsApproved() {
						hasValidToken = false
						role = ""
						username = ""
					} else {
						mustChangePassword = dbUser.MustChangePassword
						allowedSections = effectiveAllowedSections(ctx, h.configStore, dbUser)
						email = dbUser.Email
						userID = dbUser.ID
						userBudget = dbUser.Budget
						userRateLimit = dbUser.RateLimit
						if dbUser.BudgetID != nil && *dbUser.BudgetID != "" {
							budgetFound := false
							if h.userGovernance != nil {
								if usage, ok := h.userGovernance.GetBudgetUsage(ctx, *dbUser.BudgetID); ok {
									budgetUsage = usage
									budgetFound = true
								}
							}
							if b, err := h.configStore.GetBudget(ctx, *dbUser.BudgetID); err == nil && b != nil {
								if !budgetFound {
									budgetUsage = b.CurrentUsage
								}
								if tables.IsCalendarAlignableDuration(b.ResetDuration) && tables.GetCalendarPeriodStart(b.ResetDuration, time.Now()).After(b.LastReset) {
									budgetUsage = 0
								}
							}
						}
						if dbUser.RateLimitID != nil && *dbUser.RateLimitID != "" {
							var rl *tables.TableRateLimit
							if getter, ok := h.userGovernance.(interface {
								GetRateLimitUsage(ctx context.Context, rateLimitID string) (*tables.TableRateLimit, bool)
							}); ok {
								if live, ok := getter.GetRateLimitUsage(ctx, *dbUser.RateLimitID); ok && live != nil {
									rl = live
								}
							}
							if rl == nil {
								if dbRL, err := h.configStore.GetRateLimit(ctx, *dbUser.RateLimitID); err == nil && dbRL != nil {
									rl = dbRL
								}
							}
							if rl != nil {
								tokenUsage = rl.TokenCurrentUsage
								requestUsage = rl.RequestCurrentUsage
								rateLimitUsage = rl.RequestCurrentUsage
								tokenMaxLimit = rl.TokenMaxLimit
								requestMaxLimit = rl.RequestMaxLimit
								tokenResetDuration = rl.TokenResetDuration
								requestResetDuration = rl.RequestResetDuration
							}
						}
					}
				} else if !strings.EqualFold(strings.TrimSpace(username), adminName) {
					hasValidToken = false
					role = ""
					username = ""
				}
			}
		}
	}
	SendJSON(ctx, map[string]any{
		"is_auth_enabled":                   authConfig.IsEnabled,
		"has_valid_token":                   hasValidToken,
		"auth_type":                         dashboardAuthType(authConfig.IsEnabled),
		"role":                              role,
		"username":                          username,
		"email":                             email,
		"user_id":                           userID,
		"allowed_sections":                  allowedSections,
		"budget":                            userBudget,
		"budget_current_usage":              budgetUsage,
		"rate_limit":                        userRateLimit,
		"rate_limit_current_usage":          rateLimitUsage,
		"token_current_usage":               tokenUsage,
		"request_current_usage":             requestUsage,
		"rate_limit_token_max_limit":        tokenMaxLimit,
		"rate_limit_request_max_limit":      requestMaxLimit,
		"rate_limit_token_reset_duration":   tokenResetDuration,
		"rate_limit_request_reset_duration": requestResetDuration,
		"must_change_password":              mustChangePassword,
	})
}

// dashboardAuthType reports the dashboard session auth mode for frontend flows.
func dashboardAuthType(isEnabled bool) string {
	if isEnabled {
		return "password"
	}
	return "none"
}

// recordAuthAudit logs authentication lifecycle events (login/logout) to the workspace audit trail.
func (h *SessionHandler) recordAuthAudit(ctx *fasthttp.RequestCtx, action, outcome, username, path string, start time.Time) {
	if ws, ok := configstore.AsWorkspaceStore(h.configStore); ok && ws != nil {
		initiator := strings.TrimSpace(username)
		if initiator == "" {
			initiator = "unknown"
		}
		target := "User: " + initiator
		if initiator == "unknown" {
			target = "Authentication"
		}
		_ = ws.CreateAuditLog(ctx, &tables.TableAuditLog{
			Action:     action,
			Outcome:    outcome,
			Initiator:  initiator,
			Target:     target,
			Method:     "POST",
			Path:       path,
			IP:         ctx.RemoteIP().String(),
			DurationMs: time.Since(start).Milliseconds(),
			CreatedAt:  time.Now().UTC(),
		})
	}
}

// getAdminCredentials returns the bootstrap super admin username and email.
func (h *SessionHandler) getAdminCredentials(ctx *fasthttp.RequestCtx) (adminUsername, adminEmail string) {
	return adminCredentialsFromStore(ctx, h.configStore)
}

// isUserLookupMiss is a missing account. Any other error is a database failure.
func isUserLookupMiss(err error) bool {
	return errors.Is(err, configstore.ErrNotFound) || errors.Is(err, gorm.ErrRecordNotFound)
}

// isMatchingAdminIdentity checks whether an entered identifier (username or email)
// corresponds to the built-in super admin account.
func isMatchingAdminIdentity(identity, adminUsername, adminEmail string) bool {
	identity = strings.TrimSpace(identity)
	if identity == "" {
		return false
	}
	if adminUsername != "" && strings.EqualFold(identity, adminUsername) {
		return true
	}
	if adminEmail != "" && strings.EqualFold(identity, adminEmail) {
		return true
	}
	if strings.EqualFold(identity, "admin") {
		return true
	}
	return false
}

// login handles POST /api/session/login - Login a user
func (h *SessionHandler) login(ctx *fasthttp.RequestCtx) {
	start := time.Now()
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusForbidden, "Authentication is not enabled")
		return
	}
	payload := struct {
		Username string `json:"username"`
		Password string `json:"password"`
	}{}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}

	// Get auth config
	authConfig, err := h.configStore.GetAuthConfig(ctx)
	if err != nil {
		logger.Error("login: failed to load auth config: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Sign-in is temporarily unavailable. Try again shortly.")
		return
	}

	// Check if auth is enabled
	if authConfig == nil || !authConfig.IsEnabled {
		SendError(ctx, fasthttp.StatusForbidden, "Authentication is not enabled")
		return
	}

	payload.Username = strings.TrimSpace(payload.Username)
	if payload.Username == "" || payload.Password == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Username and password are required")
		return
	}
	if len(payload.Username) > 128 || len(payload.Password) > 128 {
		SendError(ctx, fasthttp.StatusBadRequest, "Username or password exceeds maximum allowed length")
		return
	}
	// Reserve the attempt before any password compare, so parallel requests from one IP
	// cannot all slip under the cap. Released (deferred) after any failure is recorded.
	ipBlocked, ipRetryAfter, ipAttemptDone := beginLoginIPAttempt(h.configStore, ctx)
	defer ipAttemptDone()
	if ipBlocked {
		mins := lockoutRetryMinutes(ctx, ipRetryAfter)
		SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many login attempts from this network. Try again in about %d minutes", mins))
		return
	}

	// Held from the account's lockout check until its failure is recorded or cleared,
	// so concurrent guesses at one account are counted one by one.
	releaseAccount := func() {}
	defer func() { releaseAccount() }()

	adminName, adminEmail := h.getAdminCredentials(ctx)
	isBuiltinAdmin := isMatchingAdminIdentity(payload.Username, adminName, adminEmail)
	// The built-in admin signs in as "admin", its username or its email; all of them
	// must share one failure counter or each alias would grant a fresh set of guesses.
	lockoutKey := payload.Username
	if isBuiltinAdmin {
		lockoutKey = adminName
	}

	// Built-in Super Admin (from env / Security settings) is exempt from account lockout
	// to prevent denial-of-service against the platform owner. All other accounts (including
	// other admin users created in DB) remain strictly subject to the 3-attempt lockout.
	if !isBuiltinAdmin {
		releaseAccount = lockLoginAccountSet(lockoutKey)
		if locked, retryAfter, err := checkLoginLockout(h.configStore, ctx, lockoutKey); err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to check login lockout")
			return
		} else if locked {
			mins := lockoutRetryMinutes(ctx, retryAfter)
			ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
			SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many failed login attempts. Try again in about %d minutes", mins))
			return
		}
	}

	// Verify credentials
	sessionRole := "admin"
	sessionUsername := payload.Username
	notifyEmail := ""
	sessionAllowedSections := ""
	authenticated := false
	adVerifiedLogin := false // the directory confirmed the password
	var activeDBUser *tables.TableUser

	// Built-in admin ALWAYS wins over any shadowed DB user with the same username
	// (public register must not be able to lock out the bootstrap admin).
	if isBuiltinAdmin && authConfig.AdminPassword != nil {
		compare, cmpErr := encrypt.CompareHash(authConfig.AdminPassword.GetValue(), payload.Password)
		if cmpErr == nil && compare {
			sessionRole = "admin"
			sessionUsername = adminName
			authenticated = true
		} else {
			h.recordAuthAudit(ctx, "login", "failure", payload.Username, "/api/session/login", start)
			if blocked, retryAfter := recordLoginIPFailure(h.configStore, ctx); blocked {
				mins := lockoutRetryMinutes(ctx, retryAfter)
				SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many login attempts from this network. Try again in about %d minutes", mins))
				return
			}
			// Built-in Super Admin is exempt from account lockout; only per-IP brute-force limits apply.
			SendError(ctx, fasthttp.StatusUnauthorized, "Invalid username or password")
			return
		}
	}

	if !authenticated {
		dbUser, dbErr := h.configStore.GetUserByUsername(ctx, payload.Username)
		if dbErr != nil && !isUserLookupMiss(dbErr) {
			SendError(ctx, fasthttp.StatusInternalServerError, "Could not look up the account. Try again shortly.")
			return
		}
		if (dbErr != nil || dbUser == nil) && strings.Contains(payload.Username, "@") {
			byEmail, emailErr := h.configStore.GetUserByEmail(ctx, strings.ToLower(payload.Username))
			if emailErr != nil && !isUserLookupMiss(emailErr) {
				SendError(ctx, fasthttp.StatusInternalServerError, "Could not look up the account. Try again shortly.")
				return
			}
			if emailErr == nil && byEmail != nil {
				dbUser = byEmail
				dbErr = nil
			}
		}
		if dbErr == nil && dbUser != nil {
			// One lockout counter for the stored username, whatever case or alias (email) was typed.
			lockoutKey = dbUser.Username
			if !strings.EqualFold(dbUser.Username, payload.Username) {
				releaseAccount()
				releaseAccount = lockLoginAccountSet(payload.Username, lockoutKey)
			}
			for _, k := range []string{lockoutKey, payload.Username} {
				if locked, retryAfter, err := checkLoginLockout(h.configStore, ctx, k); err != nil {
					SendError(ctx, fasthttp.StatusInternalServerError, "Failed to check login lockout")
					return
				} else if locked {
					mins := lockoutRetryMinutes(ctx, retryAfter)
					ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
					SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many failed login attempts. Try again in about %d minutes", mins))
					return
				}
			}
			// Users synced from Active Directory can sign in with their domain password when the
			// administrator turned that on. The directory has no say for every other account.
			var compare bool
			var cmpErr error
			switch adLoginAttempt(ctx, h.configStore, dbUser, payload.Password) {
			case adLoginAccepted:
				compare = true
				adVerifiedLogin = true
			case adLoginRejected:
				compare = false
			default:
				compare, cmpErr = encrypt.CompareHash(dbUser.Password, payload.Password)
			}
			if cmpErr != nil || !compare {
				h.recordAuthAudit(ctx, "login", "failure", payload.Username, "/api/session/login", start)
				if blocked, retryAfter := recordLoginIPFailure(h.configStore, ctx); blocked {
					mins := lockoutRetryMinutes(ctx, retryAfter)
					SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many login attempts from this network. Try again in about %d minutes", mins))
					return
				}
				if locked, retryAfter := recordLoginFailure(h.configStore, ctx, lockoutKey); locked {
					mins := lockoutRetryMinutes(ctx, retryAfter)
					until := time.Now().Add(retryAfter)
					lockAccountIdentifiers(h.configStore, ctx, until, lockoutKey, dbUser.Email, payload.Username)
					ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
					SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many failed login attempts. Account locked for about %d minutes", mins))
					return
				}
				SendError(ctx, fasthttp.StatusUnauthorized, "Invalid username or password")
				return
			}
			if !dbUser.IsApproved() {
				// Password was correct. Pending, rejected, disabled, and unverified
				// accounts are not credential failures and must not lock the office IP.
				h.recordAuthAudit(ctx, "login", "failure", payload.Username, "/api/session/login", start)
				switch strings.ToLower(strings.TrimSpace(dbUser.Status)) {
				case tables.UserStatusPending:
					SendError(ctx, fasthttp.StatusForbidden, "Your registration is waiting for admin approval")
				case tables.UserStatusRejected:
					SendError(ctx, fasthttp.StatusForbidden, "Admin has not accepted your request")
				case tables.UserStatusDisabled:
					SendError(ctx, fasthttp.StatusForbidden, "Security Notice: Your Gateway account has been blocked by an administrator. You will not be able to sign in or access workspaces. Please contact your administrator to unblock.")
				case tables.UserStatusEmailUnverified:
					SendError(ctx, fasthttp.StatusForbidden, "Verify your email first — enter the code we emailed you on the Sign Up page")
				default:
					SendError(ctx, fasthttp.StatusUnauthorized, "Invalid username or password")
				}
				return
			}
			sessionRole = dbUser.Role
			sessionUsername = dbUser.Username
			notifyEmail = dbUser.Email
			sessionAllowedSections = effectiveAllowedSections(ctx, h.configStore, dbUser)
			authenticated = true
			activeDBUser = dbUser
		} else {
			padPasswordCompare(payload.Password)
			h.recordAuthAudit(ctx, "login", "failure", payload.Username, "/api/session/login", start)
			if blocked, retryAfter := recordLoginIPFailure(h.configStore, ctx); blocked {
				mins := lockoutRetryMinutes(ctx, retryAfter)
				SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many login attempts from this network. Try again in about %d minutes", mins))
				return
			}
			if locked, retryAfter := recordLoginFailure(h.configStore, ctx, lockoutKey); locked {
				mins := lockoutRetryMinutes(ctx, retryAfter)
				ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
				SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("Too many failed login attempts. Account locked for about %d minutes", mins))
				return
			}
			SendError(ctx, fasthttp.StatusUnauthorized, "Invalid username or password")
			return
		}
	}

	// The per-IP counter is deliberately left alone: if a success reset it, one valid
	// account would let an attacker spray passwords at every other account indefinitely.
	if activeDBUser != nil {
		clearAccountLockouts(h.configStore, ctx, lockoutKey, activeDBUser.Email, payload.Username)
	} else {
		clearAccountLockouts(h.configStore, ctx, lockoutKey, payload.Username)
	}
	// Session creation and the login-notice email need not hold up other attempts.
	releaseAccount()

	// Creating a new session with secure lifetime (24 hours default, configurable via SESSION_LIFETIME_HOURS)
	sessionDuration := time.Hour * 24
	if rawHours := strings.TrimSpace(os.Getenv("SESSION_LIFETIME_HOURS")); rawHours != "" {
		if h, err := strconv.Atoi(rawHours); err == nil && h > 0 {
			sessionDuration = time.Duration(h) * time.Hour
		}
	}
	sessionExpiresAt := time.Now().Add(sessionDuration)
	// NOTE: We intentionally do NOT wipe prior sessions on new login.
	// Deleting all sessions on every login caused automatic logouts when the same
	// user had multiple browser tabs or devices open simultaneously — the new login
	// would silently invalidate the other sessions, and those tabs would be redirected
	// to /login on the next API call.
	// Sessions are still revoked on password change/reset (CWE-613 still covered) and
	// they expire naturally after SESSION_LIFETIME_HOURS (default 24 h).
	token := uuid.New().String()
	session := &tables.SessionsTable{
		Token:     token,
		ExpiresAt: sessionExpiresAt,
		Username:  sessionUsername,
		Role:      sessionRole,
		CreatedAt: time.Now(),
		UpdatedAt: time.Now(),
	}
	if err := h.configStore.CreateSession(ctx, session); err != nil {
		logger.Error("login: failed to create session for %s: %v", sessionUsername, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Could not start your session. Try again shortly.")
		return
	}

	// Setting cookies
	cookie := fasthttp.AcquireCookie()
	defer fasthttp.ReleaseCookie(cookie)
	cookie.SetKey("token")
	cookie.SetValue(token)
	cookie.SetExpire(sessionExpiresAt)
	cookie.SetPath("/")
	cookie.SetHTTPOnly(true)
	cookie.SetSameSite(fasthttp.CookieSameSiteLaxMode)
	if cookieShouldBeSecure(ctx) {
		cookie.SetSecure(true)
	}
	ctx.Response.Header.SetCookie(cookie)

	trySendLoginNoticeEmail(h.configStore, ctx, sessionUsername, notifyEmail)
	h.recordAuthAudit(ctx, "login", "success", sessionUsername, "/api/session/login", start)

	if activeDBUser != nil && h.promptLifecycle != nil {
		h.promptLifecycle.OnUserLogin(ctx, activeDBUser)
	}

	mustChangePasswordLogin := false
	if activeDBUser != nil && activeDBUser.MustChangePassword {
		if adVerifiedLogin {
			// The password is managed in Active Directory, so there is no temporary password to replace.
			activeDBUser.MustChangePassword = false
			_ = h.configStore.UpdateUser(ctx, activeDBUser)
		} else {
			mustChangePasswordLogin = true
		}
	}

	resp := map[string]any{
		"message":              "Login successful",
		"role":                 sessionRole,
		"allowed_sections":     sessionAllowedSections,
		"must_change_password": mustChangePasswordLogin,
	}
	SendJSON(ctx, resp)
}

// logout handles POST /api/session/logout - Logout a user
func (h *SessionHandler) logout(ctx *fasthttp.RequestCtx) {
	start := time.Now()
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusForbidden, "Authentication is not enabled")
		return
	}
	// Get token from Authorization header
	token := string(ctx.Request.Header.Peek("Authorization"))
	token = strings.TrimPrefix(token, "Bearer ")

	// If no token in header, try to get from cookie
	if token == "" {
		token = string(ctx.Request.Header.Cookie("token"))
	}

	logoutUsername := "unknown"
	if token != "" {
		if sess, err := h.configStore.GetSession(ctx, token); err == nil && sess != nil {
			logoutUsername = sess.Username
		}
	}

	// clear token from cookies
	cookie := fasthttp.AcquireCookie()
	defer fasthttp.ReleaseCookie(cookie)
	cookie.SetKey("token")
	cookie.SetValue("")
	cookie.SetExpire(time.Now().Add(-time.Hour * 24 * 30))
	cookie.SetMaxAge(0)
	cookie.SetPath("/")
	cookie.SetHTTPOnly(true)
	cookie.SetSameSite(fasthttp.CookieSameSiteLaxMode)
	if cookieShouldBeSecure(ctx) {
		cookie.SetSecure(true)
	}
	ctx.Response.Header.SetCookie(cookie)

	// delete session from database if token exists
	if token != "" {
		GetAuthCache().InvalidateSession(token)
		err := h.configStore.DeleteSession(ctx, token)
		if err != nil && !errors.Is(err, configstore.ErrNotFound) {
			logger.Error("failed to delete session during logout: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to invalidate session. Please try again.")
			return
		}
	}

	if logoutUsername != "unknown" {
		h.recordAuthAudit(ctx, "logout", "success", logoutUsername, "/api/session/logout", start)
	}

	SendJSON(ctx, map[string]any{
		"message": "Logout successful",
	})
}

// issueWSTicket handles POST /api/session/ws-ticket - Issue a short-lived ticket for WebSocket auth.
// The caller must already be authenticated (via cookie or Authorization header).
// Returns a one-time-use ticket that the frontend passes as ?ticket= when opening the WebSocket.
func (h *SessionHandler) issueWSTicket(ctx *fasthttp.RequestCtx) {
	if h.wsTicketStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "WebSocket tickets are not available")
		return
	}
	sessionToken, ok := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string)
	if !ok {
		SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
		return
	}
	if sessionToken == "" {
		// This is the case where auth is not configured or not enabled
		sessionToken = "dummy-session"
	}
	ticket, err := h.wsTicketStore.Issue(sessionToken)
	if err != nil {
		logger.Error("failed to issue WS ticket: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to issue WebSocket ticket")
		return
	}
	SendJSON(ctx, map[string]any{
		"ticket": ticket,
	})
}

// extractParam extracts a path param and sends an error if missing.
func (h *SessionHandler) extractParam(ctx *fasthttp.RequestCtx, name string) (string, bool) {
	val := ctx.UserValue(name)
	if val == nil {
		SendError(ctx, fasthttp.StatusBadRequest, name+" is required")
		return "", false
	}
	s, ok := val.(string)
	if !ok || s == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid "+name)
		return "", false
	}
	return s, true
}

func alreadyRegisteredMessage(existing *tables.TableUser) string {
	_ = existing
	// Generic message — do not leak pending/approved/rejected status.
	return "Unable to complete registration with this username. Try a different username or sign in if you already have an account."
}

// userCreateFailureMessage maps DB/create errors into a clear admin-facing toast.
func userCreateFailureMessage(err error) string {
	if err == nil {
		return "Failed to create user"
	}
	errLower := strings.ToLower(err.Error())
	if strings.Contains(errLower, "duplicate") || strings.Contains(errLower, "unique") {
		if strings.Contains(errLower, "email") {
			return "This email is already registered with another account"
		}
		return "Username is already registered"
	}
	if strings.Contains(errLower, "column") || strings.Contains(errLower, "does not exist") {
		return "Database is missing user columns (budget/rate limit); restart the gateway to apply migrations"
	}
	return "Failed to create user"
}

// userUpdateFailureMessage maps DB/update errors into a clear admin-facing toast.
func userUpdateFailureMessage(err error) string {
	if err == nil {
		return "Failed to update user"
	}
	errLower := strings.ToLower(err.Error())
	if strings.Contains(errLower, "duplicate") || strings.Contains(errLower, "unique") {
		if strings.Contains(errLower, "email") {
			return "This email is already registered with another account"
		}
		return "Username is already registered"
	}
	if strings.Contains(errLower, "column") || strings.Contains(errLower, "does not exist") {
		return "Database is missing user columns (budget/rate limit); restart the gateway to apply migrations"
	}
	return "Failed to update user: " + err.Error()
}

// isValidEmail validates an email address syntax.
func isValidEmail(email string) bool {
	email = strings.TrimSpace(email)
	if email == "" || len(email) > 254 {
		return false
	}
	addr, err := mail.ParseAddress(email)
	if err != nil || addr.Address != email {
		return false
	}
	parts := strings.Split(email, "@")
	if len(parts) != 2 {
		return false
	}
	domain := parts[1]
	if !strings.Contains(domain, ".") || strings.HasPrefix(domain, ".") || strings.HasSuffix(domain, ".") {
		return false
	}
	return true
}

// assertEmailAvailable rejects when another user already owns this email.
// exceptUserID allows the same user to keep/update their own email.
// Returns false after sending the HTTP error.
func (h *SessionHandler) assertEmailAvailable(ctx *fasthttp.RequestCtx, email, exceptUserID string) bool {
	email = strings.TrimSpace(strings.ToLower(email))
	if email == "" || h.configStore == nil {
		return true
	}
	other, err := h.configStore.GetUserByEmail(ctx, email)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			return true
		}
		logger.Error("failed to validate email availability: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to validate email — check database connection")
		return false
	}
	if other == nil {
		return true
	}
	if exceptUserID != "" && other.ID == exceptUserID {
		return true
	}
	// Rejected emails stay reserved — restore only via admin Accept (not public re-signup).
	// Abandoned unverified sign-ups past OTP TTL may be reclaimed so username/email are not held forever.
	// Disabled and pending accounts also strictly prevent duplicate emails.
	if other.Status == tables.UserStatusEmailUnverified &&
		time.Since(other.UpdatedAt) > passwordResetOTPTTL &&
		strings.TrimSpace(other.ExternalID) == "" {
		if err := h.configStore.DeleteUser(ctx, other.ID); err == nil {
			return true
		}
	}
	SendError(ctx, fasthttp.StatusConflict, "This email is already registered with an existing account.")
	return false
}

// isAdmin checks if the current request session belongs to an admin.
// When dashboard auth is disabled, open admin is allowed only from loopback
// (or ALLOW_OPEN_AUTH=1) so remote callers cannot manage users unauthenticated.
func (h *SessionHandler) isAdmin(ctx *fasthttp.RequestCtx) bool {
	if h.configStore == nil {
		return allowOpenAuthWhenDisabled(ctx)
	}
	authConfig, err := h.configStore.GetAuthConfig(ctx)
	if err != nil {
		return false
	}
	if authConfig == nil || !authConfig.IsEnabled {
		return allowOpenAuthWhenDisabled(ctx)
	}

	token := ""
	if authHeader := string(ctx.Request.Header.Peek("Authorization")); strings.HasPrefix(authHeader, "Bearer ") {
		token = strings.TrimPrefix(authHeader, "Bearer ")
	}
	if token == "" {
		token = string(ctx.Request.Header.Cookie("token"))
	}
	if token == "" {
		return false
	}
	session, err := h.configStore.GetSession(ctx, token)
	if err != nil || session == nil || session.ExpiresAt.Before(time.Now()) {
		return false
	}
	if session.Username != "" {
		if dbUser, err := h.configStore.GetUserByUsername(ctx, session.Username); err == nil && dbUser != nil {
			if !dbUser.IsApproved() {
				return false
			}
		}
	}
	return session.Role == "admin" || session.Role == "sub_admin"
}

func (h *SessionHandler) isSuperAdmin(ctx *fasthttp.RequestCtx) bool {
	if h.configStore == nil {
		return false
	}
	authConfig, err := h.configStore.GetAuthConfig(ctx)
	if err != nil {
		return false
	}
	if authConfig == nil || !authConfig.IsEnabled {
		return allowOpenAuthWhenDisabled(ctx)
	}
	token := ""
	if authHeader := string(ctx.Request.Header.Peek("Authorization")); strings.HasPrefix(authHeader, "Bearer ") {
		token = strings.TrimPrefix(authHeader, "Bearer ")
	}
	if token == "" {
		token = string(ctx.Request.Header.Cookie("token"))
	}
	if token == "" {
		return false
	}
	session, err := h.configStore.GetSession(ctx, token)
	if err != nil || session == nil || session.ExpiresAt.Before(time.Now()) {
		return false
	}
	if session.Username != "" {
		if dbUser, err := h.configStore.GetUserByUsername(ctx, session.Username); err == nil && dbUser != nil {
			if !dbUser.IsApproved() {
				return false
			}
		}
	}
	return session.Role == "admin"
}

func (h *SessionHandler) canReadUsers(ctx *fasthttp.RequestCtx) bool {
	if h.isAdmin(ctx) {
		return true
	}
	token := sessionToken(ctx)
	if token == "" {
		return false
	}
	session, err := h.configStore.GetSession(ctx, token)
	if err != nil || session == nil || session.ExpiresAt.Before(time.Now()) {
		return false
	}
	if session.Username == "" {
		return false
	}
	user, err := h.configStore.GetUserByUsername(ctx, session.Username)
	if err != nil || user == nil || !user.IsApproved() {
		return false
	}
	sections := effectiveAllowedSections(ctx, h.configStore, user)
	return isSectionGrantedForPath(sections, "/api/session/users")
}

// getUsers handles GET /api/session/users - Get all users
func (h *SessionHandler) getUsers(ctx *fasthttp.RequestCtx) {
	if !h.canReadUsers(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	users, err := h.configStore.GetUsers(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	visible := make([]map[string]any, 0, len(users))
	for _, u := range users {
		if u == nil {
			continue
		}
		item := map[string]any{
			"id":                   u.ID,
			"username":             u.Username,
			"email":                u.Email,
			"role":                 u.Role,
			"status":               u.Status,
			"must_change_password": u.MustChangePassword,
			"budget":               u.Budget,
			"rate_limit":           u.RateLimit,
			"budget_id":            u.BudgetID,
			"rate_limit_id":        u.RateLimitID,
			"allowed_prompt_repos": u.AllowedPromptRepos,
			"allowed_sections":     u.AllowedSections,
			"rbac_permission_ids":  u.RbacPermissionIDs,
			"created_at":           u.CreatedAt,
			"updated_at":           u.UpdatedAt,
			"reviewed_at":          u.ReviewedAt,
		}
		if u.BudgetID != nil && *u.BudgetID != "" {
			var currentUsage float64
			found := false
			if h.userGovernance != nil {
				if usage, ok := h.userGovernance.GetBudgetUsage(ctx, *u.BudgetID); ok {
					currentUsage = usage
					found = true
				}
			}
			if !found {
				if b, err := h.configStore.GetBudget(ctx, *u.BudgetID); err == nil && b != nil {
					currentUsage = b.CurrentUsage
				}
			}
			item["budget_current_usage"] = currentUsage
		}
		if u.RateLimitID != nil && *u.RateLimitID != "" {
			var rl *tables.TableRateLimit
			if getter, ok := h.userGovernance.(interface {
				GetRateLimitUsage(ctx context.Context, rateLimitID string) (*tables.TableRateLimit, bool)
			}); ok {
				if live, ok := getter.GetRateLimitUsage(ctx, *u.RateLimitID); ok && live != nil {
					rl = live
				}
			}
			if rl == nil {
				if dbRL, err := h.configStore.GetRateLimit(ctx, *u.RateLimitID); err == nil && dbRL != nil {
					rl = dbRL
				}
			}
			if rl != nil {
				item["rate_limit_current_usage"] = rl.RequestCurrentUsage
				item["token_current_usage"] = rl.TokenCurrentUsage
				item["request_current_usage"] = rl.RequestCurrentUsage
			}
		}
		visible = append(visible, item)
	}
	SendJSON(ctx, visible)
}

// generateTemporaryPassword returns a password that satisfies the login policy
// (8+ characters, upper, lower, digit, symbol) without the admin typing one.
func generateTemporaryPassword() (string, error) {
	const upper = "ABCDEFGHJKLMNPQRSTUVWXYZ"
	const lower = "abcdefghijkmnopqrstuvwxyz"
	const digits = "23456789"
	const special = "!@#$%&*"
	pick := func(set string) (byte, error) {
		n, err := rand.Int(rand.Reader, big.NewInt(int64(len(set))))
		if err != nil {
			return 0, err
		}
		return set[n.Int64()], nil
	}
	buf := make([]byte, 12)
	var err error
	if buf[0], err = pick(upper); err != nil {
		return "", err
	}
	if buf[1], err = pick(lower); err != nil {
		return "", err
	}
	if buf[2], err = pick(digits); err != nil {
		return "", err
	}
	if buf[3], err = pick(special); err != nil {
		return "", err
	}
	all := upper + lower + digits + special
	for i := 4; i < len(buf); i++ {
		if buf[i], err = pick(all); err != nil {
			return "", err
		}
	}
	for i := len(buf) - 1; i > 0; i-- {
		n, err := rand.Int(rand.Reader, big.NewInt(int64(i+1)))
		if err != nil {
			return "", err
		}
		j := int(n.Int64())
		buf[i], buf[j] = buf[j], buf[i]
	}
	return string(buf), nil
}

// parseRawStringOrSlice converts either a JSON string ("users,prompt-repo")
// or a JSON string array (["users", "prompt-repo"]) into a single comma-separated string.
func parseRawStringOrSlice(raw json.RawMessage) (string, bool) {
	trimmed := strings.TrimSpace(string(raw))
	if trimmed == "" || trimmed == "null" {
		return "", false
	}
	var s string
	if err := json.Unmarshal(raw, &s); err == nil {
		return strings.TrimSpace(s), true
	}
	var arr []string
	if err := json.Unmarshal(raw, &arr); err == nil {
		var clean []string
		for _, item := range arr {
			itemTrimmed := strings.TrimSpace(item)
			if itemTrimmed != "" {
				clean = append(clean, itemTrimmed)
			}
		}
		return strings.Join(clean, ","), true
	}
	// RBAC UI may send permission id arrays as numbers.
	var anyArr []any
	if err := json.Unmarshal(raw, &anyArr); err == nil {
		var clean []string
		for _, item := range anyArr {
			switch v := item.(type) {
			case string:
				if t := strings.TrimSpace(v); t != "" {
					clean = append(clean, t)
				}
			case float64:
				clean = append(clean, strconv.FormatInt(int64(v), 10))
			case json.Number:
				if t := strings.TrimSpace(v.String()); t != "" {
					clean = append(clean, t)
				}
			}
		}
		return strings.Join(clean, ","), true
	}
	return "", false
}

// createUser handles POST /api/session/users - Create a new user (Admin only)
func (h *SessionHandler) createUser(ctx *fasthttp.RequestCtx) {
	if !h.isAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	var raw struct {
		Username           string          `json:"username"`
		Email              string          `json:"email"`
		Password           string          `json:"password"`
		Role               string          `json:"role"`
		Budget             float64         `json:"budget"`
		RateLimit          int             `json:"rate_limit"`
		AllowedPromptRepos json.RawMessage `json:"allowed_prompt_repos"`
		AllowedSections    json.RawMessage `json:"allowed_sections"`
		RbacPermissionIDs  json.RawMessage `json:"rbac_permission_ids"`
		AutoCreatePrompt   *bool           `json:"auto_create_prompt"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &raw); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	allowedSections, _ := parseRawStringOrSlice(raw.AllowedSections)
	allowedRepos, _ := parseRawStringOrSlice(raw.AllowedPromptRepos)
	rbacPermIDs, _ := parseRawStringOrSlice(raw.RbacPermissionIDs)
	payload := struct {
		Username           string
		Email              string
		Password           string
		Role               string
		Budget             float64
		RateLimit          int
		AllowedPromptRepos string
		AllowedSections    string
		RbacPermissionIDs  string
		AutoCreatePrompt   *bool
	}{
		Username:           raw.Username,
		Email:              raw.Email,
		Password:           raw.Password,
		Role:               raw.Role,
		Budget:             raw.Budget,
		RateLimit:          raw.RateLimit,
		AllowedPromptRepos: allowedRepos,
		AllowedSections:    allowedSections,
		RbacPermissionIDs:  formatRbacPermissionIDs(parseRbacPermissionIDs(rbacPermIDs)),
		AutoCreatePrompt:   raw.AutoCreatePrompt,
	}
	payload.Username = strings.TrimSpace(payload.Username)
	payload.Email = strings.TrimSpace(strings.ToLower(payload.Email))
	if payload.Username == "" || payload.Email == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Username and email are required")
		return
	}
	if strings.TrimSpace(payload.Password) == "" {
		if block := temporaryPasswordMailReady(h.configStore, ctx); block != "" {
			SendError(ctx, fasthttp.StatusBadRequest, block)
			return
		}
		generated, genErr := generateTemporaryPassword()
		if genErr != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to generate a temporary password")
			return
		}
		payload.Password = generated
	}
	if payload.Budget < 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Budget cannot be negative")
		return
	}
	if payload.RateLimit < 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Rate limit cannot be negative")
		return
	}
	if len(payload.Username) > 128 || len(payload.Password) > 128 || len(payload.Email) > 254 {
		SendError(ctx, fasthttp.StatusBadRequest, "Username, email, or password exceeds maximum allowed length")
		return
	}
	if !isValidEmail(payload.Email) {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid email address format")
		return
	}
	if isBuiltinAdminIdentity(ctx, h.configStore, payload.Username) {
		SendError(ctx, fasthttp.StatusBadRequest, "Username matches the built-in admin account. Use a different username.")
		return
	}
	if isBuiltinAdminIdentity(ctx, h.configStore, payload.Email) {
		SendError(ctx, fasthttp.StatusConflict, "This email belongs to the built-in admin account. Use a different email.")
		return
	}
	if failures := getPasswordPolicyFailures(payload.Password); len(failures) > 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Password must include "+strings.Join(failures, ", "))
		return
	}
	role, roleOK := h.normalizeUserRole(ctx, payload.Role)
	if !roleOK {
		SendError(ctx, fasthttp.StatusBadRequest, "Unknown role — create it under Roles & Permissions first, or use admin/user")
		return
	}
	if role == "admin" && !h.isSuperAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Only a super admin can create admin accounts")
		return
	}
	if !h.callerMayManageRole(ctx, role) {
		SendError(ctx, fasthttp.StatusForbidden, roleBeyondCallerMessage)
		return
	}
	if msg := scopedAdminTargetGuard(ctx, h.configStore, "", role); msg != "" {
		SendError(ctx, fasthttp.StatusForbidden, msg)
		return
	}
	if !callerSectionsCover(ctx, h.configStore, payload.AllowedSections) {
		SendError(ctx, fasthttp.StatusForbidden, "You can only grant sections you have access to yourself")
		return
	}
	payload.Role = role
	payload.AllowedSections = ensureUserRoleAllowedSections(role, payload.AllowedSections)
	if h.rejectIfProductUsersFull(ctx) {
		return
	}
	// Admin and sub-admin accounts are not billed or rate-limited as end users.
	if role == "admin" || role == "sub_admin" {
		payload.Budget = 0
		payload.RateLimit = 0
	}

	hashedPassword, err := encrypt.Hash(payload.Password)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to hash password")
		return
	}

	now := time.Now()
	autoCreatePrompt := true
	if payload.AutoCreatePrompt != nil {
		autoCreatePrompt = *payload.AutoCreatePrompt
	}

	existing, err := h.configStore.GetUserByUsername(ctx, payload.Username)
	if err != nil && !errors.Is(err, configstore.ErrNotFound) {
		logger.Error("failed to lookup governance user username=%s: %v", payload.Username, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to validate username — check database connection")
		return
	}
	excludeID := ""
	if existing != nil {
		excludeID = existing.ID
	}
	if usernameCaseConflict(ctx, h.configStore, payload.Username, excludeID) {
		SendError(ctx, fasthttp.StatusConflict, "Username is already registered (usernames are not case-sensitive)")
		return
	}
	if existing != nil {
		if existing.IsApproved() {
			SendError(ctx, fasthttp.StatusConflict, "Username is already registered")
			return
		}
		// Admin create bypasses pending/denied — activate immediately.
		if !h.assertEmailAvailable(ctx, payload.Email, existing.ID) {
			return
		}
		existing.Email = payload.Email
		existing.Password = hashedPassword
		existing.Role = payload.Role
		existing.Status = tables.UserStatusApproved
		existing.Budget = payload.Budget
		existing.RateLimit = payload.RateLimit
		existing.AllowedPromptRepos = payload.AllowedPromptRepos
		existing.AllowedSections = payload.AllowedSections
		existing.RbacPermissionIDs = payload.RbacPermissionIDs
		existing.MustChangePassword = true
		existing.ReviewedAt = &now
		existing.UpdatedAt = now
		if err := h.persistUserWithGovernance(ctx, existing, false); err != nil {
			logger.Error("failed to activate pending governance user username=%s: %v", payload.Username, err)
			SendError(ctx, fasthttp.StatusInternalServerError, userCreateFailureMessage(err))
			return
		}
		if payload.AutoCreatePrompt != nil {
			if err := setPromptAutoCreatePreference(ctx, h.configStore, existing.ID, autoCreatePrompt); err != nil {
				// User already activated — preference sync must not fail Create.
				logger.Error("failed to persist prompt auto-create preference for user=%s: %v", existing.ID, err)
			}
		}
		if h.promptLifecycle != nil {
			if err := h.promptLifecycle.OnUserCreated(ctx, existing, autoCreatePrompt); err != nil {
				logger.Error("failed to sync Prompt Repository for user=%s: %v", existing.ID, err)
			}
		}
		existing.Password = ""
		emailTo := strings.TrimSpace(payload.Email)
		if emailTo == "" {
			emailTo = strings.TrimSpace(existing.Email)
		}
		emailSent, emailErr := trySendTemporaryPasswordEmail(h.configStore, ctx, payload.Username, emailTo, payload.Password)
		SendJSON(ctx, map[string]any{
			"id":                   existing.ID,
			"username":             existing.Username,
			"email":                existing.Email,
			"role":                 existing.Role,
			"status":               existing.Status,
			"budget":               existing.Budget,
			"rate_limit":           existing.RateLimit,
			"budget_id":            existing.BudgetID,
			"rate_limit_id":        existing.RateLimitID,
			"allowed_prompt_repos": existing.AllowedPromptRepos,
			"allowed_sections":     existing.AllowedSections,
			"rbac_permission_ids":  existing.RbacPermissionIDs,
			"created_at":           existing.CreatedAt,
			"email_sent":           emailSent,
			"email_error":          emailErr,
		})
		return
	}

	if !h.assertEmailAvailable(ctx, payload.Email, "") {
		return
	}

	user := &tables.TableUser{
		ID:                 uuid.New().String(),
		Username:           payload.Username,
		Email:              payload.Email,
		Password:           hashedPassword,
		Role:               payload.Role,
		Status:             tables.UserStatusApproved,
		Budget:             payload.Budget,
		RateLimit:          payload.RateLimit,
		AllowedPromptRepos: payload.AllowedPromptRepos,
		AllowedSections:    payload.AllowedSections,
		RbacPermissionIDs:  payload.RbacPermissionIDs,
		MustChangePassword: true,
		CreatedAt:          now,
		UpdatedAt:          now,
	}

	if err := h.persistUserWithGovernance(ctx, user, true); err != nil {
		logger.Error("failed to create governance user username=%s: %v", payload.Username, err)
		SendError(ctx, fasthttp.StatusInternalServerError, userCreateFailureMessage(err))
		return
	}

	if payload.AutoCreatePrompt != nil {
		if err := setPromptAutoCreatePreference(ctx, h.configStore, user.ID, autoCreatePrompt); err != nil {
			// User already created — preference sync must not fail Create.
			logger.Error("failed to persist prompt auto-create preference for user=%s: %v", user.ID, err)
		}
	}
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnUserCreated(ctx, user, autoCreatePrompt); err != nil {
			logger.Error("failed to sync Prompt Repository for user=%s: %v", user.ID, err)
		}
	}

	user.Password = ""
	emailSent, emailErr := trySendTemporaryPasswordEmail(h.configStore, ctx, payload.Username, payload.Email, payload.Password)
	SendJSON(ctx, map[string]any{
		"id":                   user.ID,
		"username":             user.Username,
		"email":                user.Email,
		"role":                 user.Role,
		"status":               user.Status,
		"budget":               user.Budget,
		"rate_limit":           user.RateLimit,
		"budget_id":            user.BudgetID,
		"rate_limit_id":        user.RateLimitID,
		"allowed_prompt_repos": user.AllowedPromptRepos,
		"allowed_sections":     user.AllowedSections,
		"rbac_permission_ids":  user.RbacPermissionIDs,
		"created_at":           user.CreatedAt,
		"email_sent":           emailSent,
		"email_error":          emailErr,
	})
}

// persistUserWithGovernance writes the user + budget/rate-limit rows in one DB transaction.
// create=true inserts the user; create=false updates an existing row.
func (h *SessionHandler) persistUserWithGovernance(ctx *fasthttp.RequestCtx, user *tables.TableUser, create bool, afterWrite ...func(*gorm.DB) error) error {
	err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		if create {
			if err := h.configStore.CreateUser(ctx, user, tx); err != nil {
				return err
			}
		} else {
			if err := h.configStore.UpdateUser(ctx, user, tx); err != nil {
				return err
			}
		}
		if err := h.materializeUserGovernanceLimits(ctx, user, tx); err != nil {
			return err
		}
		if err := h.configStore.UpdateUser(ctx, user, tx); err != nil {
			return err
		}
		for _, action := range afterWrite {
			if action != nil {
				if err := action(tx); err != nil {
					return err
				}
			}
		}
		return nil
	})
	if err != nil {
		return err
	}
	h.syncUserGovernanceMemory(ctx, user)
	return nil
}

// forgotPassword emails a 6-digit OTP when the account has an email on file.
func (h *SessionHandler) forgotPassword(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}
	var payload struct {
		Username string `json:"username"`
		Email    string `json:"email"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	payload.Username = strings.TrimSpace(payload.Username)
	payload.Email = strings.TrimSpace(payload.Email)

	// Check if this account or identifier is locked due to failed login attempts.
	// Block forgot-password requests immediately so lockout wait cannot be bypassed.
	for _, rawKey := range []string{payload.Email, payload.Username} {
		key := strings.TrimSpace(rawKey)
		if key == "" {
			continue
		}
		if locked, retryAfter, _ := checkLoginLockout(h.configStore, ctx, key); locked {
			mins := lockoutRetryMinutes(ctx, retryAfter)
			ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
			SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("This account is temporarily locked due to too many failed login attempts. Try again in about %d minutes.", mins))
			return
		}
	}

	var user *tables.TableUser
	if payload.Username != "" {
		u, err := h.configStore.GetUserByUsername(ctx, payload.Username)
		if err != nil && !isUserLookupMiss(err) {
			SendError(ctx, fasthttp.StatusInternalServerError, "Could not look up the account. Try again shortly.")
			return
		}
		if err == nil {
			user = u
		}
	}
	if user == nil && payload.Email != "" {
		u, err := h.configStore.GetUserByEmail(ctx, payload.Email)
		if err != nil && !isUserLookupMiss(err) {
			SendError(ctx, fasthttp.StatusInternalServerError, "Could not look up the account. Try again shortly.")
			return
		}
		if err == nil {
			user = u
		}
	}

	// Also check if the resolved DB account has an active lockout on username or email
	if user != nil {
		for _, key := range []string{user.Username, user.Email} {
			if strings.TrimSpace(key) == "" {
				continue
			}
			if locked, retryAfter, _ := checkLoginLockout(h.configStore, ctx, key); locked {
				mins := lockoutRetryMinutes(ctx, retryAfter)
				ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
				SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("This account is temporarily locked due to too many failed login attempts. Try again in about %d minutes.", mins))
				return
			}
		}
	}

	// Always return the same message to avoid account enumeration.
	generic := map[string]any{"message": "If an account matches, a one-time code was sent by email"}

	// Consume quota before lookup so unknown targets cannot bypass IP/target limits.
	targetKey := strings.ToLower(strings.TrimSpace(payload.Email))
	if targetKey == "" {
		targetKey = strings.ToLower(strings.TrimSpace(payload.Username))
	}
	if targetKey == "" {
		targetKey = "anonymous"
	}
	if consumeForgotPasswordQuota(h.configStore, ctx, clientIPAddress(ctx), targetKey) {
		SendJSON(ctx, generic)
		return
	}

	targetUsername := ""
	targetEmail := ""
	if user != nil {
		if !user.IsApproved() || strings.TrimSpace(user.Email) == "" {
			padPasswordCompare("dummy-otp-pad")
			SendJSON(ctx, generic)
			return
		}
		targetUsername = user.Username
		targetEmail = user.Email
	} else {
		// Check if request matches bootstrap Super Admin
		adminName, adminEmail := h.getAdminCredentials(ctx)
		if adminEmail != "" && (isMatchingAdminIdentity(payload.Username, adminName, adminEmail) || isMatchingAdminIdentity(payload.Email, adminName, adminEmail)) {
			targetUsername = adminName
			targetEmail = adminEmail
		} else {
			padPasswordCompare("dummy-otp-pad")
			SendJSON(ctx, generic)
			return
		}
	}

	otp, err := generateOTP6()
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to generate OTP")
		return
	}
	hash, err := encrypt.Hash(otp)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to store OTP")
		return
	}
	row := &tables.TablePasswordResetOTP{
		Username:  targetUsername,
		Email:     targetEmail,
		OTPHash:   hash,
		ExpiresAt: time.Now().Add(passwordResetOTPTTL),
		CreatedAt: time.Now(),
	}
	if err := h.configStore.CreatePasswordResetOTP(ctx, row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to store OTP")
		return
	}
	body := fmt.Sprintf(
		"Hello %s,\n\nYour Gateway password reset code is: %s\n\nIt expires in %d minutes. If you did not request this, ignore this email.\n",
		targetUsername, otp, int(passwordResetOTPTTL.Minutes()),
	)
	if err := sendAuthEmail(h.configStore, ctx, targetEmail, "Gateway password reset code", body); err != nil {
		logger.Warn("password reset OTP email failed username=%s: %v", targetUsername, err)
		// Always return generic success — do not leak account existence via SMTP errors.
		SendJSON(ctx, generic)
		return
	}
	SendJSON(ctx, generic)
}

// verifyOTP handles POST /api/session/verify-otp - Verify reset OTP before setting a new password.
func (h *SessionHandler) verifyOTP(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}
	// Hourly per-IP cap on OTP guesses (each code also allows only maxOTPAttempts).
	// No per-target cooldown here: it rejected the correct code after a single typo.
	if consumeForgotPasswordQuota(h.configStore, ctx, "otp-verify:"+clientIPAddress(ctx), "") {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many verification attempts. Please try again later.")
		return
	}
	var payload struct {
		Username string `json:"username"`
		Email    string `json:"email"`
		OTP      string `json:"otp"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	payload.Username = strings.TrimSpace(payload.Username)
	payload.Email = strings.TrimSpace(payload.Email)
	payload.OTP = strings.TrimSpace(payload.OTP)
	if (payload.Username == "" && payload.Email == "") || payload.OTP == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Email and OTP are required")
		return
	}

	var user *tables.TableUser
	if payload.Email != "" {
		if u, err := h.configStore.GetUserByEmail(ctx, payload.Email); err == nil {
			user = u
		}
	}
	if user == nil && payload.Username != "" {
		if u, err := h.configStore.GetUserByUsername(ctx, payload.Username); err == nil {
			user = u
		}
		if user == nil {
			if u, err := h.configStore.GetUserByEmail(ctx, payload.Username); err == nil {
				user = u
			}
		}
	}

	targetUsername := ""
	targetEmail := ""
	if user != nil {
		if !user.IsApproved() {
			padPasswordCompare(payload.OTP)
			SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired OTP")
			return
		}
		targetUsername = user.Username
		targetEmail = user.Email
	} else {
		adminName, adminEmail := h.getAdminCredentials(ctx)
		if adminEmail != "" && (isMatchingAdminIdentity(payload.Username, adminName, adminEmail) || isMatchingAdminIdentity(payload.Email, adminName, adminEmail)) {
			targetUsername = adminName
			targetEmail = adminEmail
		} else {
			padPasswordCompare(payload.OTP)
			SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired OTP")
			return
		}
	}

	for _, key := range []string{targetUsername, targetEmail} {
		if strings.TrimSpace(key) == "" {
			continue
		}
		if locked, retryAfter, _ := checkLoginLockout(h.configStore, ctx, key); locked {
			mins := lockoutRetryMinutes(ctx, retryAfter)
			ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
			SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("This account is temporarily locked due to too many failed login attempts. Try again in about %d minutes.", mins))
			return
		}
	}

	otpRow, err := h.configStore.GetLatestPasswordResetOTP(ctx, targetUsername)
	if (err != nil || otpRow == nil) && targetEmail != "" && targetEmail != targetUsername {
		otpRow, err = h.configStore.GetLatestPasswordResetOTP(ctx, targetEmail)
	}
	if err != nil || otpRow == nil {
		padPasswordCompare(payload.OTP)
		SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired OTP")
		return
	}
	if time.Now().After(otpRow.ExpiresAt) {
		SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired OTP")
		return
	}
	if otpRow.FailedAttempts >= maxOTPAttempts {
		if err := h.configStore.MarkPasswordResetOTPUsed(ctx, otpRow.ID); err != nil {
			logger.Error("failed to consume locked password reset OTP id=%d: %v", otpRow.ID, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "Could not verify the code. Please try again shortly.")
			return
		}
		SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired OTP")
		return
	}
	ok, err := encrypt.CompareHash(otpRow.OTPHash, payload.OTP)
	if err != nil || !ok {
		fails, err := h.configStore.IncrementPasswordResetOTPFailures(ctx, otpRow.ID)
		if err != nil {
			logger.Error("failed to record password reset OTP attempt id=%d: %v", otpRow.ID, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "Could not verify the code. Please try again shortly.")
			return
		}
		if fails >= maxOTPAttempts {
			if err := h.configStore.MarkPasswordResetOTPUsed(ctx, otpRow.ID); err != nil {
				logger.Error("failed to consume exhausted password reset OTP id=%d: %v", otpRow.ID, err)
				SendError(ctx, fasthttp.StatusInternalServerError, "Could not verify the code. Please try again shortly.")
				return
			}
		}
		SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired OTP")
		return
	}

	// Burn the raw OTP so it cannot be replayed; short-lived reset_token is required next.
	if err := h.configStore.BurnPasswordResetOTPCode(ctx, otpRow.ID); err != nil {
		logger.Error("failed to burn verified password reset OTP id=%d: %v", otpRow.ID, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Could not verify the code. Please try again shortly.")
		return
	}

	resetToken, err := issuePasswordResetToken(otpRow.ID, targetUsername, targetEmail)
	if err != nil {
		logger.Error("failed to issue password reset token for user=%s: %v (check PASSWORD_RESET_SECRET env var)", targetUsername, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Password reset is not configured on this server. Please contact your administrator.")
		return
	}

	SendJSON(ctx, map[string]any{
		"valid":       true,
		"reset_token": resetToken,
		"message":     "OTP verified successfully",
	})
}

// forgotUsername handles POST /api/session/forgot-username - Send username to user's email.
func (h *SessionHandler) forgotUsername(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}
	var payload struct {
		Email string `json:"email"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	payload.Email = strings.TrimSpace(strings.ToLower(payload.Email))
	if payload.Email == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Email is required")
		return
	}
	if !strings.Contains(payload.Email, "@") || !strings.Contains(payload.Email, ".") {
		SendError(ctx, fasthttp.StatusBadRequest, "Please enter a valid email address")
		return
	}

	if locked, retryAfter, _ := checkLoginLockout(h.configStore, ctx, payload.Email); locked {
		mins := lockoutRetryMinutes(ctx, retryAfter)
		ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
		SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("This account is temporarily locked due to too many failed login attempts. Try again in about %d minutes.", mins))
		return
	}

	if user, err := h.configStore.GetUserByEmail(ctx, payload.Email); err == nil && user != nil {
		if locked, retryAfter, _ := checkLoginLockout(h.configStore, ctx, user.Username); locked {
			mins := lockoutRetryMinutes(ctx, retryAfter)
			ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
			SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("This account is temporarily locked due to too many failed login attempts. Try again in about %d minutes.", mins))
			return
		}
	}

	generic := map[string]any{"message": "If an account matches, your username was sent to your email."}

	if checkForgotUsernameCooldown(h.configStore, ctx, payload.Email) || checkForgotUsernameCooldown(h.configStore, ctx, clientIPAddress(ctx)) {
		SendJSON(ctx, generic)
		return
	}

	user, err := h.configStore.GetUserByEmail(ctx, payload.Email)
	if err != nil || user == nil || !user.IsApproved() || strings.TrimSpace(user.Email) == "" {
		adminName, adminEmail := h.getAdminCredentials(ctx)
		if adminEmail != "" && (strings.EqualFold(payload.Email, adminEmail) || isMatchingAdminIdentity(payload.Email, adminName, adminEmail)) {
			body := fmt.Sprintf(
				"Hello,\n\nYour Gateway administrator username is: %s\n(You can also sign in with username 'admin' or your email: %s)\n\nIf you did not request this, please ignore this email.\n",
				adminName, adminEmail,
			)
			if err := sendAuthEmail(h.configStore, ctx, adminEmail, "Your Gateway Username", body); err != nil {
				logger.Warn("forgot username email failed for admin email=%s: %v", adminEmail, err)
			}
		}
		SendJSON(ctx, generic)
		return
	}

	body := fmt.Sprintf(
		"Hello,\n\nYour Gateway username associated with this email address is: %s\n\nIf you did not request this, please ignore this email.\n",
		user.Username,
	)
	if err := sendAuthEmail(h.configStore, ctx, user.Email, "Your Gateway Username", body); err != nil {
		logger.Warn("forgot username email failed for email=%s: %v", user.Email, err)
		// Always generic — do not leak account existence via SMTP errors.
		SendJSON(ctx, generic)
		return
	}

	SendJSON(ctx, generic)
}

// listSignupTeams returns team names for the public Create Account form.
func (h *SessionHandler) listSignupTeams(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendJSON(ctx, map[string]any{"teams": []any{}})
		return
	}
	rows, err := h.configStore.GetTeams(ctx, "")
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Could not load teams")
		return
	}
	teams := make([]map[string]string, 0, len(rows))
	for _, team := range rows {
		name := strings.TrimSpace(team.Name)
		if team.ID == "" || name == "" {
			continue
		}
		teams = append(teams, map[string]string{"id": team.ID, "name": name})
	}
	SendJSON(ctx, map[string]any{"teams": teams})
}

func (h *SessionHandler) signupTeamID(ctx *fasthttp.RequestCtx, raw string) (*string, bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return nil, true
	}
	team, err := h.configStore.GetTeam(ctx, raw)
	if err != nil || team == nil || strings.TrimSpace(team.ID) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Please select a valid team")
		return nil, false
	}
	id := team.ID
	return &id, true
}

func (h *SessionHandler) assignRequestedTeam(ctx context.Context, user *tables.TableUser) error {
	if user == nil || user.RequestedTeamID == nil || strings.TrimSpace(*user.RequestedTeamID) == "" {
		return nil
	}
	teamID := strings.TrimSpace(*user.RequestedTeamID)
	ws, ok := configstore.AsWorkspaceStore(h.configStore)
	if !ok {
		return errors.New("workspace team membership store is unavailable")
	}
	if _, err := h.configStore.GetTeam(ctx, teamID); err != nil {
		if !errors.Is(err, configstore.ErrNotFound) {
			return fmt.Errorf("load requested team %s: %w", teamID, err)
		}
		user.RequestedTeamID = nil
		if err := h.configStore.UpdateUser(ctx, user); err != nil {
			return fmt.Errorf("clear unavailable requested team %s: %w", teamID, err)
		}
		return nil
	}
	if err := checkUsersUnderTeamBudget(ctx, h.configStore, teamID, user.ID, user.Budget, nil, true); err != nil {
		return err
	}
	if err := ws.AddTeamMember(ctx, teamID, user.ID); err != nil {
		return fmt.Errorf("add approved user %s to team %s: %w", user.Username, teamID, err)
	}
	user.RequestedTeamID = nil
	user.UpdatedAt = time.Now()
	if err := h.configStore.UpdateUser(ctx, user); err != nil {
		return fmt.Errorf("clear requested team for user %s: %w", user.Username, err)
	}
	return nil
}

// checkUserBudgetAgainstTeams rejects a user budget that would overflow any team the user is on.
func (h *SessionHandler) checkUserBudgetAgainstTeams(ctx context.Context, userID string, userBudget float64) error {
	if h == nil || h.configStore == nil || userID == "" {
		return nil
	}
	ws, ok := configstore.AsWorkspaceStore(h.configStore)
	if !ok || ws == nil {
		return nil
	}
	links, err := ws.ListTeamsForUser(ctx, userID)
	if err != nil {
		return err
	}
	for _, link := range links {
		if link.TeamID == "" {
			continue
		}
		if err := checkUsersUnderTeamBudget(ctx, h.configStore, link.TeamID, userID, userBudget, nil, true); err != nil {
			return err
		}
	}
	return nil
}

// scheduleDemo handles POST /api/session/schedule-demo - Public demo booking from landing page.
func (h *SessionHandler) scheduleDemo(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Service temporarily unavailable")
		return
	}
	var req struct {
		FullName  string `json:"full_name"`
		FullName2 string `json:"fullName"`
		Email     string `json:"email"`
		WorkEmail string `json:"workEmail"`
		Company   string `json:"company"`
		TeamSize  string `json:"team_size"`
		TeamSize2 string `json:"teamSize"`
		Interest  string `json:"interest"`
		Notes     string `json:"notes"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	if req.FullName == "" {
		req.FullName = req.FullName2
	}
	if req.Email == "" {
		req.Email = req.WorkEmail
	}
	if req.TeamSize == "" {
		req.TeamSize = req.TeamSize2
	}
	req.FullName = demoPlainLine(req.FullName, maxDemoNameLen)
	req.Email = strings.TrimSpace(req.Email)
	req.Company = demoPlainLine(req.Company, maxDemoCompanyLen)
	req.TeamSize = demoPlainLine(req.TeamSize, 40)
	req.Interest = demoPlainLine(req.Interest, 80)
	if len([]rune(strings.TrimSpace(req.Notes))) > maxDemoNotesLen {
		SendError(ctx, fasthttp.StatusBadRequest, "Notes must be 2000 characters or fewer.")
		return
	}
	req.Notes = demoNotes(req.Notes, maxDemoNotesLen)

	if req.FullName == "" || !isValidEmail(req.Email) {
		SendError(ctx, fasthttp.StatusBadRequest, "Please provide your full name and a valid work email address.")
		return
	}
	if consumeDemoQuota(h.configStore, ctx, req.Email) {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many demo requests for this email. Please try again later.")
		return
	}
	if req.Company == "" {
		req.Company = "Enterprise Client"
	}
	if req.TeamSize == "" {
		req.TeamSize = "50-250 engineers"
	}
	if req.Interest == "" || req.Interest == "both" {
		req.Interest = "Universal AI Gateway & Browser Guard Data Loss Prevention (DLP)"
	} else if req.Interest == "browser_guard" {
		req.Interest = "Browser Guard Endpoint DLP & Prompt Filtering"
	} else if req.Interest == "gateway" {
		req.Interest = "Universal AI Gateway & Semantic Caching"
	}

	companyName := strings.TrimSpace(os.Getenv("GATEWAY_COMPANY_NAME"))
	brandName := strings.TrimSpace(os.Getenv("GATEWAY_BRAND_NAME"))
	serverDomain := strings.TrimRight(strings.TrimSpace(os.Getenv("SERVER_DOMAIN")), "/")

	subjectBrand := brandName
	if companyName != "" && brandName != "" {
		subjectBrand = companyName + " " + brandName
	} else if subjectBrand == "" {
		subjectBrand = companyName
	}

	clientSubject := "Confirmed: Enterprise Architecture Demonstration"
	if subjectBrand != "" {
		clientSubject = fmt.Sprintf("Confirmed: Enterprise Architecture Demo — %s", subjectBrand)
	}

	signoffLine := "Enterprise Architecture & Solutions Team"
	if subjectBrand != "" {
		signoffLine += "\n" + subjectBrand
	}
	if serverDomain != "" {
		signoffLine += "\n" + serverDomain
	}

	clientBody := fmt.Sprintf(
		"Hello %s,\n\n"+
			"Thank you for scheduling an Enterprise Architecture Demonstration.\n\n"+
			"We have received your request and reserved your 20-minute tailored demonstration session:\n\n"+
			"  • Full Name: %s\n"+
			"  • Work Email: %s\n"+
			"  • Organization: %s\n"+
			"  • Team Size: %s\n"+
			"  • Primary Focus: %s\n"+
			"  • Architecture Notes: %s\n\n"+
			"Session Agenda (20 Minutes):\n"+
			"1. Real-time In-Flight Data Leak Prevention (DLP) Prompt & Attachment Interception\n"+
			"2. Zero-latency Browser Guard Desktop Agent (Windows & macOS)\n"+
			"3. Universal AI Gateway: Vectorized Semantic Caching & 75%% API Cost Reduction\n"+
			"4. Air-gapped / Private VPC On-Premise Deployment Architecture\n"+
			"5. Q&A and Deployment Roadmap with Senior Engineers\n\n"+
			"If you would like to invite additional team members or have any specific compliance requirements to cover, simply reply directly to this email.\n\n"+
			"Warm regards,\n"+
			"%s\n",
		req.FullName,
		req.FullName, req.Email, req.Company, req.TeamSize, req.Interest,
		req.Notes, signoffLine,
	)

	smtpRow, _ := h.configStore.GetSMTPConfig(ctx)
	// Notify Settings → Security From Email / Outlook mailbox only — never SMTP auth username.
	adminRecipient := demoAdminNotifyEmail(smtpRow)
	adminSubject := ""
	adminBody := ""
	if adminRecipient != "" && !strings.EqualFold(adminRecipient, req.Email) {
		adminSubject = fmt.Sprintf("New Enterprise Demo Booking: %s (%s)", req.FullName, req.Company)
		adminBody = fmt.Sprintf(
			"New Enterprise Demo Booking Received from Landing Page!\n\n"+
				"• Lead Name: %s\n"+
				"• Work Email: %s\n"+
				"• Organization: %s\n"+
				"• Estimated Team Size: %s\n"+
				"• Primary Interest: %s\n"+
				"• Architecture Notes: %s\n"+
				"• Request Time: %s\n"+
				"• IP Address: %s\n",
			req.FullName, req.Email, req.Company, req.TeamSize, req.Interest, req.Notes,
			time.Now().Format(time.RFC1123), clientIPAddress(ctx),
		)
	} else {
		adminRecipient = ""
	}

	store := h.configStore
	to := req.Email
	mailCtx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	if err := sendSMTPEmail(mailCtx, store, to, clientSubject, clientBody); err != nil {
		logger.Warn("demo confirmation email failed for email=%s: %v", to, err)
		SendError(ctx, fasthttp.StatusBadGateway, "Could not send the invitation email. Please try again.")
		return
	}
	if adminRecipient != "" {
		go func() {
			adminCtx, adminCancel := context.WithTimeout(context.Background(), 20*time.Second)
			defer adminCancel()
			if err := sendSMTPEmail(adminCtx, store, adminRecipient, adminSubject, adminBody); err != nil {
				logger.Warn("demo admin email failed for email=%s: %v", adminRecipient, err)
			}
		}()
	}

	SendJSON(ctx, map[string]any{
		"status":  "success",
		"message": "Raksha sent you an invitation.",
	})
}

func demoPlainLine(value string, max int) string {
	value = strings.Map(func(r rune) rune {
		if r < 32 || r == 127 {
			return ' '
		}
		return r
	}, value)
	value = strings.Join(strings.Fields(value), " ")
	if max > 0 {
		runes := []rune(value)
		if len(runes) > max {
			value = strings.TrimSpace(string(runes[:max]))
		}
	}
	return value
}

func demoNotes(value string, max int) string {
	value = strings.ReplaceAll(value, "\r\n", "\n")
	value = strings.ReplaceAll(value, "\r", "\n")
	value = strings.Map(func(r rune) rune {
		if r == '\n' || r == '\t' {
			return r
		}
		if r < 32 || r == 127 {
			return -1
		}
		return r
	}, value)
	value = strings.TrimSpace(value)
	if max > 0 {
		runes := []rune(value)
		if len(runes) > max {
			value = strings.TrimSpace(string(runes[:max]))
		}
	}
	return value
}

// demoAdminNotifyEmail returns the Settings → Security mailbox for demo lead alerts.
// Uses From Email (SMTP) or Outlook mailbox — never the SMTP auth username.
func demoAdminNotifyEmail(row *tables.TableSMTPConfig) string {
	if row == nil {
		return ""
	}
	if row.OutlookEnabled || row.EmailProvider == "outlook" {
		return strings.TrimSpace(row.OutlookEmail)
	}
	return strings.TrimSpace(row.FromEmail)
}

// resetPassword verifies a signed reset_token (from verify-otp) and sets a new password.
// Raw OTP alone is rejected — OTP must be verified first so the code is burned.
func (h *SessionHandler) resetPassword(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}
	var payload struct {
		Username    string `json:"username"`
		Email       string `json:"email"`
		OTP         string `json:"otp"`
		ResetToken  string `json:"reset_token"`
		NewPassword string `json:"new_password"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	payload.Username = strings.TrimSpace(payload.Username)
	payload.Email = strings.TrimSpace(payload.Email)
	payload.ResetToken = strings.TrimSpace(payload.ResetToken)
	if (payload.Username == "" && payload.Email == "") || payload.ResetToken == "" || payload.NewPassword == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Email, reset token, and new password are required. Verify OTP first.")
		return
	}
	if len(payload.NewPassword) > 128 {
		SendError(ctx, fasthttp.StatusBadRequest, "Password exceeds maximum allowed length (128 characters)")
		return
	}
	if failures := getPasswordPolicyFailures(payload.NewPassword); len(failures) > 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Password must include "+strings.Join(failures, ", "))
		return
	}

	var user *tables.TableUser
	if payload.Email != "" {
		if u, err := h.configStore.GetUserByEmail(ctx, payload.Email); err == nil {
			user = u
		}
	}
	if user == nil && payload.Username != "" {
		if u, err := h.configStore.GetUserByUsername(ctx, payload.Username); err == nil {
			user = u
		}
		if user == nil {
			if u, err := h.configStore.GetUserByEmail(ctx, payload.Username); err == nil {
				user = u
			}
		}
	}

	// Every token/account failure returns the same message, and the "same as current
	// password" check only runs after the token is proven valid, so this unauthenticated
	// endpoint reveals neither which accounts exist nor whether a guessed password is right.
	const invalidResetMsg = "Invalid or expired reset token. Please request a new verification code."
	claims, err := verifyPasswordResetToken(payload.ResetToken)
	if err != nil {
		SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
		return
	}
	otpRow, err := h.configStore.GetPasswordResetOTPByID(ctx, claims.OTPID)
	if err != nil {
		logger.Error("failed to load password reset OTP id=%d: %v", claims.OTPID, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Could not verify the reset request. Please try again shortly.")
		return
	}
	if otpRow == nil || otpRow.Used || time.Now().After(otpRow.ExpiresAt) {
		SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
		return
	}

	checkKeys := []string{claims.Username, claims.Email, payload.Username, payload.Email}
	if user != nil {
		checkKeys = append(checkKeys, user.Username, user.Email)
	}
	for _, rawKey := range checkKeys {
		k := strings.TrimSpace(rawKey)
		if k == "" {
			continue
		}
		if locked, retryAfter, _ := checkLoginLockout(h.configStore, ctx, k); locked {
			mins := lockoutRetryMinutes(ctx, retryAfter)
			ctx.Response.Header.Set("Retry-After", strconv.Itoa(int(retryAfter.Seconds())))
			SendError(ctx, fasthttp.StatusTooManyRequests, fmt.Sprintf("This account is temporarily locked due to too many failed login attempts. Try again in about %d minutes.", mins))
			return
		}
	}

	if user != nil {
		if !user.IsApproved() {
			SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
			return
		}
		if !strings.EqualFold(claims.Username, user.Username) && (claims.Email == "" || !strings.EqualFold(claims.Email, user.Email)) {
			SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
			return
		}
		if !strings.EqualFold(otpRow.Username, user.Username) {
			SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
			return
		}
		sameAsCurrent, cmpErr := encrypt.CompareHash(user.Password, payload.NewPassword)
		if cmpErr == nil && sameAsCurrent {
			SendError(ctx, fasthttp.StatusBadRequest, "New password must be different from your current password")
			return
		}
		targetOTPID := otpRow.ID

		hashed, err := encrypt.Hash(payload.NewPassword)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to hash password")
			return
		}
		user.Password = hashed
		user.UpdatedAt = time.Now()
		if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
			if err := h.configStore.UpdateUser(ctx, user, tx); err != nil {
				return fmt.Errorf("update password: %w", err)
			}
			if targetOTPID > 0 {
				if err := h.configStore.MarkPasswordResetOTPUsed(ctx, targetOTPID, tx); err != nil {
					return fmt.Errorf("consume password reset OTP: %w", err)
				}
			}
			// Terminate every active session in the same transaction as the password and OTP update.
			if err := h.configStore.DeleteSessionsByUsername(ctx, user.Username, tx); err != nil {
				return fmt.Errorf("revoke active sessions: %w", err)
			}
			return nil
		}); err != nil {
			logger.Error("failed to complete password reset for username=%s: %v", user.Username, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "Could not complete the password reset. Please try again shortly.")
			return
		}
		// The emailed code proves ownership, so the failed-login lock (which only guards
		// the old password) is lifted. The per-IP limit still applies.
		GetAuthCache().InvalidateUserSessions(user.Username)
		clearAccountLockouts(h.configStore, ctx, user.Username, user.Email)
		SendJSON(ctx, map[string]any{"message": "Password updated. You can sign in now."})
		return
	}

	// Super Admin flow
	adminName, adminEmail := h.getAdminCredentials(ctx)
	isSuperAdmin := isMatchingAdminIdentity(payload.Username, adminName, adminEmail) || isMatchingAdminIdentity(payload.Email, adminName, adminEmail)
	if !isSuperAdmin {
		SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
		return
	}
	if !isMatchingAdminIdentity(claims.Username, adminName, adminEmail) &&
		(claims.Email == "" || !isMatchingAdminIdentity(claims.Email, adminName, adminEmail)) {
		SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
		return
	}
	if !isMatchingAdminIdentity(otpRow.Username, adminName, adminEmail) &&
		(otpRow.Email == "" || !isMatchingAdminIdentity(otpRow.Email, adminName, adminEmail)) {
		SendError(ctx, fasthttp.StatusUnauthorized, invalidResetMsg)
		return
	}

	authConfig, err := h.configStore.GetAuthConfig(ctx)
	if err != nil || authConfig == nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Auth configuration is not available")
		return
	}

	if authConfig.AdminPassword != nil && authConfig.AdminPassword.GetValue() != "" {
		sameAsCurrent, cmpErr := encrypt.CompareHash(authConfig.AdminPassword.GetValue(), payload.NewPassword)
		if cmpErr == nil && sameAsCurrent {
			SendError(ctx, fasthttp.StatusBadRequest, "New password must be different from your current password")
			return
		}
	}

	newHashedPassword, err := encrypt.Hash(payload.NewPassword)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to hash password")
		return
	}

	authConfig.AdminPassword = schemas.NewSecretVar(newHashedPassword)
	if authConfig.AdminEmail == nil && adminEmail != "" {
		authConfig.AdminEmail = schemas.NewSecretVar(adminEmail)
	}
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		if err := h.configStore.UpdateAuthConfig(ctx, authConfig, tx); err != nil {
			return fmt.Errorf("update admin password: %w", err)
		}
		if err := h.configStore.MarkPasswordResetOTPUsed(ctx, otpRow.ID, tx); err != nil {
			return fmt.Errorf("consume password reset OTP: %w", err)
		}
		seen := make(map[string]struct{}, 3)
		for _, username := range []string{adminName, adminEmail, "admin"} {
			username = strings.TrimSpace(username)
			if username == "" || (strings.EqualFold(username, "admin") && strings.EqualFold(adminName, "admin") && username != "admin") {
				continue
			}
			key := strings.ToLower(username)
			if _, exists := seen[key]; exists {
				continue
			}
			seen[key] = struct{}{}
			if err := h.configStore.DeleteSessionsByUsername(ctx, username, tx); err != nil {
				return fmt.Errorf("revoke admin sessions for %s: %w", username, err)
			}
		}
		return nil
	}); err != nil {
		logger.Error("failed to complete admin password reset: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Could not complete the password reset. Please try again shortly.")
		return
	}

	for _, ident := range []string{adminName, adminEmail, "admin"} {
		if ident = strings.TrimSpace(ident); ident != "" {
			GetAuthCache().InvalidateUserSessions(ident)
		}
	}
	clearAccountLockouts(h.configStore, ctx, adminName, adminEmail, "admin")
	SendJSON(ctx, map[string]any{"message": "Password updated. You can sign in now."})
}

// updateUser handles PUT /api/session/users/{id} - Update user (Admin only)
func (h *SessionHandler) updateUser(ctx *fasthttp.RequestCtx) {
	if !h.isAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	id, ok := h.extractParam(ctx, "id")
	if !ok {
		return
	}

	existingUser, err := h.configStore.GetUserByID(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "User not found")
		return
	}

	if existingUser.Role == "admin" && !h.isSuperAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Cannot modify an admin account")
		return
	}
	if !h.callerMayManageRole(ctx, existingUser.Role) {
		SendError(ctx, fasthttp.StatusForbidden, roleBeyondCallerMessage)
		return
	}

	prevRole := existingUser.Role
	prevApproved := existingUser.IsApproved()
	prevUsername := existingUser.Username
	prevEmail := existingUser.Email
	roleChanged := false

	var raw struct {
		Username              string          `json:"username"`
		Password              string          `json:"password"`
		Role                  string          `json:"role"`
		Email                 *string         `json:"email"`
		Status                *string         `json:"status"`
		Budget                *float64        `json:"budget"`
		RateLimit             *int            `json:"rate_limit"`
		AllowedPromptRepos    json.RawMessage `json:"allowed_prompt_repos"`
		AllowedSections       json.RawMessage `json:"allowed_sections"`
		RbacPermissionIDs     json.RawMessage `json:"rbac_permission_ids"`
		SendTemporaryPassword bool            `json:"send_temporary_password"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &raw); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	var allowedSectionsPtr *string
	if val, ok := parseRawStringOrSlice(raw.AllowedSections); ok {
		allowedSectionsPtr = &val
	}
	var allowedPromptReposPtr *string
	if val, ok := parseRawStringOrSlice(raw.AllowedPromptRepos); ok {
		allowedPromptReposPtr = &val
	}
	var rbacPermissionIDsPtr *string
	if val, ok := parseRawStringOrSlice(raw.RbacPermissionIDs); ok {
		normalized := formatRbacPermissionIDs(parseRbacPermissionIDs(val))
		rbacPermissionIDsPtr = &normalized
	}
	payload := struct {
		Username              string
		Password              string
		Role                  string
		Email                 *string
		Status                *string
		Budget                *float64
		RateLimit             *int
		AllowedPromptRepos    *string
		AllowedSections       *string
		RbacPermissionIDs     *string
		SendTemporaryPassword bool
	}{
		Username:              raw.Username,
		Password:              raw.Password,
		Role:                  raw.Role,
		Email:                 raw.Email,
		Status:                raw.Status,
		Budget:                raw.Budget,
		RateLimit:             raw.RateLimit,
		AllowedPromptRepos:    allowedPromptReposPtr,
		AllowedSections:       allowedSectionsPtr,
		RbacPermissionIDs:     rbacPermissionIDsPtr,
		SendTemporaryPassword: raw.SendTemporaryPassword,
	}
	if msg := scopedAdminTargetGuard(ctx, h.configStore, existingUser.Username, existingUser.Role); msg != "" {
		SendError(ctx, fasthttp.StatusForbidden, msg)
		return
	}
	if session, scoped := callerIsScopedAdmin(ctx, h.configStore); scoped && strings.EqualFold(session.Username, existingUser.Username) {
		changesOwnGrants := (payload.AllowedSections != nil && *payload.AllowedSections != existingUser.AllowedSections) ||
			(payload.Budget != nil && *payload.Budget != existingUser.Budget) ||
			(payload.RateLimit != nil && *payload.RateLimit != existingUser.RateLimit) ||
			(payload.Role != "" && !strings.EqualFold(payload.Role, existingUser.Role)) ||
			(payload.Status != nil && *payload.Status != existingUser.Status)
		if changesOwnGrants {
			SendError(ctx, fasthttp.StatusForbidden, "You cannot change your own role, status, sections, budget or rate limit")
			return
		}
	}
	if payload.AllowedSections != nil && *payload.AllowedSections != existingUser.AllowedSections &&
		!callerSectionsCover(ctx, h.configStore, *payload.AllowedSections) {
		SendError(ctx, fasthttp.StatusForbidden, "You can only grant sections you have access to yourself")
		return
	}

	if newName := strings.TrimSpace(payload.Username); newName != "" && newName != existingUser.Username {
		if len(newName) > 128 {
			SendError(ctx, fasthttp.StatusBadRequest, "Username exceeds maximum allowed length")
			return
		}
		reserved := strings.EqualFold(newName, "admin")
		if authConfig, err := h.configStore.GetAuthConfig(ctx); err == nil && authConfig != nil && authConfig.AdminUserName != nil &&
			strings.EqualFold(newName, strings.TrimSpace(authConfig.AdminUserName.GetValue())) {
			reserved = true
		}
		if reserved {
			SendError(ctx, fasthttp.StatusBadRequest, "Username matches the built-in admin account. Use a different username.")
			return
		}
		if other, err := h.configStore.GetUserByUsername(ctx, newName); err == nil && other != nil && other.ID != existingUser.ID {
			SendError(ctx, fasthttp.StatusConflict, "Username is already taken")
			return
		}
		if usernameCaseConflict(ctx, h.configStore, newName, existingUser.ID) {
			SendError(ctx, fasthttp.StatusConflict, "Username is already taken (usernames are not case-sensitive)")
			return
		}
		existingUser.Username = newName
	}
	if payload.Email != nil {
		newEmail := strings.TrimSpace(strings.ToLower(*payload.Email))
		if newEmail == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "Email cannot be empty")
			return
		}
		if !isValidEmail(newEmail) {
			SendError(ctx, fasthttp.StatusBadRequest, "Invalid email address format")
			return
		}
		if !h.assertEmailAvailable(ctx, newEmail, existingUser.ID) {
			return
		}
		existingUser.Email = newEmail
	}
	if payload.Status != nil && (*payload.Status == tables.UserStatusApproved || *payload.Status == tables.UserStatusPending || *payload.Status == tables.UserStatusRejected || *payload.Status == tables.UserStatusDisabled) {
		if *payload.Status == tables.UserStatusDisabled && existingUser.Status != tables.UserStatusDisabled {
			existingUser.StatusBeforeDisable = existingUser.Status
		}
		if *payload.Status != tables.UserStatusDisabled {
			existingUser.StatusBeforeDisable = ""
		}
		existingUser.Status = *payload.Status
	}
	tempPassword := ""
	if payload.SendTemporaryPassword {
		if strings.TrimSpace(existingUser.Email) == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "Email is required to send a temporary password")
			return
		}
		if block := temporaryPasswordMailReady(h.configStore, ctx); block != "" {
			SendError(ctx, fasthttp.StatusBadRequest, block)
			return
		}
		generated, genErr := generateTemporaryPassword()
		if genErr != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to generate a temporary password")
			return
		}
		tempPassword = generated
		payload.Password = generated
	}
	if payload.Password != "" {
		if failures := getPasswordPolicyFailures(payload.Password); len(failures) > 0 {
			SendError(ctx, fasthttp.StatusBadRequest, "Password must include "+strings.Join(failures, ", "))
			return
		}
		hashedPassword, err := encrypt.Hash(payload.Password)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to hash password")
			return
		}
		existingUser.Password = hashedPassword
		if payload.SendTemporaryPassword {
			existingUser.MustChangePassword = true
		}
	}
	if payload.Role != "" {
		role, ok := h.normalizeUserRole(ctx, payload.Role)
		if !ok {
			SendError(ctx, fasthttp.StatusBadRequest, "Unknown role — create it under Roles & Permissions first, or use admin/user")
			return
		}
		if role == "admin" && prevRole != "admin" && !h.isSuperAdmin(ctx) {
			SendError(ctx, fasthttp.StatusForbidden, "Only a super admin can promote users to admin")
			return
		}
		if prevRole == "admin" && role != "admin" && !h.isSuperAdmin(ctx) {
			SendError(ctx, fasthttp.StatusForbidden, "Only a super admin can change an admin account role")
			return
		}
		if !h.callerMayManageRole(ctx, role) {
			SendError(ctx, fasthttp.StatusForbidden, roleBeyondCallerMessage)
			return
		}
		if msg := scopedAdminTargetGuard(ctx, h.configStore, existingUser.Username, role); msg != "" && role != prevRole {
			SendError(ctx, fasthttp.StatusForbidden, msg)
			return
		}
		existingUser.Role = role
		roleChanged = role != prevRole
	}
	// Partial updates (e.g. Roles & Permissions only sends role/allowed_sections)
	// must not reset budget or rate limit to zero.
	if payload.Budget != nil {
		if *payload.Budget < 0 {
			SendError(ctx, fasthttp.StatusBadRequest, "Budget cannot be negative")
			return
		}
		if err := h.checkUserBudgetAgainstTeams(ctx, existingUser.ID, *payload.Budget); err != nil {
			sendBudgetAllocationError(ctx, err)
			return
		}
		existingUser.Budget = *payload.Budget
	}
	if payload.RateLimit != nil {
		if *payload.RateLimit < 0 {
			SendError(ctx, fasthttp.StatusBadRequest, "Rate limit cannot be negative")
			return
		}
		existingUser.RateLimit = *payload.RateLimit
	}
	if payload.AllowedPromptRepos != nil {
		existingUser.AllowedPromptRepos = *payload.AllowedPromptRepos
	}
	if payload.AllowedSections != nil {
		existingUser.AllowedSections = *payload.AllowedSections
	}
	existingUser.AllowedSections = ensureUserRoleAllowedSections(existingUser.Role, existingUser.AllowedSections)
	if payload.RbacPermissionIDs != nil {
		existingUser.RbacPermissionIDs = *payload.RbacPermissionIDs
	}
	// Per-user RBAC raises apply only to built-in "user"; clear when promoted.
	if existingUser.Role != "user" {
		existingUser.RbacPermissionIDs = ""
	}
	if existingUser.Role == "admin" || existingUser.Role == "sub_admin" {
		existingUser.Budget = 0
		existingUser.RateLimit = 0
	}
	existingUser.UpdatedAt = time.Now()

	syncSessions := func(tx *gorm.DB) error {
		mustRevokeSessions := payload.Password != "" || payload.SendTemporaryPassword ||
			(payload.Status != nil && (*payload.Status == tables.UserStatusRejected || *payload.Status == tables.UserStatusPending || *payload.Status == tables.UserStatusDisabled))
		if mustRevokeSessions {
			if err := h.configStore.DeleteSessionsByUsername(ctx, existingUser.Username, tx); err != nil {
				return fmt.Errorf("revoke sessions for updated user: %w", err)
			}
			if prevUsername != "" && prevUsername != existingUser.Username {
				if err := h.configStore.DeleteSessionsByUsername(ctx, prevUsername, tx); err != nil {
					return fmt.Errorf("revoke sessions for previous username: %w", err)
				}
			}
			return nil
		}
		if roleChanged {
			if err := h.configStore.UpdateSessionsRoleByUsername(ctx, existingUser.Username, existingUser.Role, tx); err != nil {
				return fmt.Errorf("refresh sessions for updated user role: %w", err)
			}
			if prevUsername != "" && prevUsername != existingUser.Username {
				if err := h.configStore.UpdateSessionsRoleByUsername(ctx, prevUsername, existingUser.Role, tx); err != nil {
					return fmt.Errorf("refresh sessions for previous username: %w", err)
				}
			}
		}
		return nil
	}
	if err := h.persistUserWithGovernance(ctx, existingUser, false, syncSessions); err != nil {
		logger.Error("failed to update governance user username=%s: %v", existingUser.Username, err)
		SendError(ctx, fasthttp.StatusInternalServerError, userUpdateFailureMessage(err))
		return
	}

	if payload.Password != "" {
		clearAccountLockouts(h.configStore, ctx, existingUser.Username, existingUser.Email)
	}
	// Drop cached session rows so Workspace Access / role changes apply on the next request
	// instead of waiting for the auth-cache TTL.
	GetAuthCache().InvalidateUserSessions(existingUser.Username)
	if prevUsername != "" && prevUsername != existingUser.Username {
		GetAuthCache().InvalidateUserSessions(prevUsername)
	}

	if h.promptLifecycle != nil {
		// User row already committed — prompt sync must not turn Edit into a 500.
		if err := h.promptLifecycle.OnUserUpdated(ctx, existingUser, prevEmail, prevUsername); err != nil {
			logger.Error("user update persisted but Prompt Repository sync failed id=%s: %v", existingUser.ID, err)
		}
		if prevApproved && !existingUser.IsApproved() {
			if err := h.promptLifecycle.OnUserDeleted(ctx, existingUser); err != nil {
				logger.Error("user deactivation persisted but Prompt Repository archive failed id=%s: %v", existingUser.ID, err)
			}
		} else if !prevApproved && existingUser.IsApproved() {
			if err := h.promptLifecycle.OnUserCreated(ctx, existingUser, false); err != nil {
				logger.Error("user activation persisted but Prompt Repository restore failed id=%s: %v", existingUser.ID, err)
			}
		}
	}

	existingUser.Password = ""
	emailSent := false
	emailErrMsg := ""
	if tempPassword != "" {
		emailSent, emailErrMsg = trySendTemporaryPasswordEmail(h.configStore, ctx, existingUser.Username, existingUser.Email, tempPassword)
	}
	SendJSON(ctx, struct {
		*tables.TableUser
		EmailSent  bool   `json:"email_sent"`
		EmailError string `json:"email_error,omitempty"`
	}{
		TableUser:  existingUser,
		EmailSent:  emailSent,
		EmailError: emailErrMsg,
	})
}

// deleteUser handles DELETE /api/session/users/{id} - Delete user (Admin only)
func (h *SessionHandler) deleteUser(ctx *fasthttp.RequestCtx) {
	if !h.isAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	id, ok := h.extractParam(ctx, "id")
	if !ok {
		return
	}

	existing, err := h.configStore.GetUserByID(ctx, id)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, fasthttp.StatusNotFound, "User not found")
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to load user: "+err.Error())
		return
	}

	if existing.Role == "admin" && !h.isSuperAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Cannot delete an admin account")
		return
	}
	if !h.callerMayManageRole(ctx, existing.Role) {
		SendError(ctx, fasthttp.StatusForbidden, roleBeyondCallerMessage)
		return
	}
	if msg := scopedAdminTargetGuard(ctx, h.configStore, existing.Username, existing.Role); msg != "" {
		SendError(ctx, fasthttp.StatusForbidden, msg)
		return
	}
	if token := sessionToken(ctx); token != "" {
		if sess, _ := h.configStore.GetSession(ctx, token); sess != nil && strings.EqualFold(sess.Username, existing.Username) {
			SendError(ctx, fasthttp.StatusBadRequest, "You cannot delete your own account")
			return
		}
	}

	// Send rejection/account termination email notification to the user before removing the account
	if existing.Email != "" {
		_, _ = trySendRegistrationDecisionEmail(h.configStore, ctx, existing.Username, existing.Email, "rejected")
	}

	if err := purgeUserRelations(ctx, h.configStore, h.promptLifecycle, existing); err != nil {
		logger.Error("failed to delete user and related records id=%s: %v", id, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to delete user and related records: "+err.Error())
		return
	}
	h.evictUserGovernanceMemory(ctx, id)

	SendJSON(ctx, map[string]any{
		"message": "User deleted successfully",
	})
}

// register handles POST /api/session/register - public self-registration (pending approval).
func (h *SessionHandler) register(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "User registration is not available")
		return
	}
	var payload struct {
		Username string `json:"username"`
		Email    string `json:"email"`
		Password string `json:"password"`
		Role     string `json:"role"`
		TeamID   string `json:"team_id"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	payload.Username = strings.TrimSpace(payload.Username)
	payload.Email = strings.TrimSpace(strings.ToLower(payload.Email))
	payload.Password = strings.TrimSpace(payload.Password)
	passwordDeferred := payload.Password == ""
	if payload.Username == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Username is required")
		return
	}
	if len(payload.Username) > 128 || len(payload.Password) > 128 || len(payload.Email) > 254 {
		SendError(ctx, fasthttp.StatusBadRequest, "Username, email, or password exceeds maximum allowed length")
		return
	}
	if payload.Email == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Email is required")
		return
	}
	if !isValidEmail(payload.Email) {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid email address format")
		return
	}

	// The built-in admin's identifiers ("admin", its username and its email) are reserved:
	// a shadow account could otherwise capture the admin's forgot-password / forgot-username mail.
	adminName, adminEmail := h.getAdminCredentials(ctx)
	if isMatchingAdminIdentity(payload.Username, adminName, adminEmail) {
		SendError(ctx, fasthttp.StatusConflict, "Username is unavailable. Try a different username.")
		return
	}
	if isMatchingAdminIdentity(payload.Email, adminName, adminEmail) {
		SendError(ctx, fasthttp.StatusConflict, "This email is already registered with another account")
		return
	}

	if !passwordDeferred {
		if failures := getPasswordPolicyFailures(payload.Password); len(failures) > 0 {
			SendError(ctx, fasthttp.StatusBadRequest, "Password must include "+strings.Join(failures, ", "))
			return
		}
	} else {
		generated, genErr := generateTemporaryPassword()
		if genErr != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to prepare registration")
			return
		}
		payload.Password = generated
	}
	// Public registration always assigns the default "user" role.
	// Elevated/Admin privileges must be explicitly granted by an existing administrator.
	payload.Role = "user"
	requestedTeamID, ok := h.signupTeamID(ctx, payload.TeamID)
	if !ok {
		return
	}

	hashedPassword, err := encrypt.Hash(payload.Password)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to hash password")
		return
	}

	// With SMTP on, prove email ownership before the request reaches the admin queue.
	verifyEmail := smtpEnabled(h.configStore, ctx)
	initialStatus := tables.UserStatusPending
	if verifyEmail {
		initialStatus = tables.UserStatusEmailUnverified
	}

	now := time.Now()
	existing, lookupErr := h.configStore.GetUserByUsername(ctx, payload.Username)
	if lookupErr != nil && !errors.Is(lookupErr, configstore.ErrNotFound) {
		logger.Error("register: failed to lookup username=%s: %v", payload.Username, lookupErr)
		SendError(ctx, fasthttp.StatusInternalServerError, "Could not process registration. Please try again shortly.")
		return
	}
	excludeID := ""
	if existing != nil {
		excludeID = existing.ID
	}
	if usernameCaseConflict(ctx, h.configStore, payload.Username, excludeID) {
		SendError(ctx, fasthttp.StatusConflict, "This username is already registered. Please choose a different username.")
		return
	}
	if existing != nil {
		// No-SMTP deferred sign-up stuck on set-password: same email may re-open and get a fresh token
		// instead of a permanent 409 that leaves username/email held with no UI path forward.
		if existing.Status == tables.UserStatusPending && existing.MustChangePassword &&
			passwordDeferred && strings.EqualFold(existing.Email, payload.Email) {
			existing.RequestedTeamID = requestedTeamID
			existing.UpdatedAt = now
			if err := h.configStore.UpdateUser(ctx, existing); err != nil {
				SendError(ctx, fasthttp.StatusInternalServerError, "Failed to submit registration")
				return
			}
			h.respondRegistered(ctx, existing, false, false)
			return
		}
		if existing.IsApproved() || existing.Status == tables.UserStatusPending {
			SendError(ctx, fasthttp.StatusConflict, alreadyRegisteredMessage(existing))
			return
		}
		// An unverified sign-up stays reserved while its emailed code is still valid.
		// Overwriting it (even with the same email) would swap in a new password that the
		// real owner then unknowingly activates by entering their code.
		if existing.Status == tables.UserStatusEmailUnverified {
			if wait := time.Until(existing.UpdatedAt.Add(passwordResetOTPTTL)); wait > 0 {
				// Owner resubmitting: same password, or deferred-password flow with matching email.
				samePassword := false
				if !passwordDeferred {
					if ok, cmpErr := encrypt.CompareHash(existing.Password, payload.Password); cmpErr == nil && ok {
						samePassword = true
					}
				} else if strings.EqualFold(existing.Email, payload.Email) {
					samePassword = true
				}
				if samePassword {
					if !strings.EqualFold(existing.Email, payload.Email) {
						if !h.assertEmailAvailable(ctx, payload.Email, existing.ID) {
							return
						}
						existing.Email = payload.Email
					}
					existing.Status = initialStatus
					existing.RequestedTeamID = requestedTeamID
					existing.UpdatedAt = now
					if passwordDeferred {
						existing.MustChangePassword = true
					}
					if err := h.configStore.UpdateUser(ctx, existing); err != nil {
						SendError(ctx, fasthttp.StatusInternalServerError, "Failed to submit registration")
						return
					}
					h.respondRegistered(ctx, existing, verifyEmail, false)
					return
				}
				SendError(ctx, fasthttp.StatusConflict, fmt.Sprintf(
					"This username has a sign-up waiting for email verification. Enter the emailed code (or use Resend Code), or try again in about %d minutes.",
					retryMinutes(wait)))
				return
			}
		}
		// Rejected accounts stay denied until an admin Accepts them — no public re-signup bypass.
		if existing.Status == tables.UserStatusRejected {
			SendError(ctx, fasthttp.StatusConflict, alreadyRegisteredMessage(existing))
			return
		}
		// Abandoned never-verified users may request access again — but never over an
		// account the identity provider manages or one that still owns teams/keys, or the
		// new sign-up would inherit a real employee's access once it is re-activated.
		if !h.registrationMayReuse(ctx, existing) {
			SendError(ctx, fasthttp.StatusConflict, "Username is already registered")
			return
		}
		if !h.assertEmailAvailable(ctx, payload.Email, existing.ID) {
			return
		}
		// Count only accepted registrations — duplicate/conflict attempts must not lock out a new email.
		if consumeRegistrationQuota(h.configStore, ctx) {
			SendError(ctx, fasthttp.StatusTooManyRequests, "Too many registration requests from this network. Please try again later.")
			return
		}
		existing.Email = payload.Email
		existing.Password = hashedPassword
		existing.Role = "user"
		existing.Status = initialStatus
		existing.RequestedTeamID = requestedTeamID
		existing.ReviewedAt = nil
		existing.UpdatedAt = now
		// Drop any leftover grants from a prior denied/abandoned row so Accept cannot revive them.
		h.clearRegistrationReuseGrants(existing)
		existing.MustChangePassword = passwordDeferred
		if err := h.configStore.UpdateUser(ctx, existing); err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to submit registration")
			return
		}
		h.respondRegistered(ctx, existing, verifyEmail, true)
		return
	}

	if !h.assertEmailAvailable(ctx, payload.Email, "") {
		return
	}
	if h.rejectIfProductUsersFull(ctx) {
		return
	}
	// Count only accepted registrations — duplicate/conflict attempts must not lock out a new email.
	if consumeRegistrationQuota(h.configStore, ctx) {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many registration requests from this network. Please try again later.")
		return
	}

	user := &tables.TableUser{
		ID:                 uuid.New().String(),
		Username:           payload.Username,
		Email:              payload.Email,
		Password:           hashedPassword,
		Role:               payload.Role,
		Status:             initialStatus,
		RequestedTeamID:    requestedTeamID,
		MustChangePassword: passwordDeferred,
		CreatedAt:          now,
		UpdatedAt:          now,
	}
	if err := h.configStore.CreateUser(ctx, user); err != nil {
		logger.Error("failed to register user username=%s: %v", payload.Username, err)
		errLower := strings.ToLower(err.Error())
		if strings.Contains(errLower, "duplicate") || strings.Contains(errLower, "unique") {
			if strings.Contains(errLower, "email") {
				SendError(ctx, fasthttp.StatusConflict, "This email is already registered with another account")
				return
			}
			SendError(ctx, fasthttp.StatusConflict, "Username is already registered")
			return
		}
		if strings.Contains(errLower, "column") && (strings.Contains(errLower, "status") || strings.Contains(errLower, "email") || strings.Contains(errLower, "reviewed_at")) {
			SendError(ctx, fasthttp.StatusInternalServerError, "Database is missing user registration columns; restart the server to apply migrations")
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to submit registration")
		return
	}

	h.respondRegistered(ctx, user, verifyEmail, true)
}

// registrationMayReuse reports whether a public sign-up may overwrite an existing row.
// Rejected rows are never reusable — admin Accept is the only restore path.
// Only abandoned email_unverified rows (OTP TTL expired, no IdP link, no teams/keys) may be overwritten.
func (h *SessionHandler) registrationMayReuse(ctx *fasthttp.RequestCtx, existing *tables.TableUser) bool {
	if existing.Status != tables.UserStatusEmailUnverified {
		return false
	}
	if time.Since(existing.UpdatedAt) <= passwordResetOTPTTL {
		return false
	}
	if strings.TrimSpace(existing.ExternalID) != "" {
		return false
	}
	if r := strings.ToLower(strings.TrimSpace(existing.Role)); r != "" && r != "user" {
		return false
	}
	if ws, ok := configstore.AsWorkspaceStore(h.configStore); ok && ws != nil {
		if teams, err := ws.ListTeamsForUser(ctx, existing.ID); err != nil || len(teams) > 0 {
			return false
		}
		if vks, err := ws.ListVirtualKeysForUser(ctx, existing.ID); err != nil || len(vks) > 0 {
			return false
		}
	}
	return true
}

// clearRegistrationReuseGrants strips privileges that must not survive a denied → re-register cycle.
func (h *SessionHandler) clearRegistrationReuseGrants(user *tables.TableUser) {
	if user == nil {
		return
	}
	user.AllowedSections = ""
	user.AllowedPromptRepos = ""
	user.Budget = 0
	user.RateLimit = 0
	user.BudgetID = nil
	user.RateLimitID = nil
	user.MustChangePassword = false
	user.ExternalID = ""
}

// reviewTargetGuard applies the same role guards as edit/delete to approve/reject and
// limits both to sign-ups still awaiting review. Returns false after sending an error.
// Approve requires email-verified pending; deny also allows cleaning up unverified rows.
func (h *SessionHandler) reviewTargetGuard(ctx *fasthttp.RequestCtx, user *tables.TableUser, forApprove bool) bool {
	if forApprove {
		if user.Status == tables.UserStatusEmailUnverified {
			SendError(ctx, fasthttp.StatusConflict, "This sign-up has not verified email yet. Wait for verification, or Deny to remove the request.")
			return false
		}
		// Incomplete self-signup (still on set-password) cannot be Accepted from Pending.
		// Rejected / disabled restores may still carry must_change_password (e.g. temp password) —
		// admin Accept is allowed; first login enforces the password change.
		if user.MustChangePassword && user.Status == tables.UserStatusPending {
			SendError(ctx, fasthttp.StatusConflict, "This sign-up must set a password before Accept. Wait for the applicant to finish, or Deny / Delete the request.")
			return false
		}
		if user.Status != tables.UserStatusPending && user.Status != tables.UserStatusRejected && user.Status != tables.UserStatusDisabled {
			SendError(ctx, fasthttp.StatusConflict, "Only pending, rejected, or disabled accounts can be approved. Use Edit to change an existing account.")
			return false
		}
	} else if user.Status != tables.UserStatusPending && user.Status != tables.UserStatusEmailUnverified && user.Status != tables.UserStatusApproved {
		SendError(ctx, fasthttp.StatusConflict, "Only pending, unverified, or approved accounts can be denied.")
		return false
	}
	if user.Role == "admin" && !h.isSuperAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Cannot modify an admin account")
		return false
	}
	if !h.callerMayManageRole(ctx, user.Role) {
		SendError(ctx, fasthttp.StatusForbidden, roleBeyondCallerMessage)
		return false
	}
	if msg := scopedAdminTargetGuard(ctx, h.configStore, user.Username, user.Role); msg != "" {
		SendError(ctx, fasthttp.StatusForbidden, msg)
		return false
	}
	if !forApprove {
		if token := sessionToken(ctx); token != "" {
			if sess, _ := h.configStore.GetSession(ctx, token); sess != nil && strings.EqualFold(sess.Username, user.Username) {
				SendError(ctx, fasthttp.StatusBadRequest, "You cannot deny your own account")
				return false
			}
		}
	}
	return true
}

// approveUser handles POST /api/session/users/{id}/approve
func (h *SessionHandler) approveUser(ctx *fasthttp.RequestCtx) {
	if !h.isAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	id, ok := h.extractParam(ctx, "id")
	if !ok {
		return
	}
	user, err := h.configStore.GetUserByID(ctx, id)
	if err != nil || user == nil {
		SendError(ctx, fasthttp.StatusNotFound, "User not found")
		return
	}
	if !h.reviewTargetGuard(ctx, user, true) {
		return
	}
	now := time.Now()
	user.Status = tables.UserStatusApproved
	user.ReviewedAt = &now
	user.UpdatedAt = now
	if err := h.configStore.UpdateUser(ctx, user); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to approve user: "+err.Error())
		return
	}
	if err := h.assignRequestedTeam(ctx, user); err != nil {
		// Approval already committed — keep Accept successful and log side-effect failures.
		logger.Error("failed to assign approved user %s to requested team: %v", user.Username, err)
	}
	h.syncUserGovernanceMemory(ctx, user)
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnUserCreated(ctx, user, true); err != nil {
			logger.Error("failed to sync Prompt Repository for approved user=%s: %v", user.ID, err)
		}
	}
	emailSent, emailErr := trySendRegistrationDecisionEmail(h.configStore, ctx, user.Username, user.Email, "approved")
	user.Password = ""
	SendJSON(ctx, map[string]any{
		"id":          user.ID,
		"username":    user.Username,
		"email":       user.Email,
		"role":        user.Role,
		"status":      user.Status,
		"reviewed_at": user.ReviewedAt,
		"updated_at":  user.UpdatedAt,
		"email_sent":  emailSent,
		"email_error": emailErr,
	})
}

// rejectUser handles POST /api/session/users/{id}/reject
func (h *SessionHandler) rejectUser(ctx *fasthttp.RequestCtx) {
	if !h.isAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	id, ok := h.extractParam(ctx, "id")
	if !ok {
		return
	}
	user, err := h.configStore.GetUserByID(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "User not found")
		return
	}
	if !h.reviewTargetGuard(ctx, user, false) {
		return
	}
	// Incomplete sign-ups (never finished OTP and/or password) must not land in Rejected Users —
	// that would let Accept later bypass the remaining steps. Remove them instead (matches email review).
	if user.Status == tables.UserStatusEmailUnverified ||
		(user.MustChangePassword && user.Status == tables.UserStatusPending) {
		username := user.Username
		userID := user.ID
		if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
			if err := h.configStore.DeleteSessionsByUsername(ctx, username, tx); err != nil {
				return fmt.Errorf("revoke incomplete user's sessions: %w", err)
			}
			if err := h.configStore.DeleteUser(ctx, userID, tx); err != nil {
				return fmt.Errorf("delete incomplete registration: %w", err)
			}
			return nil
		}); err != nil {
			logger.Error("failed to remove incomplete registration id=%s: %v", userID, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to remove incomplete registration: "+err.Error())
			return
		}
		GetAuthCache().InvalidateUserSessions(username)
		h.evictUserGovernanceMemory(ctx, userID)
		if h.promptLifecycle != nil {
			if err := h.promptLifecycle.OnUserDeleted(ctx, user); err != nil {
				logger.Error("incomplete registration removed but Prompt Repository archive failed id=%s: %v", userID, err)
			}
		}
		SendJSON(ctx, map[string]any{
			"message": "Incomplete registration removed",
			"id":      userID,
			"status":  "deleted",
		})
		return
	}
	now := time.Now()
	user.Status = tables.UserStatusRejected
	user.ReviewedAt = &now
	user.UpdatedAt = now
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		if err := h.configStore.UpdateUser(ctx, user, tx); err != nil {
			return fmt.Errorf("update rejected user: %w", err)
		}
		if err := h.configStore.DeleteSessionsByUsername(ctx, user.Username, tx); err != nil {
			return fmt.Errorf("revoke rejected user's sessions: %w", err)
		}
		return nil
	}); err != nil {
		logger.Error("failed to reject user and revoke sessions id=%s: %v", user.ID, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to reject user and revoke sessions: "+err.Error())
		return
	}
	GetAuthCache().InvalidateUserSessions(user.Username)
	h.evictUserGovernanceMemory(ctx, user.ID)
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnUserDeleted(ctx, user); err != nil {
			// Rejection already committed — do not turn a prompt-folder sync issue into a 500.
			logger.Error("user rejection persisted but Prompt Repository archive failed id=%s: %v", user.ID, err)
		}
	}
	emailSent, emailErr := trySendRegistrationDecisionEmail(h.configStore, ctx, user.Username, user.Email, "rejected")
	SendJSON(ctx, map[string]any{
		"message":     "Registration denied",
		"id":          user.ID,
		"status":      user.Status,
		"email_sent":  emailSent,
		"email_error": emailErr,
	})
}

// blockUser handles POST /api/session/users/{id}/block
func (h *SessionHandler) blockUser(ctx *fasthttp.RequestCtx) {
	if !h.isAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	id, ok := h.extractParam(ctx, "id")
	if !ok {
		return
	}
	user, err := h.configStore.GetUserByID(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "User not found")
		return
	}
	adminName, adminEmail := h.getAdminCredentials(ctx)
	if isMatchingAdminIdentity(user.Username, adminName, adminEmail) || (user.Email != "" && isMatchingAdminIdentity(user.Email, adminName, adminEmail)) {
		SendError(ctx, fasthttp.StatusForbidden, "Cannot block the primary root administrator")
		return
	}
	if user.Role == "admin" && !h.isSuperAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Cannot block an administrator account")
		return
	}
	if token := sessionToken(ctx); token != "" {
		if sess, _ := h.configStore.GetSession(ctx, token); sess != nil {
			if strings.EqualFold(sess.Username, user.Username) || (user.Email != "" && strings.EqualFold(sess.Username, user.Email)) {
				SendError(ctx, fasthttp.StatusBadRequest, "You cannot block your own account")
				return
			}
			if isMatchingAdminIdentity(sess.Username, adminName, adminEmail) && isMatchingAdminIdentity(user.Username, adminName, adminEmail) {
				SendError(ctx, fasthttp.StatusBadRequest, "You cannot block your own account")
				return
			}
		}
	}
	if user.Status != tables.UserStatusApproved && user.Status != tables.UserStatusRejected && user.Status != tables.UserStatusPending {
		SendError(ctx, fasthttp.StatusBadRequest, "Only approved, pending, or denied accounts can be blocked")
		return
	}
	now := time.Now()
	user.StatusBeforeDisable = user.Status
	user.Status = tables.UserStatusDisabled
	user.UpdatedAt = now
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		if err := h.configStore.UpdateUser(ctx, user, tx); err != nil {
			return fmt.Errorf("update blocked user: %w", err)
		}
		if err := h.configStore.DeleteSessionsByUsername(ctx, user.Username, tx); err != nil {
			return fmt.Errorf("revoke blocked user's sessions: %w", err)
		}
		return nil
	}); err != nil {
		logger.Error("failed to block user and revoke sessions id=%s: %v", user.ID, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to block user and revoke sessions: "+err.Error())
		return
	}
	GetAuthCache().InvalidateUserSessions(user.Username)
	h.evictUserGovernanceMemory(ctx, user.ID)
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnUserDeleted(ctx, user); err != nil {
			// Block already committed — do not surface prompt-folder sync as Internal Server Error.
			logger.Error("user block persisted but Prompt Repository archive failed id=%s: %v", user.ID, err)
		}
	}
	emailSent, emailErr := trySendAccountBlockStatusEmail(h.configStore, ctx, user.Username, user.Email, true)
	SendJSON(ctx, map[string]any{
		"message":     "User blocked",
		"id":          user.ID,
		"status":      user.Status,
		"email_sent":  emailSent,
		"email_error": emailErr,
	})
}

// unblockUser handles POST /api/session/users/{id}/unblock
func (h *SessionHandler) unblockUser(ctx *fasthttp.RequestCtx) {
	if !h.isAdmin(ctx) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
		return
	}
	id, ok := h.extractParam(ctx, "id")
	if !ok {
		return
	}
	user, err := h.configStore.GetUserByID(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "User not found")
		return
	}
	if user.Status != tables.UserStatusDisabled {
		SendError(ctx, fasthttp.StatusBadRequest, "Only blocked users can be unblocked")
		return
	}
	now := time.Now()
	restore := strings.TrimSpace(user.StatusBeforeDisable)
	switch restore {
	case tables.UserStatusPending, tables.UserStatusRejected, tables.UserStatusApproved:
		user.Status = restore
	default:
		// Legacy rows blocked before status_before_disable existed.
		user.Status = tables.UserStatusApproved
	}
	user.StatusBeforeDisable = ""
	user.UpdatedAt = now
	if err := h.configStore.UpdateUser(ctx, user); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to unblock user: "+err.Error())
		return
	}
	clearAccountLockouts(h.configStore, ctx, user.Username, user.Email)
	if user.Status == tables.UserStatusApproved {
		h.syncUserGovernanceMemory(ctx, user)
		if h.promptLifecycle != nil {
			if err := h.promptLifecycle.OnUserCreated(ctx, user, false); err != nil {
				// Unblock already committed — do not surface prompt-folder sync as Internal Server Error.
				logger.Error("user unblock persisted but Prompt Repository restore failed id=%s: %v", user.ID, err)
			}
		}
	} else {
		// Restored to pending/rejected — keep them out of live governance memory.
		h.evictUserGovernanceMemory(ctx, user.ID)
	}
	userEmail := strings.TrimSpace(user.Email)
	if userEmail == "" && strings.Contains(user.Username, "@") {
		userEmail = strings.TrimSpace(user.Username)
	}
	emailSent, emailErr := trySendAccountBlockStatusEmail(h.configStore, ctx, user.Username, userEmail, false)
	SendJSON(ctx, map[string]any{
		"message":     "User unblocked",
		"id":          user.ID,
		"status":      user.Status,
		"email_sent":  emailSent,
		"email_error": emailErr,
	})
}

// changeTemporaryPassword handles POST /api/session/change-temporary-password
// Allows a user signing in with a temporary password to immediately set their permanent password.
func (h *SessionHandler) changeTemporaryPassword(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusForbidden, "Authentication is not enabled")
		return
	}
	token := string(ctx.Request.Header.Peek("Authorization"))
	token = strings.TrimPrefix(token, "Bearer ")
	if token == "" {
		token = string(ctx.Request.Header.Cookie("token"))
	}
	if token == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "Authentication required")
		return
	}
	sess, err := h.configStore.GetSession(ctx, token)
	if err != nil || sess == nil || sess.ExpiresAt.Before(time.Now()) {
		SendError(ctx, fasthttp.StatusUnauthorized, "Session expired or invalid")
		return
	}

	var payload struct {
		NewPassword     string `json:"new_password"`
		ConfirmPassword string `json:"confirm_password"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	if payload.NewPassword == "" || payload.ConfirmPassword == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "New password and confirmation are required")
		return
	}
	if len(payload.NewPassword) > 128 {
		SendError(ctx, fasthttp.StatusBadRequest, "Password exceeds maximum allowed length (128 characters)")
		return
	}
	if payload.NewPassword != payload.ConfirmPassword {
		SendError(ctx, fasthttp.StatusBadRequest, "Passwords do not match")
		return
	}
	if failures := getPasswordPolicyFailures(payload.NewPassword); len(failures) > 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Password must include "+strings.Join(failures, ", "))
		return
	}

	dbUser, err := h.configStore.GetUserByUsername(ctx, sess.Username)
	if err != nil || dbUser == nil {
		SendError(ctx, fasthttp.StatusNotFound, "User not found")
		return
	}
	if !dbUser.IsApproved() {
		SendError(ctx, fasthttp.StatusForbidden, "Account is not active")
		return
	}
	if !dbUser.MustChangePassword {
		SendError(ctx, fasthttp.StatusBadRequest, "Account does not require a temporary password change")
		return
	}
	sameAsTemporary, cmpErr := encrypt.CompareHash(dbUser.Password, payload.NewPassword)
	if cmpErr == nil && sameAsTemporary {
		SendError(ctx, fasthttp.StatusBadRequest, "New password must be different from the temporary password")
		return
	}

	hashedPassword, err := encrypt.Hash(payload.NewPassword)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to hash new password")
		return
	}

	dbUser.Password = hashedPassword
	dbUser.MustChangePassword = false
	dbUser.UpdatedAt = time.Now()

	// Rotate the session token after password change, revoking all previous tokens atomically.
	newToken := uuid.New().String()
	newNow := time.Now()
	newSess := &tables.SessionsTable{
		Token:     newToken,
		ExpiresAt: sess.ExpiresAt,
		Username:  dbUser.Username,
		Role:      dbUser.Role,
		CreatedAt: newNow,
		UpdatedAt: newNow,
	}
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		if err := h.configStore.UpdateUser(ctx, dbUser, tx); err != nil {
			return fmt.Errorf("update temporary password: %w", err)
		}
		if err := h.configStore.DeleteSessionsByUsername(ctx, sess.Username, tx); err != nil {
			return fmt.Errorf("revoke previous sessions: %w", err)
		}
		if !strings.EqualFold(sess.Username, dbUser.Username) {
			if err := h.configStore.DeleteSessionsByUsername(ctx, dbUser.Username, tx); err != nil {
				return fmt.Errorf("revoke previous user sessions: %w", err)
			}
		}
		if err := h.configStore.CreateSession(ctx, newSess, tx); err != nil {
			return fmt.Errorf("create rotated session: %w", err)
		}
		return nil
	}); err != nil {
		logger.Error("failed to change temporary password and refresh session for user=%s: %v", dbUser.Username, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to update password and refresh session: "+err.Error())
		return
	}
	GetAuthCache().InvalidateUserSessions(sess.Username)
	if !strings.EqualFold(sess.Username, dbUser.Username) {
		GetAuthCache().InvalidateUserSessions(dbUser.Username)
	}

	cookie := fasthttp.AcquireCookie()
	defer fasthttp.ReleaseCookie(cookie)
	cookie.SetKey("token")
	cookie.SetValue(newToken)
	cookie.SetExpire(newSess.ExpiresAt)
	cookie.SetPath("/")
	cookie.SetHTTPOnly(true)
	cookie.SetSameSite(fasthttp.CookieSameSiteLaxMode)
	if cookieShouldBeSecure(ctx) {
		cookie.SetSecure(true)
	}
	ctx.Response.Header.SetCookie(cookie)

	SendJSON(ctx, map[string]any{
		"status":  "success",
		"message": "Password updated successfully",
	})
}
