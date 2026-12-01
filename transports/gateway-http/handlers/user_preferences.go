package handlers

import (
	"regexp"
	"strings"
	"time"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

const (
	userPrefMaxKeys       = 200
	userPrefMaxValueBytes = 64 * 1024
)

var userPrefKeyPattern = regexp.MustCompile(`^[A-Za-z0-9._:-]{1,100}$`)

type userPreferencesPayload struct {
	Preferences map[string]string `json:"preferences"`
	// Delete lists keys to remove (for example when the user resets a setting to default).
	Delete []string `json:"delete,omitempty"`
}

// preferenceUsername resolves the signed-in username from the session cookie / bearer token.
func (h *WorkspaceHandler) preferenceUsername(ctx *fasthttp.RequestCtx) (string, *gorm.DB, bool) {
	if h.store == nil || h.store.ConfigStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store is not available")
		return "", nil, false
	}
	token := sessionToken(ctx)
	if token == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "authentication required")
		return "", nil, false
	}
	session, err := h.store.ConfigStore.GetSession(ctx, token)
	if err != nil || session == nil || strings.TrimSpace(session.Username) == "" || !session.ExpiresAt.After(time.Now()) {
		SendError(ctx, fasthttp.StatusUnauthorized, "authentication required")
		return "", nil, false
	}
	db := h.store.ConfigStore.DB()
	if db == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "database is not available")
		return "", nil, false
	}
	return strings.TrimSpace(session.Username), db, true
}

// getUserPreferences handles GET /api/session/preferences.
func (h *WorkspaceHandler) getUserPreferences(ctx *fasthttp.RequestCtx) {
	username, db, ok := h.preferenceUsername(ctx)
	if !ok {
		return
	}
	var rows []tables.TableUserPreference
	if err := db.WithContext(ctx).Where("username = ?", username).Find(&rows).Error; err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load preferences")
		return
	}
	prefs := make(map[string]string, len(rows))
	for _, r := range rows {
		prefs[r.PrefKey] = r.Value
	}
	SendJSON(ctx, map[string]any{"preferences": prefs})
}

// putUserPreferences handles PUT /api/session/preferences. It upserts the given keys and
// removes the keys listed in "delete"; keys that are not mentioned are left untouched.
func (h *WorkspaceHandler) putUserPreferences(ctx *fasthttp.RequestCtx) {
	username, db, ok := h.preferenceUsername(ctx)
	if !ok {
		return
	}
	var payload userPreferencesPayload
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid request payload")
		return
	}
	if len(payload.Preferences)+len(payload.Delete) > userPrefMaxKeys {
		SendError(ctx, fasthttp.StatusBadRequest, "too many preferences in one request")
		return
	}
	for k, v := range payload.Preferences {
		if !userPrefKeyPattern.MatchString(k) {
			SendError(ctx, fasthttp.StatusBadRequest, "invalid preference key: "+k)
			return
		}
		if len(v) > userPrefMaxValueBytes {
			SendError(ctx, fasthttp.StatusBadRequest, "preference value too large: "+k)
			return
		}
	}
	for _, k := range payload.Delete {
		if !userPrefKeyPattern.MatchString(k) {
			SendError(ctx, fasthttp.StatusBadRequest, "invalid preference key: "+k)
			return
		}
	}
	now := time.Now().UTC()
	err := db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		// Delete-then-insert keeps this portable across every SQL dialect (no ON CONFLICT).
		keys := make([]string, 0, len(payload.Preferences)+len(payload.Delete))
		for k := range payload.Preferences {
			keys = append(keys, k)
		}
		keys = append(keys, payload.Delete...)
		if len(keys) > 0 {
			if err := tx.Where("username = ? AND pref_key IN ?", username, keys).Delete(&tables.TableUserPreference{}).Error; err != nil {
				return err
			}
		}
		for k, v := range payload.Preferences {
			if err := tx.Create(&tables.TableUserPreference{Username: username, PrefKey: k, Value: v, UpdatedAt: now}).Error; err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to save preferences")
		return
	}
	SendJSON(ctx, map[string]any{"status": "success"})
}
