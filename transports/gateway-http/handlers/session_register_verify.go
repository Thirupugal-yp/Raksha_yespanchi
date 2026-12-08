package handlers

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/valyala/fasthttp"
)

const registrationVerifyGeneric = "If a sign-up is waiting for verification, a new code was sent by email"

type registrationPasswordTokenClaims struct {
	Username string `json:"usr"`
	Email    string `json:"eml"`
	Exp      int64  `json:"exp"`
	Purpose  string `json:"pur"`
}

func issueRegistrationPasswordToken(username, email string) (string, error) {
	key, err := getResetTokenSecretKey()
	if err != nil {
		return "", err
	}
	claims := registrationPasswordTokenClaims{
		Username: username,
		Email:    email,
		Exp:      time.Now().Add(15 * time.Minute).Unix(),
		Purpose:  "reg_set_pw",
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

func verifyRegistrationPasswordToken(tokenStr string) (*registrationPasswordTokenClaims, error) {
	key, err := getResetTokenSecretKey()
	if err != nil {
		return nil, err
	}
	parts := strings.Split(tokenStr, ".")
	if len(parts) != 2 {
		return nil, fmt.Errorf("malformed token")
	}
	payloadB64, sigB64 := parts[0], parts[1]
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(payloadB64))
	expected := mac.Sum(nil)
	actual, err := base64.RawURLEncoding.DecodeString(sigB64)
	if err != nil || !hmac.Equal(expected, actual) {
		return nil, fmt.Errorf("invalid token signature")
	}
	raw, err := base64.RawURLEncoding.DecodeString(payloadB64)
	if err != nil {
		return nil, fmt.Errorf("invalid token payload")
	}
	var claims registrationPasswordTokenClaims
	if err := json.Unmarshal(raw, &claims); err != nil {
		return nil, err
	}
	if claims.Purpose != "reg_set_pw" || claims.Username == "" || time.Now().Unix() > claims.Exp {
		return nil, fmt.Errorf("token expired or invalid")
	}
	return &claims, nil
}

func withSetPasswordFields(resp map[string]any, user *tables.TableUser) (map[string]any, error) {
	if user == nil || !user.MustChangePassword {
		return resp, nil
	}
	token, err := issueRegistrationPasswordToken(user.Username, user.Email)
	if err != nil {
		logger.Warn("sign-up set-password token failed username=%s: %v", user.Username, err)
		return resp, err
	}
	resp["set_password_required"] = true
	resp["set_password_token"] = token
	return resp, nil
}

// respondRegistered finishes register(): either emails a sign-up code or reports the admin queue.
// discardOnSendFailure removes the just-written sign-up when the code email fails, so the
// username and email are not held by a sign-up nobody can verify.
func (h *SessionHandler) respondRegistered(ctx *fasthttp.RequestCtx, user *tables.TableUser, verifyEmail, discardOnSendFailure bool) {
	if !verifyEmail {
		resp := map[string]any{
			"message": "Sent to the admin waiting for approval",
			"id":      user.ID,
			"status":  user.Status,
			"role":    user.Role,
		}
		// No email OTP path: still require password before admin review when deferred.
		if user.MustChangePassword {
			resp["message"] = "Set your password to finish sign-up. An administrator must then approve your account."
			var tokenErr error
			resp, tokenErr = withSetPasswordFields(resp, user)
			if tokenErr != nil || resp["set_password_token"] == nil {
				SendError(ctx, fasthttp.StatusServiceUnavailable, "Sign-up password step is not configured on this server. Please contact your administrator.")
				return
			}
		} else {
			h.notifyAdminsPendingRegistration(ctx, user)
		}
		SendJSON(ctx, resp)
		return
	}
	if err := h.sendRegistrationCode(ctx, user); err != nil {
		logger.Warn("sign-up verification email failed username=%s: %v", user.Username, err)
		if discardOnSendFailure {
			_ = h.configStore.DeleteUser(ctx, user.ID)
		}
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Could not send the verification email. Please try again in a few minutes.")
		return
	}
	SendJSON(ctx, map[string]any{
		"message":               fmt.Sprintf("We emailed a 6-digit code to %s. Enter it to finish sign-up.", maskEmail(user.Email)),
		"id":                    user.ID,
		"status":                user.Status,
		"role":                  user.Role,
		"verification_required": true,
		"expires_in_minutes":    int(passwordResetOTPTTL.Minutes()),
	})
}

// sendRegistrationCode stores a hashed one-time code (same table/limits as password reset)
// and emails the plaintext code. Unverified accounts cannot use password reset, so the rows never mix.
func (h *SessionHandler) sendRegistrationCode(ctx *fasthttp.RequestCtx, user *tables.TableUser) error {
	otp, err := generateOTP6()
	if err != nil {
		return err
	}
	hash, err := encrypt.Hash(otp)
	if err != nil {
		return err
	}
	if err := h.configStore.CreatePasswordResetOTP(ctx, &tables.TablePasswordResetOTP{
		Username:  user.Username,
		Email:     user.Email,
		OTPHash:   hash,
		ExpiresAt: time.Now().Add(passwordResetOTPTTL),
		CreatedAt: time.Now(),
	}); err != nil {
		return err
	}
	body := fmt.Sprintf(
		"Hello %s,\n\nYour Gateway sign-up verification code is: %s\n\nIt expires in %d minutes. After you verify, set your password, then an administrator must approve your account.\nIf you did not sign up, ignore this email.\n",
		user.Username, otp, int(passwordResetOTPTTL.Minutes()),
	)
	return sendAuthEmail(h.configStore, ctx, user.Email, "Gateway sign-up verification code", body)
}

// verifyRegistration handles POST /api/session/register/verify — email code → set password (if deferred) → admin queue.
func (h *SessionHandler) verifyRegistration(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "User registration is not available")
		return
	}
	if consumeForgotPasswordQuota(h.configStore, ctx, "register-verify:"+clientIPAddress(ctx), "") {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many verification attempts. Please try again later.")
		return
	}
	var payload struct {
		Username string `json:"username"`
		OTP      string `json:"otp"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	payload.Username = strings.TrimSpace(payload.Username)
	payload.OTP = strings.TrimSpace(payload.OTP)
	if payload.Username == "" || payload.OTP == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Username and verification code are required")
		return
	}
	const invalid = "Invalid or expired verification code"

	user, err := h.configStore.GetUserByUsername(ctx, payload.Username)
	if err != nil || user == nil || user.Status != tables.UserStatusEmailUnverified {
		padPasswordCompare(payload.OTP)
		SendError(ctx, fasthttp.StatusUnauthorized, invalid)
		return
	}
	row, err := h.configStore.GetLatestPasswordResetOTP(ctx, user.Username)
	if err != nil || row == nil || row.Used || time.Now().After(row.ExpiresAt) || row.FailedAttempts >= maxOTPAttempts {
		padPasswordCompare(payload.OTP)
		SendError(ctx, fasthttp.StatusUnauthorized, invalid)
		return
	}
	if ok, cmpErr := encrypt.CompareHash(row.OTPHash, payload.OTP); cmpErr != nil || !ok {
		if fails, _ := h.configStore.IncrementPasswordResetOTPFailures(ctx, row.ID); fails >= maxOTPAttempts {
			_ = h.configStore.MarkPasswordResetOTPUsed(ctx, row.ID)
		}
		SendError(ctx, fasthttp.StatusUnauthorized, invalid)
		return
	}
	_ = h.configStore.MarkPasswordResetOTPUsed(ctx, row.ID)

	// Password-deferred sign-ups stay email_unverified until set-password —
	// only then do they enter the admin Accept / Reject / Delete queue.
	if user.MustChangePassword {
		user.UpdatedAt = time.Now()
		if err := h.configStore.UpdateUser(ctx, user); err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to submit registration")
			return
		}
		resp := map[string]any{
			"message": "Email verified. Set your password to finish sign-up. An administrator must then approve your account.",
			"id":      user.ID,
			"status":  user.Status,
		}
		var tokenErr error
		resp, tokenErr = withSetPasswordFields(resp, user)
		if tokenErr != nil || resp["set_password_token"] == nil {
			SendError(ctx, fasthttp.StatusServiceUnavailable, "Sign-up password step is not configured on this server. Please contact your administrator.")
			return
		}
		SendJSON(ctx, resp)
		return
	}

	user.Status = tables.UserStatusPending
	user.UpdatedAt = time.Now()
	if err := h.configStore.UpdateUser(ctx, user); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to submit registration")
		return
	}
	h.notifyAdminsPendingRegistration(ctx, user)
	SendJSON(ctx, map[string]any{
		"message": "Email verified. Sent to the admin waiting for approval",
		"id":      user.ID,
		"status":  user.Status,
	})
}

// resendRegistrationCode handles POST /api/session/register/resend. Always generic (no enumeration).
func (h *SessionHandler) resendRegistrationCode(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "User registration is not available")
		return
	}
	var payload struct {
		Username string `json:"username"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	username := strings.TrimSpace(payload.Username)
	generic := map[string]any{"message": registrationVerifyGeneric}
	if username == "" || consumeForgotPasswordQuota(h.configStore, ctx, clientIPAddress(ctx), "register-resend:"+strings.ToLower(username)) {
		SendJSON(ctx, generic)
		return
	}
	user, err := h.configStore.GetUserByUsername(ctx, username)
	if err != nil || user == nil || user.Status != tables.UserStatusEmailUnverified || !smtpEnabled(h.configStore, ctx) {
		SendJSON(ctx, generic)
		return
	}
	if err := h.sendRegistrationCode(ctx, user); err != nil {
		logger.Warn("sign-up verification resend failed username=%s: %v", user.Username, err)
	} else {
		// The username hold follows the newest code's lifetime.
		user.UpdatedAt = time.Now()
		_ = h.configStore.UpdateUser(ctx, user)
	}
	SendJSON(ctx, generic)
}

// setRegistrationPassword handles POST /api/session/register/set-password —
// after OTP verify (or no-SMTP register), user chooses a permanent password, then admin Accept/Reject/Delete applies.
func (h *SessionHandler) setRegistrationPassword(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "User registration is not available")
		return
	}
	var payload struct {
		Token           string `json:"token"`
		Password        string `json:"password"`
		ConfirmPassword string `json:"confirm_password"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	claims, err := verifyRegistrationPasswordToken(strings.TrimSpace(payload.Token))
	if err != nil {
		SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired sign-up session. Verify your email again.")
		return
	}
	if strings.TrimSpace(payload.Password) == "" || strings.TrimSpace(payload.ConfirmPassword) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Password and confirmation are required")
		return
	}
	if len(payload.Password) > 128 {
		SendError(ctx, fasthttp.StatusBadRequest, "Password exceeds maximum allowed length (128 characters)")
		return
	}
	if payload.Password != payload.ConfirmPassword {
		SendError(ctx, fasthttp.StatusBadRequest, "Passwords do not match")
		return
	}
	if failures := getPasswordPolicyFailures(payload.Password); len(failures) > 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Password must include "+strings.Join(failures, ", "))
		return
	}

	user, err := h.configStore.GetUserByUsername(ctx, claims.Username)
	if err != nil || user == nil {
		SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired sign-up session. Verify your email again.")
		return
	}
	if !strings.EqualFold(user.Email, claims.Email) {
		SendError(ctx, fasthttp.StatusUnauthorized, "Invalid or expired sign-up session. Verify your email again.")
		return
	}
	// Password is set while waiting for admin Accept / Reject / Delete.
	if user.Status != tables.UserStatusPending && user.Status != tables.UserStatusEmailUnverified {
		SendError(ctx, fasthttp.StatusConflict, "This sign-up is no longer waiting for a password")
		return
	}
	if !user.MustChangePassword {
		SendError(ctx, fasthttp.StatusBadRequest, "Password already set for this sign-up")
		return
	}

	hashed, err := encrypt.Hash(payload.Password)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to hash password")
		return
	}
	user.Password = hashed
	user.MustChangePassword = false
	// Ensure they land in the admin review queue after password is chosen.
	if user.Status == tables.UserStatusEmailUnverified {
		user.Status = tables.UserStatusPending
	}
	user.UpdatedAt = time.Now()
	if err := h.configStore.UpdateUser(ctx, user); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to save password")
		return
	}
	h.notifyAdminsPendingRegistration(ctx, user)
	SendJSON(ctx, map[string]any{
		"message": "Password saved. Sent to the admin waiting for approval",
		"id":      user.ID,
		"status":  user.Status,
	})
}

func maskEmail(email string) string {
	at := strings.LastIndex(email, "@")
	if at <= 0 {
		return "your email"
	}
	local := email[:at]
	if len(local) <= 2 {
		return local[:1] + "***" + email[at:]
	}
	return local[:2] + "***" + email[at:]
}
