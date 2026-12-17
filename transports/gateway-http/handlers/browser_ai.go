package handlers

import (
	"context"
	"fmt"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/bytedance/sonic"
	"github.com/fasthttp/router"
	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

type BrowserAIHandler struct {
	configStore configstore.ConfigStore
	config      *lib.Config
	client      *gateway.Gateway
	manager     *logstore.BrowserAIManager

	// Short TTL cache — 1000+ employees hammer GetRules on every prompt.
	rulesCacheMu sync.RWMutex
	rulesCache   []logstore.BrowserGuardRule
	rulesCacheAt time.Time
}

func NewBrowserAIHandler(configStore configstore.ConfigStore, config *lib.Config, client *gateway.Gateway) *BrowserAIHandler {
	manager := logstore.NewBrowserAIManager(nil)
	h := &BrowserAIHandler{
		configStore: configStore,
		config:      config,
		client:      client,
		manager:     manager,
	}
	h.initDB()
	registerBrowserAIScopePurger(func(ctx context.Context, db *gorm.DB, scopeType string, scopeIDs ...string) error {
		if db == nil {
			db = manager.GetDB()
		}
		_, err := logstore.PurgeBrowserAIGovernanceScope(ctx, db, scopeType, scopeIDs...)
		if err == nil {
			h.invalidateRulesCache()
		}
		return err
	})
	startBrowserAIAttachmentCleanup(manager)
	startBrowserAILogRetentionCleanup(manager)
	startBrowserAIAgentKeyDailyRotation(manager)
	go func() {
		time.Sleep(2 * time.Second)
		if meta, err := publishGuardProxyBundle(); err == nil && meta != nil {
			fmt.Printf("[Gateway Guard] Auto-published proxy bundle SHA-256: %s (%d files, %d bytes)\n", meta.SHA256, meta.Files, meta.Size)
		} else if err != nil {
			fmt.Printf("[Gateway Guard] Warning: publishGuardProxyBundle: %v\n", err)
		}
	}()
	return h
}

// getRulesCached returns active rules with a 2s in-memory cache (hot intercept path).
func (h *BrowserAIHandler) getRulesCached(ctx context.Context) ([]logstore.BrowserGuardRule, error) {
	h.rulesCacheMu.RLock()
	if h.rulesCache != nil && time.Since(h.rulesCacheAt) < 2*time.Second {
		out := h.rulesCache
		h.rulesCacheMu.RUnlock()
		return out, nil
	}
	h.rulesCacheMu.RUnlock()

	rules, err := h.manager.GetRules(ctx)
	if err != nil {
		return rules, err
	}
	h.rulesCacheMu.Lock()
	h.rulesCache = rules
	h.rulesCacheAt = time.Now()
	h.rulesCacheMu.Unlock()
	return rules, nil
}

// invalidateRulesCache clears the short TTL after admin rule writes.
func (h *BrowserAIHandler) invalidateRulesCache() {
	h.rulesCacheMu.Lock()
	h.rulesCache = nil
	h.rulesCacheAt = time.Time{}
	h.rulesCacheMu.Unlock()
}
func (h *BrowserAIHandler) initDB() {
	if h.configStore != nil {
		if db := h.configStore.DB(); db != nil {
			h.manager.SetDB(db)
		}
	}
}

func (h *BrowserAIHandler) ensureDB(ctx *fasthttp.RequestCtx) {
	if h.manager == nil || h.configStore == nil {
		return
	}
	db := h.configStore.DB()
	if db == nil {
		return
	}
	if h.manager.GetDB() != db || !h.manager.SchemaReady() {
		h.manager.SetDB(db)
	}
}

func (h *BrowserAIHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	r.GET("/api/browser-ai/logs", lib.ChainMiddlewares(h.getLogs, middlewares...))
	r.GET("/api/browser-ai/logs/stats", lib.ChainMiddlewares(h.getLogStats, middlewares...))
	r.GET("/api/browser-ai/logs/overview", lib.ChainMiddlewares(h.getOverviewDashboard, middlewares...))
	r.DELETE("/api/browser-ai/logs", lib.ChainMiddlewares(h.deleteLogs, middlewares...))
	r.POST("/api/browser-ai/logs/bulk-delete", lib.ChainMiddlewares(h.bulkDeleteLogs, middlewares...))
	r.DELETE("/api/browser-ai/logs/{id}", lib.ChainMiddlewares(h.deleteLog, middlewares...))
	r.POST("/api/browser-ai/logs/{id}/usage", lib.ChainMiddlewares(h.updateLogUsage, middlewares...))

	r.GET("/api/browser-ai/search-logs", lib.ChainMiddlewares(h.getSearchLogs, middlewares...))
	r.POST("/api/browser-ai/search-logs", lib.ChainMiddlewares(h.recordSearchLog, middlewares...))
	r.DELETE("/api/browser-ai/search-logs", lib.ChainMiddlewares(h.deleteSearchLogs, middlewares...))
	r.POST("/api/browser-ai/search-logs/bulk-delete", lib.ChainMiddlewares(h.bulkDeleteSearchLogs, middlewares...))
	r.DELETE("/api/browser-ai/search-logs/{id}", lib.ChainMiddlewares(h.deleteSearchLog, middlewares...))

	r.GET("/api/browser-ai/rules", lib.ChainMiddlewares(h.getRules, middlewares...))
	r.POST("/api/browser-ai/rules", lib.ChainMiddlewares(withPolicyBroadcast(h.createRule), middlewares...))
	r.POST("/api/browser-ai/rules/import", lib.ChainMiddlewares(withPolicyBroadcast(h.importRules), middlewares...))
	r.PUT("/api/browser-ai/rules/{id}", lib.ChainMiddlewares(withPolicyBroadcast(h.updateRule), middlewares...))
	r.DELETE("/api/browser-ai/rules/{id}", lib.ChainMiddlewares(withPolicyBroadcast(h.deleteRule), middlewares...))

	r.GET("/api/browser-ai/controls", lib.ChainMiddlewares(h.getControls, middlewares...))
	r.PUT("/api/browser-ai/controls", lib.ChainMiddlewares(withPolicyBroadcast(h.updateControls), middlewares...))
	r.DELETE("/api/browser-ai/controls", lib.ChainMiddlewares(withPolicyBroadcast(h.resetControls), middlewares...))
	r.GET("/api/browser-ai/ollama/status", lib.ChainMiddlewares(h.getOllamaStatus, middlewares...))
	r.POST("/api/browser-ai/session/authorize", lib.ChainMiddlewares(h.authorizeAISession, middlewares...))
	r.POST("/authorize_ai_session", h.authorizeAISession)

	r.GET("/api/browser-ai/target-apps", lib.ChainMiddlewares(h.getTargetApps, middlewares...))
	r.POST("/api/browser-ai/target-apps", lib.ChainMiddlewares(withPolicyBroadcast(h.createTargetApp), middlewares...))
	r.PUT("/api/browser-ai/target-apps/{id}", lib.ChainMiddlewares(withPolicyBroadcast(h.updateTargetApp), middlewares...))
	r.DELETE("/api/browser-ai/target-apps/{id}", lib.ChainMiddlewares(withPolicyBroadcast(h.deleteTargetApp), middlewares...))

	r.GET("/api/browser-ai/targets", lib.ChainMiddlewares(h.getTargets, middlewares...))
	r.POST("/api/browser-ai/targets/import", lib.ChainMiddlewares(withPolicyBroadcast(h.importTargets), middlewares...))
	r.POST("/api/browser-ai/targets", lib.ChainMiddlewares(withPolicyBroadcast(h.createTarget), middlewares...))
	r.PUT("/api/browser-ai/targets/{id}", lib.ChainMiddlewares(withPolicyBroadcast(h.updateTarget), middlewares...))
	r.DELETE("/api/browser-ai/targets/{id}", lib.ChainMiddlewares(withPolicyBroadcast(h.deleteTarget), middlewares...))
	r.GET("/api/browser-ai/proxy.pac", lib.ChainMiddlewares(h.getProxyPAC, middlewares...))
	r.GET("/api/browser-ai/pac", lib.ChainMiddlewares(h.getProxyPAC, middlewares...))
	r.GET("/api/browser-ai/setup/download.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.HEAD("/api/browser-ai/setup/download.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.GET("/api/browser-ai/setup/download-windows.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.HEAD("/api/browser-ai/setup/download-windows.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.GET("/api/browser-ai/setup/download-mac.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.HEAD("/api/browser-ai/setup/download-mac.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.GET("/api/browser-ai/setup/download-extension.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.HEAD("/api/browser-ai/setup/download-extension.zip", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.GET("/api/browser-ai/setup/yp-raksha.crx", lib.ChainMiddlewares(h.downloadSetupPackage, middlewares...))
	r.POST("/api/browser-ai/setup/rebuild", lib.ChainMiddlewares(h.rebuildSetupPackages, middlewares...))
	r.GET("/api/browser-ai/setup/info", lib.ChainMiddlewares(h.getSetupInfo, middlewares...))
	r.GET("/api/browser-ai/setup/rebuild-history", lib.ChainMiddlewares(h.getRebuildHistory, middlewares...))
	r.GET("/api/browser-ai/setup/proxy-bundle.json", lib.ChainMiddlewares(h.getProxyBundleInfo, middlewares...))
	r.GET("/api/browser-ai/setup/proxy-bundle.zip", lib.ChainMiddlewares(h.downloadProxyBundle, middlewares...))

	r.GET("/api/browser-ai/setup/Gateway_Guard_Setup.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))
	r.HEAD("/api/browser-ai/setup/Gateway_Guard_Setup.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))
	r.GET("/api/browser-ai/setup/YP_Raksha_Setup.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))
	r.HEAD("/api/browser-ai/setup/YP_Raksha_Setup.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))
	r.GET("/api/browser-ai/setup/YP_Raksha.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))
	r.HEAD("/api/browser-ai/setup/YP_Raksha.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))
	// Legacy download URLs (older employee docs / bookmarks)
	r.GET("/api/browser-ai/setup/Raksha_Guard_Setup.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))
	r.HEAD("/api/browser-ai/setup/Raksha_Guard_Setup.exe", lib.ChainMiddlewares(h.downloadSetupExe, middlewares...))

	r.GET("/api/browser-ai/agents", lib.ChainMiddlewares(h.listAgents, middlewares...))
	r.GET("/api/browser-ai/agents/{id}/extension-history", lib.ChainMiddlewares(h.agentExtensionStatusHistory, middlewares...))
	r.DELETE("/api/browser-ai/agents/{id}/extension-history", lib.ChainMiddlewares(h.clearAgentExtensionStatusHistory, middlewares...))
	r.POST("/api/browser-ai/agents/heartbeat", lib.ChainMiddlewares(h.agentHeartbeat, middlewares...))
	r.POST("/api/browser-ai/agents/wait-command", lib.ChainMiddlewares(h.agentWaitCommand, middlewares...))
	r.GET("/api/browser-ai/fleet-config", lib.ChainMiddlewares(h.getFleetConfig, middlewares...))
	r.PUT("/api/browser-ai/fleet-config", lib.ChainMiddlewares(h.putFleetConfig, middlewares...))
	r.GET("/api/browser-ai/agents/settings", lib.ChainMiddlewares(h.getAgentSettings, middlewares...))
	r.GET("/api/browser-ai/agents/uninstall-key", lib.ChainMiddlewares(h.getCompanyUninstallKey, middlewares...))
	r.PUT("/api/browser-ai/agents/uninstall-key", lib.ChainMiddlewares(h.saveUninstallKey, middlewares...))
	r.POST("/api/browser-ai/agents/uninstall-verify", lib.ChainMiddlewares(h.verifyUninstall, middlewares...))
	r.POST("/api/browser-ai/agents/uninstall", lib.ChainMiddlewares(h.uninstallAgent, middlewares...))
	r.POST("/api/browser-ai/agents/uninstall-ack", lib.ChainMiddlewares(h.ackRemoteUninstall, middlewares...))
	r.POST("/api/browser-ai/agents/uninstall-status", lib.ChainMiddlewares(h.uninstallStatus, middlewares...))
	r.POST("/api/browser-ai/agents/report-tamper", lib.ChainMiddlewares(h.reportAgentTamper, middlewares...))
	r.POST("/api/browser-ai/agents/{id}/remote-uninstall", lib.ChainMiddlewares(h.remoteUninstallAgent, middlewares...))
	r.POST("/api/browser-ai/agents/{id}/pause", lib.ChainMiddlewares(h.pauseAgent, middlewares...))
	r.POST("/api/browser-ai/agents/{id}/resume", lib.ChainMiddlewares(h.resumeAgent, middlewares...))
	r.POST("/api/browser-ai/agents/{id}/clear-tamper", lib.ChainMiddlewares(h.clearAgentTamper, middlewares...))
	r.POST("/api/browser-ai/agents/{id}/allow-reinstall", lib.ChainMiddlewares(h.allowReinstallAgent, middlewares...))
	r.GET("/api/browser-ai/agents/{id}/uninstall-key", lib.ChainMiddlewares(h.getAgentUninstallKey, middlewares...))
	r.POST("/api/browser-ai/agents/{id}/uninstall-key/rotate", lib.ChainMiddlewares(h.rotateAgentUninstallKey, middlewares...))
	r.POST("/api/browser-ai/agents/bulk-delete", lib.ChainMiddlewares(h.bulkDeleteAgents, middlewares...))
	r.DELETE("/api/browser-ai/agents/{id}", lib.ChainMiddlewares(h.deleteAgent, middlewares...))
	r.POST("/api/browser-ai/send-warning-email", lib.ChainMiddlewares(h.sendWarningEmail, middlewares...))
	r.GET("/api/browser-ai/insights/stats", lib.ChainMiddlewares(h.getInsightStats, middlewares...))
	r.PUT("/api/browser-ai/agents/{id}/contact-email", lib.ChainMiddlewares(h.updateAgentContactEmail, middlewares...))
	r.GET("/api/browser-ai/agents/{id}/emails", lib.ChainMiddlewares(h.getAgentEmails, middlewares...))
	r.GET("/api/browser-ai/license", lib.ChainMiddlewares(h.getLicense, middlewares...))
	r.GET("/api/browser-ai/license/server-id", lib.ChainMiddlewares(h.getServerHardwareID, middlewares...))
	r.POST("/api/browser-ai/license/activate", lib.ChainMiddlewares(h.activateLicense, middlewares...))
	// Public: client Gateways call the vendor server. Unsigned replies are ignored.
	r.POST("/api/license-authority/status", h.licenseAuthorityStatus)

	r.POST("/api/browser-ai/intercept", lib.ChainMiddlewares(h.intercept, middlewares...))
	r.POST("/api/browser-ai/intercept-file", lib.ChainMiddlewares(h.interceptFile, middlewares...))
	r.POST(browserAIFileTextPath, lib.ChainMiddlewares(h.completeFileText, middlewares...))
	r.GET("/api/browser-ai/attachments/{id}", lib.ChainMiddlewares(h.getAttachment, middlewares...))
	r.POST("/api/browser-ai/rules/generate-regex", lib.ChainMiddlewares(h.generateRegexFromPolicy, middlewares...))
}

var promptLogAutoDeleteAt atomic.Int64

func (h *BrowserAIHandler) getLogs(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	if h.manager != nil {
		now := time.Now().Unix()
		prev := promptLogAutoDeleteAt.Load()
		if now-prev >= 60 && promptLogAutoDeleteAt.CompareAndSwap(prev, now) {
			go h.manager.ApplyPromptLogAutoDelete(context.Background())
		}
	}

	platform := string(ctx.QueryArgs().Peek("platform"))
	status := string(ctx.QueryArgs().Peek("status"))
	action := string(ctx.QueryArgs().Peek("action"))
	search := string(ctx.QueryArgs().Peek("search"))
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))

	limit, _ := strconv.Atoi(limitStr)
	offset, _ := strconv.Atoi(offsetStr)
	if limit <= 0 {
		limit = 50
	}
	if limit > 1000 {
		limit = 1000
	}
	if offset < 0 {
		offset = 0
	}

	agentID := string(ctx.QueryArgs().Peek("agent_id"))
	agentHost := string(ctx.QueryArgs().Peek("agent_hostname"))
	logs, total, err := h.manager.GetLogsForAgent(ctx, agentID, agentHost, platform, status, action, search, limit, offset)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}

	SendJSON(ctx, map[string]any{
		"logs":   logs,
		"total":  total,
		"limit":  limit,
		"offset": offset,
	})
}

func (h *BrowserAIHandler) getLogStats(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	if h.manager == nil {
		SendJSON(ctx, logstore.BrowserAILogStats{})
		return
	}
	stats, err := h.manager.GetLogStats(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, stats)
}

func (h *BrowserAIHandler) getOverviewDashboard(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	if h.manager == nil {
		SendJSON(ctx, logstore.BrowserAIOverviewDashboard{
			Window:     "all",
			Platforms:  []logstore.BrowserAINamedCount{},
			Categories: []logstore.BrowserAINamedCount{},
			Actions:    []logstore.BrowserAINamedCount{},
			RiskBands:  []logstore.BrowserAINamedCount{},
			TopUsers:   []logstore.BrowserAIUserRank{},
			TopLeakers: []logstore.BrowserAIUserRank{},
			Volume:     []logstore.BrowserAIVolumeBucket{},
			Hourly:     []logstore.BrowserAIHourlyBucket{},
		})
		return
	}
	window := string(ctx.QueryArgs().Peek("window"))
	platform := string(ctx.QueryArgs().Peek("platform"))
	tzOffset, _ := strconv.Atoi(strings.TrimSpace(string(ctx.QueryArgs().Peek("tz_offset"))))
	stats, err := h.manager.GetOverviewDashboard(ctx, window, platform, tzOffset)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, stats)
}

// logDeleteWindow resolves the delete range shared by prompt-log and search-log clears.
//
//	period=1d|7d|30d  — delete logs OLDER than N days (keeps the most recent N days)
//	period=all or ""  — delete everything
//	date=YYYY-MM-DD   — delete logs for that calendar day (server local day)
//
// label describes what was removed, e.g. "older than 7 days".
func logDeleteWindow(ctx *fasthttp.RequestCtx) (since, until *time.Time, label string, ok bool) {
	period := strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("period"))))
	dateStr := strings.TrimSpace(string(ctx.QueryArgs().Peek("date")))
	now := time.Now()

	olderThan := func(days int, text string) (*time.Time, *time.Time, string, bool) {
		cutoff := now.Add(-time.Duration(days) * 24 * time.Hour)
		return nil, &cutoff, text, true
	}

	switch {
	case dateStr != "":
		day, err := time.ParseInLocation("2006-01-02", dateStr, now.Location())
		if err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, "Invalid date (use YYYY-MM-DD)")
			return nil, nil, "", false
		}
		start := day
		end := day.Add(24 * time.Hour)
		return &start, &end, "for " + dateStr, true
	case period == "1d" || period == "day":
		return olderThan(1, "older than 1 day")
	case period == "7d" || period == "week" || period == "weekly":
		return olderThan(7, "older than 7 days")
	case period == "30d" || period == "month" || period == "monthly":
		return olderThan(30, "older than 30 days")
	case period == "" || period == "all":
		return nil, nil, "", true
	default:
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid period (use 1d, 7d, 30d, or all)")
		return nil, nil, "", false
	}
}

// parseLogIDs reads {"ids": [...]} and returns the trimmed, de-duplicated IDs.
func parseLogIDs(ctx *fasthttp.RequestCtx) ([]string, bool) {
	var body struct {
		IDs []string `json:"ids"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &body); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return nil, false
	}
	seen := make(map[string]struct{}, len(body.IDs))
	ids := make([]string, 0, len(body.IDs))
	for _, id := range body.IDs {
		id = strings.TrimSpace(id)
		if id == "" {
			continue
		}
		if _, dup := seen[id]; dup {
			continue
		}
		seen[id] = struct{}{}
		ids = append(ids, id)
	}
	if len(ids) == 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "ids is required")
		return nil, false
	}
	if len(ids) > 1000 {
		SendError(ctx, fasthttp.StatusBadRequest, "Too many ids (max 1000 per request)")
		return nil, false
	}
	return ids, true
}

// deleteLogs clears prompt logs in PostgreSQL. See logDeleteWindow for query params.
func (h *BrowserAIHandler) deleteLogs(ctx *fasthttp.RequestCtx) {
	since, until, label, ok := logDeleteWindow(ctx)
	if !ok {
		return
	}
	h.ensureDB(ctx)
	if h.manager == nil || h.manager.GetDB() == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Log database is not available")
		return
	}

	if err := h.manager.ClearLogsInRange(ctx, since, until); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}

	msg := "Browser AI logs cleared"
	if label != "" {
		msg = "Prompt logs deleted " + label
	}
	SendJSON(ctx, map[string]any{"status": "success", "message": msg})
}

// bulkDeleteLogs deletes selected prompt logs by ID. Body: {"ids": ["..."]}.
func (h *BrowserAIHandler) bulkDeleteLogs(ctx *fasthttp.RequestCtx) {
	ids, ok := parseLogIDs(ctx)
	if !ok {
		return
	}
	h.deletePromptLogIDs(ctx, ids)
}

// deleteLog deletes a single prompt log.
func (h *BrowserAIHandler) deleteLog(ctx *fasthttp.RequestCtx) {
	id, _ := ctx.UserValue("id").(string)
	id = strings.TrimSpace(id)
	if id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "id is required")
		return
	}
	h.deletePromptLogIDs(ctx, []string{id})
}

func (h *BrowserAIHandler) deletePromptLogIDs(ctx *fasthttp.RequestCtx, ids []string) {
	h.ensureDB(ctx)
	if h.manager == nil || h.manager.GetDB() == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Log database is not available")
		return
	}
	deleted, err := h.manager.DeleteLogsByIDs(ctx, ids)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	if deleted == 0 && len(ids) == 1 {
		SendError(ctx, fasthttp.StatusNotFound, "Prompt log not found")
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "deleted": deleted})
}

// updateLogUsage updates token usage and cost for an intercepted prompt log.
func (h *BrowserAIHandler) updateLogUsage(ctx *fasthttp.RequestCtx) {
	id, _ := ctx.UserValue("id").(string)
	id = strings.TrimSpace(id)
	if id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "id is required")
		return
	}
	h.ensureDB(ctx)
	if h.manager == nil || h.manager.GetDB() == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Log database is not available")
		return
	}
	var payload struct {
		PromptTokens     int     `json:"prompt_tokens"`
		CompletionTokens int     `json:"completion_tokens"`
		TotalTokens      int     `json:"total_tokens"`
		AudioDurationSec float64 `json:"audio_duration_sec"`
		Cost             float64 `json:"cost"`
		ReplyText        string  `json:"reply_text"`
		ResponseText     string  `json:"response_text"`
		Provider         string  `json:"provider"`
		Model            string  `json:"model"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	reply := strings.TrimSpace(payload.ReplyText)
	if reply == "" {
		reply = strings.TrimSpace(payload.ResponseText)
	}
	if reply != "" {
		_ = h.manager.UpdateLogReplyBot(context.Background(), id, payload.Provider, payload.Model, reply)
	}
	if err := h.manager.UpdateLogTokensAndCost(context.Background(), id, payload.PromptTokens, payload.CompletionTokens, payload.TotalTokens, payload.AudioDurationSec, payload.Cost); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "message": "Log usage updated successfully"})
}
