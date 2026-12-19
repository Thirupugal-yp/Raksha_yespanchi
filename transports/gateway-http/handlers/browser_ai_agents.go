package handlers

import (
	"context"
	"fmt"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/framework/mailer"
	"github.com/valyala/fasthttp"
)

var (
	uninstallAttemptsMu sync.Mutex
	uninstallAttempts   = make(map[string]struct {
		count int
		last  time.Time
	})
	browserAIAgentKeyRotateOnce sync.Once
	browserAIAgentKeyRotateStop chan struct{}
)

func startBrowserAIAgentKeyDailyRotation(manager *logstore.BrowserAIManager) {
	if manager == nil {
		return
	}
	browserAIAgentKeyRotateOnce.Do(func() {
		browserAIAgentKeyRotateStop = make(chan struct{})
		go func() {
			runBrowserAIAgentKeyDailyRotation(manager)
			ticker := time.NewTicker(1 * time.Hour)
			defer ticker.Stop()
			for {
				select {
				case <-ticker.C:
					runBrowserAIAgentKeyDailyRotation(manager)
				case <-browserAIAgentKeyRotateStop:
					return
				}
			}
		}()
	})
}

func runBrowserAIAgentKeyDailyRotation(manager *logstore.BrowserAIManager) {
	if manager == nil {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	// Continuously reconcile Offline vs Uninstalled for all laptops (network on + EXE missing).
	manager.ReconcileMissingGuardsForOfflineAgents(ctx)
	n, err := manager.AutoRotateDailyAgentUninstallKeys(ctx)
	if err != nil {
		fmt.Printf("[browser-ai] daily uninstall-key auto-rotate error: %v (rotated=%d)\n", err, n)
		return
	}
	if n > 0 {
		fmt.Printf("[browser-ai] daily uninstall-key auto-rotate: rotated=%d\n", n)
	}
}

// uninstallLocked reports whether clientIP is locked out. The DB is the source of truth so the
// lockout survives restarts and is shared across nodes; memory is only a fallback without a DB.
func (h *BrowserAIHandler) uninstallLocked(ctx context.Context, clientIP string) bool {
	if h.manager != nil && h.manager.GetDB() != nil {
		if locked, err := h.manager.IsUninstallLockedOut(ctx, clientIP, maxUninstallAttempts, uninstallLockoutPeriod); err == nil {
			return locked
		}
	}
	uninstallAttemptsMu.Lock()
	defer uninstallAttemptsMu.Unlock()
	state, exists := uninstallAttempts[clientIP]
	return exists && state.count >= maxUninstallAttempts && time.Since(state.last) <= uninstallLockoutPeriod
}

// uninstallRecordFailure records a failed attempt and returns the current failure count.
func (h *BrowserAIHandler) uninstallRecordFailure(ctx context.Context, clientIP string) int {
	if h.manager != nil && h.manager.GetDB() != nil {
		if n, err := h.manager.RecordUninstallFailure(ctx, clientIP, uninstallLockoutPeriod); err == nil {
			return n
		}
	}
	uninstallAttemptsMu.Lock()
	defer uninstallAttemptsMu.Unlock()
	state := uninstallAttempts[clientIP]
	if time.Since(state.last) > uninstallLockoutPeriod {
		state.count = 0
	}
	state.count++
	state.last = time.Now()
	uninstallAttempts[clientIP] = state
	return state.count
}

func (h *BrowserAIHandler) uninstallClearFailures(ctx context.Context, clientIP string) {
	if h.manager != nil && h.manager.GetDB() != nil {
		_ = h.manager.ClearUninstallLockout(ctx, clientIP)
	}
	// Clear the in-memory fallback map (never recurse — that panics on unlock).
	uninstallAttemptsMu.Lock()
	delete(uninstallAttempts, clientIP)
	uninstallAttemptsMu.Unlock()
}

const (
	maxUninstallAttempts   = 5
	uninstallLockoutPeriod = 15 * time.Minute
)

func (h *BrowserAIHandler) listAgents(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	status := string(ctx.QueryArgs().Peek("status"))
	search := string(ctx.QueryArgs().Peek("search"))
	agentType := string(ctx.QueryArgs().Peek("agent_type"))
	limit, _ := strconv.Atoi(string(ctx.QueryArgs().Peek("limit")))
	offset, _ := strconv.Atoi(string(ctx.QueryArgs().Peek("offset")))
	if limit <= 0 {
		limit = 50
	}
	agents, total, err := h.manager.ListAgents(ctx, status, search, limit, offset, agentType)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	activeCount, uninstalledCount, pausedCount, offlineCount, _ := h.manager.CountAgentsStatus(ctx, search, agentType)
	SendJSON(ctx, map[string]any{
		"agents":             agents,
		"total":              total,
		"active_count":       activeCount,
		"offline_count":      offlineCount,
		"uninstalled_count":  uninstalledCount,
		"paused_count":       pausedCount,
		"limit":              limit,
		"offset":             offset,
		"latest_version":     readGuardReleaseVersion(),
		"latest_mac_version": readGuardMacReleaseVersion(),
	})
}

func (h *BrowserAIHandler) getAgentEmails(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	agent, err := h.manager.GetAgent(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "Agent not found")
		return
	}
	emails, err := h.manager.GetAgentEmails(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	display := logstore.AgentDisplayEmail(*agent)
	primary := ""
	secondary := 0
	for _, e := range emails {
		if e.Primary {
			primary = e.Email
		} else {
			secondary++
		}
	}
	if primary == "" {
		primary = display
	}
	SendJSON(ctx, map[string]any{
		"agent_id":         agent.ID,
		"hostname":         agent.Hostname,
		"display_email":    display,
		"primary_email":    primary,
		"contact_email":    agent.ContactEmail,
		"emails":           emails,
		"total":            len(emails),
		"secondary_count":  secondary,
	})
}

func (h *BrowserAIHandler) agentExtensionStatusHistory(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	agent, err := h.manager.GetAgent(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "Agent not found")
		return
	}
	limit, _ := strconv.Atoi(string(ctx.QueryArgs().Peek("limit")))
	if limit <= 0 || limit > 500 {
		limit = 200
	}
	events, err := h.manager.ListAgentExtensionStatusHistory(ctx, id, limit)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{
		"events":           events,
		"current_status":   agent.ExtensionStatus,
		"is_online":        agent.IsOnline,
		"last_seen_at":     agent.LastSeenAt,
		"auto_delete_days": 7,
	})
}

func (h *BrowserAIHandler) clearAgentExtensionStatusHistory(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	if err := h.manager.ClearAgentExtensionStatusHistory(ctx, id); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{
		"status":  "ok",
		"message": "Extension connection history successfully cleared",
	})
}

// heartbeatDBTimeout stays below the Guard's own heartbeat timeout (agent_heartbeat.py).
const heartbeatDBTimeout = 8 * time.Second

func (h *BrowserAIHandler) agentHeartbeat(ctx *fasthttp.RequestCtx) {
	if !h.verifyGuardSecurity(ctx) {
		return
	}
	h.ensureDB(ctx)
	var body logstore.BrowserAIAgent
	if err := sonic.Unmarshal(ctx.PostBody(), &body); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	if strings.TrimSpace(body.ID) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "agent id is required")
		return
	}
	body.AgentType = logstore.NormalizeBrowserAIAgentType(body.AgentType)
	host := strings.ToLower(strings.TrimSpace(body.Hostname))
	// Laptop-only setups: drop shared network proxy heartbeats (corp-network-proxy)
	// so they cannot reappear after admin delete. Opt back in with BROWSER_AI_ALLOW_NETWORK_AGENTS=1.
	allowNetwork := strings.TrimSpace(os.Getenv("BROWSER_AI_ALLOW_NETWORK_AGENTS"))
	allowNetworkOn := allowNetwork == "1" || strings.EqualFold(allowNetwork, "true") || strings.EqualFold(allowNetwork, "yes")
	if !allowNetworkOn && (body.AgentType == "network" || host == "corp-network-proxy" || strings.HasPrefix(strings.ToLower(strings.TrimSpace(body.ID)), "network-")) {
		SendJSON(ctx, map[string]any{
			"status":  "ignored",
			"reason":  "network agents disabled",
			"command": "",
		})
		return
	}
	if strings.TrimSpace(body.IPAddress) == "" {
		body.IPAddress = ctx.RemoteIP().String()
	}
	// Answer before the Guard gives up, and never hold a database connection after it has.
	dbCtx, cancel := context.WithTimeout(ctx, heartbeatDBTimeout)
	defer cancel()
	agent, err := h.manager.UpsertAgentHeartbeat(dbCtx, &body)
	if err != nil {
		errMsg := err.Error()
		// License dead / seat full → 403 so Guard enters DIRECT standby (not 500 noise).
		if strings.Contains(errMsg, "SEAT_LIMIT_REACHED") ||
			strings.Contains(errMsg, "LICENSE_INACTIVE") ||
			strings.Contains(errMsg, "LICENSE_EXPIRED") ||
			strings.Contains(errMsg, "LICENSE_CHECK_FAILED") ||
			strings.Contains(errMsg, "License Invalid") {
			SendError(ctx, fasthttp.StatusForbidden, errMsg)
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, errMsg)
		return
	}
	settings, _ := h.manager.GetAgentSettings(dbCtx)
	fleet, _ := h.manager.GetFleetConfig(dbCtx)
	command := ""
	if agent != nil && (agent.UninstallRequested || agent.Status == logstore.AgentStatusUninstallPending) {
		command = "uninstall"
	} else if agent != nil && agent.Status == logstore.AgentStatusPaused {
		command = "pause"
	} else if agent != nil && agent.Status == logstore.AgentStatusActive {
		command = "resume"
	}
	var agentData any = agent
	if agent != nil {
		agentMap := map[string]any{}
		if b, err := sonic.Marshal(agent); err == nil {
			_ = sonic.Unmarshal(b, &agentMap)
		}
		agentMap["uninstall_key_hash"] = agent.UninstallKeyHash
		agentData = agentMap
	}
	var settingsData any = settings
	if settings != nil {
		settingsMap := map[string]any{}
		if b, err := sonic.Marshal(settings); err == nil {
			_ = sonic.Unmarshal(b, &settingsMap)
		}
		settingsMap["uninstall_key_hash"] = settings.UninstallKeyHash
		settingsData = settingsMap
	}

	resp := map[string]any{
		"status":       "success",
		"agent":        agentData,
		"settings":     settingsData,
		"fleet_config": fleet,
		"command":      command,
	}
	if command != "uninstall" {
		resp["latest_guard_version"] = readGuardReleaseVersion()
		resp["latest_mac_guard_version"] = readGuardMacReleaseVersion()
		if bundle := heartbeatProxyBundle(); bundle != nil {
			resp["proxy_bundle"] = bundle
		}
	}
	SendJSON(ctx, resp)
}

func (h *BrowserAIHandler) getAgentSettings(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	settings, err := h.manager.GetAgentSettings(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	resp := map[string]any{"settings": settings}
	if plainKey, err := h.manager.GetCompanyUninstallKeyReveal(ctx); err == nil && plainKey != "" {
		resp["uninstall_key"] = plainKey
	}
	SendJSON(ctx, resp)
}

func (h *BrowserAIHandler) getCompanyUninstallKey(ctx *fasthttp.RequestCtx) {
	if !h.requireGuardAdmin(ctx, "Admin role required to view the company uninstall key") {
		return
	}
	h.ensureDB(ctx)
	plainKey, err := h.manager.GetCompanyUninstallKeyReveal(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{
		"uninstall_key":  plainKey,
		"key_configured": true,
	})
}

func (h *BrowserAIHandler) saveUninstallKey(ctx *fasthttp.RequestCtx) {
	if !h.requireGuardAdmin(ctx, "Admin role required to change the company uninstall key") {
		return
	}
	h.ensureDB(ctx)
	var req struct {
		Key                 string `json:"key"`
		RequireUninstallKey *bool  `json:"require_uninstall_key"`
		UpdatedBy           string `json:"updated_by"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	if strings.TrimSpace(req.Key) == "" && req.RequireUninstallKey == nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Provide uninstall key and/or require_uninstall_key")
		return
	}
	settings, err := h.manager.SaveUninstallKey(ctx, req.Key, req.UpdatedBy, req.RequireUninstallKey)
	if err != nil {
		msg := err.Error()
		if strings.Contains(msg, "uninstall key") || strings.Contains(msg, "not allowed") {
			SendError(ctx, fasthttp.StatusBadRequest, msg)
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, msg)
		return
	}
	resp := map[string]any{"status": "success", "settings": settings}
	if plainKey, err := h.manager.GetCompanyUninstallKeyReveal(ctx); err == nil && plainKey != "" {
		resp["uninstall_key"] = plainKey
	}
	SendJSON(ctx, resp)
}

func (h *BrowserAIHandler) verifyUninstall(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	clientIP := clientIPAddress(ctx)

	if h.uninstallLocked(ctx, clientIP) {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many failed uninstall attempts. Locked out for 15 minutes.")
		return
	}

	var req struct {
		Key     string `json:"key"`
		AgentID string `json:"agent_id"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	ok, settings, err := h.manager.VerifyAgentUninstallKey(ctx, req.AgentID, req.Key)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	if !ok {
		targetID := strings.TrimSpace(req.AgentID)
		if targetID == "" {
			if db := h.manager.GetDB(); db != nil {
				var fallback logstore.BrowserAIAgent
				if db.WithContext(ctx).Where("ip_address = ?", clientIP).Order("last_seen_at DESC").First(&fallback).Error == nil {
					targetID = fallback.ID
				}
			}
		}
		if targetID != "" && h.manager != nil {
			_ = h.manager.RecordAgentTamper(ctx, targetID, "Unauthorized key verification attempted with invalid key")
		}
		fails := h.uninstallRecordFailure(ctx, clientIP)

		if fails >= maxUninstallAttempts {
			SendError(ctx, fasthttp.StatusTooManyRequests, "Too many failed uninstall attempts. Locked out for 15 minutes.")
			return
		}
	} else {
		h.uninstallClearFailures(ctx, clientIP)
	}

	SendJSON(ctx, map[string]any{
		"valid":    ok,
		"settings": settings,
	})
}

func (h *BrowserAIHandler) uninstallAgent(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	clientIP := clientIPAddress(ctx)

	if h.uninstallLocked(ctx, clientIP) {
		SendError(ctx, fasthttp.StatusTooManyRequests, "Too many failed uninstall attempts. Locked out for 15 minutes.")
		return
	}

	var req struct {
		AgentID string `json:"agent_id"`
		Key     string `json:"key"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	ok, settings, err := h.manager.VerifyAgentUninstallKey(ctx, req.AgentID, req.Key)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	if !ok {
		targetID := strings.TrimSpace(req.AgentID)
		if targetID == "" {
			if db := h.manager.GetDB(); db != nil {
				var fallback logstore.BrowserAIAgent
				if db.WithContext(ctx).Where("ip_address = ?", clientIP).Order("last_seen_at DESC").First(&fallback).Error == nil {
					targetID = fallback.ID
				}
			}
		}
		if targetID != "" && h.manager != nil {
			_ = h.manager.RecordAgentTamper(ctx, targetID, "Unauthorized uninstall attempted with invalid key")
		}
		// If neither company nor Guard key works — distinguish "no company key and no agent key"
		agentOK := strings.TrimSpace(req.AgentID) != ""
		if settings != nil && !settings.KeyConfigured && !agentOK {
			SendError(ctx, fasthttp.StatusForbidden, "Set a company uninstall key in Browser AI → Setup, or use this Guard's uninstall key")
			return
		}
		fails := h.uninstallRecordFailure(ctx, clientIP)

		if fails >= maxUninstallAttempts {
			SendError(ctx, fasthttp.StatusTooManyRequests, "Too many failed uninstall attempts. Locked out for 15 minutes.")
			return
		}
		SendError(ctx, fasthttp.StatusForbidden, "Invalid uninstall key")
		return
	}

	h.uninstallClearFailures(ctx, clientIP)
	agent, err := h.manager.MarkAgentUninstalled(ctx, req.AgentID)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{
		"status":   "success",
		"agent":    agent,
		"settings": settings,
	})
}

func (h *BrowserAIHandler) remoteUninstallAgent(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	var req struct {
		Key string `json:"key"`
	}
	if len(ctx.PostBody()) > 0 {
		if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
			return
		}
	}
	valid, settings, err := h.manager.VerifyAgentUninstallKey(ctx, id, req.Key)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	if !valid {
		_ = settings
		SendError(ctx, fasthttp.StatusForbidden, "Invalid uninstall key — use this Guard's key or the company uninstall key")
		return
	}
	agent, err := h.manager.RequestRemoteUninstall(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	guardEvents.notify(id, guardEventUninstall)
	SendJSON(ctx, map[string]any{"status": "success", "agent": agent, "command": "uninstall"})
}

func (h *BrowserAIHandler) getAgentUninstallKey(ctx *fasthttp.RequestCtx) {
	if !h.requireGuardAdmin(ctx, "Admin role required to view Guard uninstall keys") {
		return
	}
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	plain, agent, err := h.manager.GetAgentUninstallKeyReveal(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{
		"agent_id":                 agent.ID,
		"hostname":                 agent.Hostname,
		"uninstall_key":            plain,
		"has_key":                  true,
		"uninstall_key_rotated_at": agent.UninstallKeyRotatedAt,
	})
}

func (h *BrowserAIHandler) rotateAgentUninstallKey(ctx *fasthttp.RequestCtx) {
	if !h.requireGuardAdmin(ctx, "Admin role required to rotate Guard uninstall keys") {
		return
	}
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	plain, agent, err := h.manager.RotateAgentUninstallKey(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{
		"status":                   "success",
		"agent_id":                 agent.ID,
		"hostname":                 agent.Hostname,
		"uninstall_key":            plain,
		"uninstall_key_rotated_at": agent.UninstallKeyRotatedAt,
	})
}

func (h *BrowserAIHandler) deleteAgent(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	deleted, err := h.manager.DeleteAgents(ctx, []string{id})
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	if deleted == 0 {
		SendError(ctx, fasthttp.StatusNotFound, "Agent not found")
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "deleted": deleted})
}

func (h *BrowserAIHandler) bulkDeleteAgents(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	var req struct {
		IDs []string `json:"ids"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	deleted, err := h.manager.DeleteAgents(ctx, req.IDs)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "deleted": deleted})
}

func (h *BrowserAIHandler) ackRemoteUninstall(ctx *fasthttp.RequestCtx) {
	if !h.verifyGuardSecurity(ctx) {
		return
	}
	h.ensureDB(ctx)
	var req struct {
		AgentID string `json:"agent_id"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	agent, err := h.manager.AckRemoteUninstall(ctx, req.AgentID)
	if err != nil {
		if strings.Contains(err.Error(), "not requested") || strings.Contains(err.Error(), "not found") {
			SendError(ctx, fasthttp.StatusForbidden, err.Error())
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "agent": agent})
}

// remoteUninstallGrace is how long after an admin-approved uninstall the laptop's
// Windows uninstaller may skip the key prompt.
const remoteUninstallGrace = 15 * time.Minute

// uninstallStatus lets the Guard uninstaller skip the key prompt only when an admin
// already approved removal of this agent from the dashboard.
func (h *BrowserAIHandler) uninstallStatus(ctx *fasthttp.RequestCtx) {
	if !h.verifyGuardSecurity(ctx) {
		return
	}
	h.ensureDB(ctx)
	var req struct {
		AgentID string `json:"agent_id"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil || strings.TrimSpace(req.AgentID) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "agent_id is required")
		return
	}
	agent, err := h.manager.GetAgent(ctx, strings.TrimSpace(req.AgentID))
	if err != nil || agent == nil {
		SendJSON(ctx, map[string]any{"authorized": false})
		return
	}
	SendJSON(ctx, map[string]any{"authorized": remoteUninstallAuthorized(agent, time.Now()), "status": agent.Status})
}

func remoteUninstallAuthorized(agent *logstore.BrowserAIAgent, now time.Time) bool {
	if agent == nil {
		return false
	}
	if agent.UninstallRequested || agent.Status == logstore.AgentStatusUninstallPending {
		return true
	}
	return agent.Status == logstore.AgentStatusUninstalled && agent.UninstalledAt != nil &&
		now.Sub(*agent.UninstalledAt) <= remoteUninstallGrace
}

type warningEmailPayload struct {
	To            string `json:"to"`
	Subject       string `json:"subject"`
	Message       string `json:"message"`
	AgentID       string `json:"agent_id"`
	AgentHostname string `json:"agent_hostname"`
	AllowedCount  *int64 `json:"allowed_count"`
	BlockedCount  *int64 `json:"blocked_count"`
	WarnCount     *int64 `json:"warn_count"`
	RedactCount   *int64 `json:"redact_count"`
}

func (h *BrowserAIHandler) sendWarningEmail(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Configuration store not available")
		return
	}
	h.ensureDB(ctx)
	var payload warningEmailPayload
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	to := strings.TrimSpace(payload.To)
	if to == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Recipient email address ('to') is required")
		return
	}
	if !strings.Contains(to, "@") || !strings.Contains(to, ".") {
		SendError(ctx, fasthttp.StatusBadRequest, "Recipient email address looks invalid")
		return
	}
	subject := strings.TrimSpace(payload.Subject)
	if subject == "" {
		subject = "Gateway Security Policy Warning"
	}
	message := strings.TrimSpace(payload.Message)
	if message == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Warning message cannot be empty")
		return
	}

	sentBy := ""
	if u := ctx.UserValue("user"); u != nil {
		if m, ok := u.(map[string]any); ok {
			if e, ok := m["email"].(string); ok {
				sentBy = e
			} else if n, ok := m["username"].(string); ok {
				sentBy = n
			}
		}
	}
	if sentBy == "" {
		sentBy = auditInitiator(h.configStore, ctx)
	}
	recordEmail := func(status, detail string) {
		if h.manager == nil {
			return
		}
		_ = h.manager.RecordWarningEmail(ctx, &logstore.BrowserAIWarningEmailLog{
			ToEmail:       to,
			Subject:       subject,
			Message:       message,
			AgentID:       strings.TrimSpace(payload.AgentID),
			AgentHostname: strings.TrimSpace(payload.AgentHostname),
			SentBy:        sentBy,
			Status:        status,
			ErrorDetail:   detail,
		})
	}
	failBeforeSend := func(code int, msg string) {
		recordEmail("failed", msg)
		SendError(ctx, code, msg)
	}

	smtpConfig, err := h.configStore.GetSMTPConfig(ctx)
	if err != nil {
		failBeforeSend(fasthttp.StatusInternalServerError, "Failed to retrieve SMTP configuration: "+err.Error())
		return
	}
	if smtpConfig == nil || !smtpConfig.Enabled {
		failBeforeSend(fasthttp.StatusBadRequest, "SMTP is not enabled. Please configure and enable SMTP in Settings → Security before sending security warning emails.")
		return
	}
	if strings.TrimSpace(smtpConfig.Host) == "" {
		failBeforeSend(fasthttp.StatusBadRequest, "SMTP host is empty. Set Host in Settings → Security SMTP settings.")
		return
	}
	if strings.TrimSpace(smtpConfig.FromEmail) == "" && strings.TrimSpace(smtpConfig.Username) == "" {
		failBeforeSend(fasthttp.StatusBadRequest, "SMTP From Email is empty. Set From Email in Settings → Security SMTP settings.")
		return
	}

	deviceInfo := ""
	if !strings.Contains(message, "DEVICE REPORT") && (payload.AgentHostname != "" || payload.AgentID != "") {
		deviceInfo = fmt.Sprintf("\n\n--- TARGET DEVICE ---\nHostname: %s\nAgent ID: %s", payload.AgentHostname, payload.AgentID)
	}

	// Avoid duplicating stats when the UI message already embeds the report summary.
	statsBlock := ""
	if !strings.Contains(message, "VIOLATION SUMMARY") &&
		(payload.AllowedCount != nil || payload.BlockedCount != nil || payload.WarnCount != nil || payload.RedactCount != nil) {
		var allowed, blocked, warn, redact int64
		if payload.AllowedCount != nil {
			allowed = *payload.AllowedCount
		}
		if payload.BlockedCount != nil {
			blocked = *payload.BlockedCount
		}
		if payload.WarnCount != nil {
			warn = *payload.WarnCount
		}
		if payload.RedactCount != nil {
			redact = *payload.RedactCount
		}
		statsBlock = fmt.Sprintf(
			"\n\n--- VIOLATION SUMMARY ---\nAllowed: %d\nBlocked: %d\nWarned: %d\nRedacted: %d",
			allowed, blocked, warn, redact,
		)
	}

	body := fmt.Sprintf(
		"Gateway Browser Guard — Security Warning Report\n"+
			"==================================================\n\n"+
			"%s"+
			"%s"+
			"%s\n\n"+
			"==================================================\n"+
			"Sent via Gateway Enterprise Security Console\n"+
			"(SMTP: Settings → Security)\n",
		message,
		deviceInfo,
		statsBlock,
	)

	if err := mailer.Send(smtpToMailer(smtpConfig), mailer.Message{
		To:      to,
		Subject: subject,
		Body:    body,
	}); err != nil {
		recordEmail("failed", err.Error())
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to send warning email: %v", err))
		return
	}

	recordEmail("sent", "")
	if h.manager != nil {
		// Remember contact email on the agent for next Insights warning (never over an admin-saved one).
		if aid := strings.TrimSpace(payload.AgentID); aid != "" {
			_, _ = h.manager.RememberAgentContactEmail(ctx, aid, to)
		}
	}

	SendJSON(ctx, map[string]any{
		"status":  "success",
		"message": "Security warning email sent successfully",
		"to":      to,
	})
}

func (h *BrowserAIHandler) getInsightStats(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	if h.manager == nil {
		SendJSON(ctx, map[string]any{"stats": []any{}, "totals": map[string]int64{}})
		return
	}
	stats, totals, err := h.manager.GetAgentInsightStats(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{
		"stats":  stats,
		"totals": totals,
	})
}

func (h *BrowserAIHandler) updateAgentContactEmail(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "agent id is required")
		return
	}
	var body struct {
		ContactEmail string `json:"contact_email"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &body); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	agent, err := h.manager.UpdateAgentContactEmail(ctx, id, body.ContactEmail)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "agent": agent})
}

func (h *BrowserAIHandler) pauseAgent(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	agent, err := h.manager.PauseAgent(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	guardEvents.notify(id, guardEventPause)
	SendJSON(ctx, map[string]any{"status": "success", "agent": agent, "command": "pause"})
}

func (h *BrowserAIHandler) resumeAgent(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	agent, err := h.manager.ResumeAgent(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	guardEvents.notify(id, guardEventResume)
	SendJSON(ctx, map[string]any{"status": "success", "agent": agent, "command": "resume"})
}

func (h *BrowserAIHandler) allowReinstallAgent(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	agent, err := h.manager.AllowReinstallAgent(ctx, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "agent": agent})
}

func (h *BrowserAIHandler) clearAgentTamper(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || strings.TrimSpace(id) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing agent ID")
		return
	}
	if err := h.manager.ClearAgentTamper(ctx, id); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	guardEvents.notify(strings.TrimSpace(id), guardEventResume)
	SendJSON(ctx, map[string]any{
		"status":  "ok",
		"message": "Tamper status cleared",
	})
}

// reportAgentTamper is a last-gasp Guard route: orphan failsafe reports unauthorized
// kill/remove when the EXE is already dead (no heartbeat).
func (h *BrowserAIHandler) reportAgentTamper(ctx *fasthttp.RequestCtx) {
	if !h.verifyGuardSecurity(ctx) {
		return
	}
	h.ensureDB(ctx)
	var req struct {
		AgentID string `json:"agent_id"`
		Detail  string `json:"detail"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	agentID := strings.TrimSpace(req.AgentID)
	if agentID == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "agent_id is required")
		return
	}
	detail := strings.TrimSpace(req.Detail)
	if detail == "" {
		detail = "Unauthorized process kill / remove attempt"
	}
	if err := h.manager.RecordAgentTamper(ctx, agentID, detail); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "ok", "health_status": "tampered"})
}
