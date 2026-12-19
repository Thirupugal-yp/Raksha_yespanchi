package logstore

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/dbdialect"
	"github.com/google/uuid"
	"gorm.io/gorm"
)

// BrowserTargetApp is the admin catalog of desktop AI / IDE apps (Target Apps).
// Enable/Block runtime still syncs onto browser_target_websites.apps_monitor_enabled / block_site
// so the Guard agent host map keeps working without a separate agent protocol.
type BrowserTargetApp struct {
	ID           string   `gorm:"primaryKey;type:varchar(128)" json:"id"`
	AppKey       string   `gorm:"column:app_key;type:varchar(128);index" json:"app_key"` // stable catalog key (chatgpt-desktop, …)
	Name         string   `gorm:"type:varchar(255);not null" json:"name"`
	Domain       string   `gorm:"type:varchar(255);index" json:"domain"`
	AliasesJSON  string   `gorm:"column:aliases_json;type:text" json:"-"`
	Aliases      []string `gorm:"-" json:"aliases,omitempty"`
	WindowsExes  []string `gorm:"serializer:json;type:text" json:"windows_exes,omitempty"`
	MacBundleIDs []string `gorm:"serializer:json;type:text" json:"mac_bundle_ids,omitempty"`
	Platform     string   `gorm:"type:varchar(128)" json:"platform"`
	Description  string   `gorm:"type:text" json:"description"`
	Builtin      bool     `gorm:"not null;default:false" json:"builtin"`
	// Soft-deleted catalog rows stay out of the UI list but keep history.
	DeletedAt  *time.Time `gorm:"index" json:"deleted_at,omitempty"`
	ScopeType  string     `gorm:"type:varchar(32);index;default:common" json:"scope_type"`
	ScopeID    string     `gorm:"type:varchar(191);index" json:"scope_id"`
	ScopeLabel string     `json:"scope_label"`
	CreatedAt  time.Time  `json:"created_at"`
	UpdatedAt  time.Time  `json:"updated_at"`
}

func normalizeDesktopIdentities(values []string, windows bool) ([]string, error) {
	result := []string{}
	seen := map[string]bool{}
	for _, value := range values {
		v := strings.ToLower(strings.TrimSpace(value))
		if v == "" {
			continue
		}
		if strings.ContainsAny(v, "/\\:*?\"<>| \t\r\n") || (windows && !strings.HasSuffix(v, ".exe")) || (!windows && !strings.Contains(v, ".")) {
			return nil, fmt.Errorf("invalid desktop identity %q", value)
		}
		if !seen[v] {
			seen[v] = true
			result = append(result, v)
		}
	}
	return result, nil
}

func (BrowserTargetApp) TableName() string { return "browser_target_apps" }

func (a *BrowserTargetApp) BeforeSave(tx *gorm.DB) error {
	if a == nil {
		return nil
	}
	if a.Aliases == nil {
		a.Aliases = []string{}
	}
	b, err := json.Marshal(a.Aliases)
	if err != nil {
		return err
	}
	a.AliasesJSON = string(b)
	return nil
}

func (a *BrowserTargetApp) AfterFind(tx *gorm.DB) error {
	if a == nil {
		return nil
	}
	a.Aliases = nil
	if strings.TrimSpace(a.AliasesJSON) == "" {
		a.Aliases = []string{}
		return nil
	}
	_ = json.Unmarshal([]byte(a.AliasesJSON), &a.Aliases)
	if a.Aliases == nil {
		a.Aliases = []string{}
	}
	return nil
}

type builtinTargetAppSeed struct {
	AppKey      string
	Name        string
	Domain      string
	Aliases     []string
	Platform    string
	Description string
}

func builtinTargetAppSeeds() []builtinTargetAppSeed {
	return []builtinTargetAppSeed{
		{"chatgpt-desktop", "ChatGPT Desktop", "chatgpt.com", []string{"chat.openai.com", "openai.com"}, "chatgpt", "OpenAI ChatGPT desktop application"},
		{"claude-desktop", "Claude Desktop", "claude.ai", []string{"www.claude.ai", "anthropic.com"}, "claude", "Anthropic Claude desktop application"},
		{"copilot-desktop", "Copilot Desktop", "copilot.microsoft.com", []string{"copilot.cloud.microsoft", "copilot.com"}, "copilot", "Microsoft Copilot desktop application"},
		// app_key "gemini-ask" is historically the Gemini DESKTOP app (Gemini.app) — keep the key, fix the label.
		{"gemini-ask", "Gemini App", "gemini.google.com", []string{"bard.google.com"}, "gemini", "Google Gemini desktop application"},
		// Ask Gemini side panel inside Chrome — separate Monitor/Block (ask_monitor_enabled / block_ask).
		{"gemini-ask-chrome", "Gemini Ask", "gemini.google.com", []string{"bard.google.com"}, "gemini", "Ask Gemini side panel in Chrome"},
	}
}

// Retired Target Apps catalog keys (soft-deleted on schema ensure so old seeds leave the UI).
func retiredBuiltinTargetAppKeys() []string {
	return []string{
		"perplexity-desktop",
		"antigravity",
		"vscode",
		"cursor",
	}
}

func (m *BrowserAIManager) ensureBrowserTargetAppSchema(ctx context.Context) {
	if m == nil {
		return
	}
	db := m.GetDB()
	if db == nil {
		return
	}
	m.targetAppsOnce.Do(func() {
		dbi := db.WithContext(context.Background())
		if err := dbi.AutoMigrate(&BrowserTargetApp{}); err != nil {
			log.Printf("[BrowserAI] AutoMigrate browser_target_apps: %v", err)
			return
		}
		for _, field := range []string{"ScopeType", "ScopeID", "ScopeLabel", "DeletedAt", "AliasesJSON", "Builtin", "AppKey"} {
			if err := addColumnIfNotExists(dbi, nil, &BrowserTargetApp{}, field); err != nil {
				log.Printf("[BrowserAI] ensure browser_target_apps column %s: %v", field, err)
			}
		}
		mg := dbi.Migrator()
		for _, idx := range []struct {
			name string
			ddl  string
		}{
			{
				"uq_browser_target_apps_key_scope",
				`CREATE UNIQUE INDEX IF NOT EXISTS uq_browser_target_apps_key_scope ON browser_target_apps(app_key, scope_type, scope_id)`,
			},
			{
				"idx_browser_target_apps_scope",
				`CREATE INDEX IF NOT EXISTS idx_browser_target_apps_scope ON browser_target_apps(scope_type, scope_id)`,
			},
			{
				"idx_browser_target_apps_domain",
				`CREATE INDEX IF NOT EXISTS idx_browser_target_apps_domain ON browser_target_apps(domain)`,
			},
		} {
			if mg.HasIndex(&BrowserTargetApp{}, idx.name) {
				continue
			}
			if err := dbdialect.SafeExec(dbi, idx.ddl).Error; err != nil {
				log.Printf("[BrowserAI] ensure browser_target_apps index %s: %v", idx.name, err)
			}
		}
		m.seedBuiltinTargetApps(context.Background())
		m.retireBuiltinTargetApps(context.Background())
	})
}

func (m *BrowserAIManager) retireBuiltinTargetApps(ctx context.Context) {
	db := m.GetDB()
	if db == nil {
		return
	}
	now := time.Now().UTC()
	for _, key := range retiredBuiltinTargetAppKeys() {
		if err := db.WithContext(ctx).Model(&BrowserTargetApp{}).
			Where("app_key = ? AND builtin = ? AND deleted_at IS NULL", key, true).
			Updates(map[string]any{"deleted_at": now, "updated_at": now}).Error; err != nil {
			log.Printf("[BrowserAI] retire builtin target app %s: %v", key, err)
		}
	}
}

func (m *BrowserAIManager) seedBuiltinTargetApps(ctx context.Context) {
	db := m.GetDB()
	if db == nil {
		return
	}
	now := time.Now().UTC()
	for _, seed := range builtinTargetAppSeeds() {
		domain := NormalizeDomain(seed.Domain)
		if domain == "" {
			continue
		}
		var count int64
		err := db.WithContext(ctx).Model(&BrowserTargetApp{}).
			Where("app_key = ? AND scope_type = ?", seed.AppKey, ScopeCommon).
			Where(dbdialect.EmptyOrNullColumn(db.Dialector.Name(), "scope_id")).
			Count(&count).Error
		if err == nil && count > 0 && seed.AppKey == "gemini-ask" {
			// Old seed labelled the Gemini desktop app "Gemini Ask" — relabel it once.
			_ = db.WithContext(ctx).Model(&BrowserTargetApp{}).
				Where("app_key = ? AND builtin = ? AND name = ?", seed.AppKey, true, "Gemini Ask").
				Updates(map[string]any{"name": seed.Name, "description": seed.Description}).Error
		}
		if err != nil || count > 0 {
			continue
		}
		aliases := append([]string(nil), seed.Aliases...)
		row := &BrowserTargetApp{
			ID:          "app-" + uuid.New().String()[:8],
			AppKey:      seed.AppKey,
			Name:        seed.Name,
			Domain:      domain,
			Aliases:     aliases,
			Platform:    seed.Platform,
			Description: seed.Description,
			Builtin:     true,
			ScopeType:   ScopeCommon,
			ScopeID:     "",
			ScopeLabel:  "Common",
			CreatedAt:   now,
			UpdatedAt:   now,
		}
		if err := db.WithContext(ctx).Create(row).Error; err != nil {
			log.Printf("[BrowserAI] seed builtin target app %s: %v", seed.AppKey, err)
		}
	}
}

func (m *BrowserAIManager) GetTargetApps(ctx context.Context, includeDeleted bool) ([]BrowserTargetApp, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("browser AI database is not connected")
	}
	m.ensureBrowserTargetAppSchema(ctx)
	// Always re-run retire: schema ensure is once-per-process, but older gateways
	// may have seeded apps we later removed from the builtin catalog.
	m.retireBuiltinTargetApps(ctx)
	q := db.WithContext(ctx).Model(&BrowserTargetApp{})
	if !includeDeleted {
		q = q.Where("deleted_at IS NULL")
	}
	var apps []BrowserTargetApp
	if err := q.Order("name ASC").Find(&apps).Error; err != nil {
		return nil, err
	}
	return apps, nil
}

func (m *BrowserAIManager) GetTargetApp(ctx context.Context, id string) (*BrowserTargetApp, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("browser AI database is not connected")
	}
	var app BrowserTargetApp
	if err := db.WithContext(ctx).Where("id = ?", id).First(&app).Error; err != nil {
		return nil, err
	}
	return &app, nil
}

func (m *BrowserAIManager) CreateTargetApp(ctx context.Context, app *BrowserTargetApp) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	m.ensureBrowserTargetAppSchema(ctx)
	app.Domain = NormalizeDomain(app.Domain)
	if app.Domain == "" {
		return fmt.Errorf("invalid app domain")
	}
	app.Name = strings.TrimSpace(app.Name)
	if app.Name == "" {
		return fmt.Errorf("app name is required")
	}
	app.AppKey = strings.TrimSpace(app.AppKey)
	if app.AppKey == "" {
		app.AppKey = slugifyAppKey(app.Name)
	}
	if app.AppKey == "" {
		return fmt.Errorf("app_key is required")
	}
	if err := ValidateGovernanceScope(app.ScopeType, app.ScopeID); err != nil {
		return err
	}
	app.ScopeType, app.ScopeID = NormalizeGovernanceScope(app.ScopeType, app.ScopeID)
	app.ScopeLabel = strings.TrimSpace(app.ScopeLabel)
	if app.ScopeType == ScopeCommon {
		app.ScopeLabel = "Common"
	} else if app.ScopeLabel == "" {
		app.ScopeLabel = app.ScopeID
	}
	if strings.TrimSpace(app.Platform) == "" {
		app.Platform = app.Domain
	}
	normalizedAliases := make([]string, 0, len(app.Aliases))
	seen := map[string]bool{}
	for _, a := range app.Aliases {
		d := NormalizeDomain(a)
		if d == "" || d == app.Domain || seen[d] {
			continue
		}
		seen[d] = true
		normalizedAliases = append(normalizedAliases, d)
	}
	app.Aliases = normalizedAliases
	var err error
	app.WindowsExes, err = normalizeDesktopIdentities(app.WindowsExes, true)
	if err != nil {
		return err
	}
	app.MacBundleIDs, err = normalizeDesktopIdentities(app.MacBundleIDs, false)
	if err != nil {
		return err
	}

	var dup int64
	dupQ := db.WithContext(ctx).Model(&BrowserTargetApp{}).
		Where("app_key = ? AND scope_type = ? AND deleted_at IS NULL", app.AppKey, app.ScopeType)
	if app.ScopeID == "" {
		dupQ = dupQ.Where(dbdialect.EmptyOrNullColumn(db.Dialector.Name(), "scope_id"))
	} else {
		dupQ = dupQ.Where("scope_id = ?", app.ScopeID)
	}
	if err := dupQ.Count(&dup).Error; err == nil && dup > 0 {
		return fmt.Errorf("target app %q already exists for scope %s/%s", app.AppKey, app.ScopeType, app.ScopeID)
	}
	if app.ID == "" {
		app.ID = "app-" + uuid.New().String()[:8]
	}
	now := time.Now().UTC()
	app.CreatedAt = now
	app.UpdatedAt = now
	app.DeletedAt = nil
	return db.WithContext(ctx).Create(app).Error
}

func (m *BrowserAIManager) UpdateTargetApp(ctx context.Context, id string, updates map[string]any) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	m.ensureBrowserTargetAppSchema(ctx)
	allowed := map[string]bool{
		"name":           true,
		"domain":         true,
		"aliases":        true,
		"windows_exes":   true,
		"mac_bundle_ids": true,
		"platform":       true,
		"description":    true,
		"scope_type":     true,
		"scope_id":       true,
		"scope_label":    true,
		"app_key":        true,
	}
	filtered := map[string]any{}
	for k, v := range updates {
		if !allowed[k] {
			continue
		}
		filtered[k] = v
	}
	for _, key := range []string{"windows_exes", "mac_bundle_ids"} {
		if raw, ok := filtered[key]; ok {
			var values []string
			switch list := raw.(type) {
			case []string:
				values = list
			case []any:
				for _, item := range list {
					s, ok := item.(string)
					if !ok {
						return fmt.Errorf("invalid %s", key)
					}
					values = append(values, s)
				}
			default:
				return fmt.Errorf("invalid %s", key)
			}
			values, err := normalizeDesktopIdentities(values, key == "windows_exes")
			if err != nil {
				return err
			}
			b, err := json.Marshal(values)
			if err != nil {
				return err
			}
			filtered[key] = string(b)
		}
	}
	if raw, ok := filtered["domain"].(string); ok {
		d := NormalizeDomain(raw)
		if d == "" {
			return fmt.Errorf("invalid app domain")
		}
		filtered["domain"] = d
	}
	if raw, ok := filtered["name"].(string); ok {
		name := strings.TrimSpace(raw)
		if name == "" {
			return fmt.Errorf("app name is required")
		}
		filtered["name"] = name
	}
	if raw, ok := filtered["app_key"].(string); ok {
		key := strings.TrimSpace(raw)
		if key == "" {
			return fmt.Errorf("app_key is required")
		}
		filtered["app_key"] = key
	}
	if raw, ok := filtered["aliases"]; ok {
		var aliases []string
		switch t := raw.(type) {
		case []string:
			aliases = t
		case []any:
			for _, item := range t {
				if s, ok := item.(string); ok {
					aliases = append(aliases, s)
				}
			}
		}
		domain, _ := filtered["domain"].(string)
		if domain == "" {
			existing, err := m.GetTargetApp(ctx, id)
			if err == nil {
				domain = existing.Domain
			}
		}
		normalized := make([]string, 0, len(aliases))
		seen := map[string]bool{}
		for _, a := range aliases {
			d := NormalizeDomain(a)
			if d == "" || d == domain || seen[d] {
				continue
			}
			seen[d] = true
			normalized = append(normalized, d)
		}
		b, err := json.Marshal(normalized)
		if err != nil {
			return err
		}
		filtered["aliases_json"] = string(b)
		delete(filtered, "aliases")
	}
	if _, hasT := filtered["scope_type"]; hasT || filtered["scope_id"] != nil {
		rawT := fmt.Sprint(filtered["scope_type"])
		rawID := fmt.Sprint(filtered["scope_id"])
		if err := ValidateGovernanceScope(rawT, rawID); err != nil {
			return err
		}
		st, sid := NormalizeGovernanceScope(rawT, rawID)
		filtered["scope_type"] = st
		filtered["scope_id"] = sid
		if st == ScopeCommon {
			filtered["scope_label"] = "Common"
		} else if lbl, _ := filtered["scope_label"].(string); strings.TrimSpace(lbl) == "" {
			filtered["scope_label"] = sid
		}
	}
	if len(filtered) == 0 {
		return nil
	}
	filtered["updated_at"] = time.Now().UTC()
	return db.WithContext(ctx).Model(&BrowserTargetApp{}).Where("id = ?", id).Updates(filtered).Error
}

func (m *BrowserAIManager) DeleteTargetApp(ctx context.Context, id string, hard bool) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	m.ensureBrowserTargetAppSchema(ctx)
	var app BrowserTargetApp
	if err := db.WithContext(ctx).Where("id = ?", id).First(&app).Error; err != nil {
		return err
	}
	if hard {
		return db.WithContext(ctx).Where("id = ?", id).Delete(&BrowserTargetApp{}).Error
	}
	now := time.Now().UTC()
	return db.WithContext(ctx).Model(&BrowserTargetApp{}).Where("id = ?", id).Updates(map[string]any{
		"deleted_at": now,
		"updated_at": now,
	}).Error
}

func slugifyAppKey(name string) string {
	s := strings.ToLower(strings.TrimSpace(name))
	var b strings.Builder
	prevDash := false
	for _, r := range s {
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') {
			b.WriteRune(r)
			prevDash = false
			continue
		}
		if !prevDash {
			b.WriteByte('-')
			prevDash = true
		}
	}
	out := strings.Trim(b.String(), "-")
	if len(out) > 64 {
		out = out[:64]
	}
	return out
}
