package handlers

import (
	"context"
	"strings"
	"sync"
	"time"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

var (
	browserAILogRetentionOnce sync.Once
	browserAILogRetentionStop chan struct{}
)

// startBrowserAILogRetentionCleanup runs background auto-delete for Prompt Logs
// and Search Logs when retention controls are enabled (1d|7d|30d|90d|180d|365d).
func startBrowserAILogRetentionCleanup(manager *logstore.BrowserAIManager) {
	if manager == nil {
		return
	}
	browserAILogRetentionOnce.Do(func() {
		browserAILogRetentionStop = make(chan struct{})
		go func() {
			// Initial sweep shortly after boot so stale rows do not wait for UI traffic.
			runBrowserAILogRetentionSweep(manager)
			ticker := time.NewTicker(5 * time.Minute)
			defer ticker.Stop()
			for {
				select {
				case <-ticker.C:
					runBrowserAILogRetentionSweep(manager)
				case <-browserAILogRetentionStop:
					return
				}
			}
		}()
	})
}

func runBrowserAILogRetentionSweep(manager *logstore.BrowserAIManager) {
	if manager == nil || manager.GetDB() == nil {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	if cutoff := manager.ApplySearchLogAutoDelete(ctx); cutoff != nil {
		purgeInMemorySearchLogsBefore(*cutoff)
	}
	_ = manager.ApplyPromptLogAutoDelete(ctx)
}

func (h *BrowserAIHandler) getControls(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	if strings.EqualFold(string(ctx.QueryArgs().Peek("for")), "agent") {
		agentEmail := string(ctx.QueryArgs().Peek("email"))
		agentUser := string(ctx.QueryArgs().Peek("username"))
		agentUPN := string(ctx.QueryArgs().Peek("upn"))
		agentID := string(ctx.QueryArgs().Peek("agent_id"))
		if agentID == "" {
			agentID = string(ctx.Request.Header.Peek("X-Gateway-Agent-Id"))
		}
		agentEmail, agentUser, agentUPN = h.manager.ResolveAgentScopeIdentity(ctx, agentID, agentEmail, agentUser, agentUPN)
		org := h.manager.ResolveAgentOrgContext(ctx, agentEmail, agentUser, agentUPN)
		ctrl, err := h.manager.GetControlsForAgent(ctx, agentEmail, agentUser, agentUPN, org)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
			return
		}
		SendJSON(ctx, map[string]any{"controls": ctrl})
		return
	}
	scopeType := string(ctx.QueryArgs().Peek("scope_type"))
	scopeID := string(ctx.QueryArgs().Peek("scope_id"))
	scopeLabel := string(ctx.QueryArgs().Peek("scope_label"))
	ctrl, err := h.manager.GetControlsForScope(ctx, scopeType, scopeID, scopeLabel)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"controls": ctrl})
}

func (h *BrowserAIHandler) updateControls(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	var updates map[string]any
	if err := sonic.Unmarshal(ctx.PostBody(), &updates); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	scopeType, _ := updates["scope_type"].(string)
	scopeID, _ := updates["scope_id"].(string)
	scopeLabel, _ := updates["scope_label"].(string)
	if scopeType == "" {
		scopeType = string(ctx.QueryArgs().Peek("scope_type"))
	}
	if scopeID == "" {
		scopeID = string(ctx.QueryArgs().Peek("scope_id"))
	}
	if scopeLabel == "" {
		scopeLabel = string(ctx.QueryArgs().Peek("scope_label"))
	}
	ctrl, err := h.manager.UpdateControlsForScope(ctx, scopeType, scopeID, scopeLabel, updates)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	if ctrl != nil && ctrl.SearchLogAutoDelete {
		if cutoff := h.manager.ApplySearchLogAutoDelete(ctx); cutoff != nil {
			purgeInMemorySearchLogsBefore(*cutoff)
		}
	}
	if ctrl != nil && ctrl.PromptLogAutoDelete {
		h.manager.ApplyPromptLogAutoDelete(ctx)
	}
	SendJSON(ctx, map[string]any{"status": "success", "controls": ctrl})
}

// resetControls handles DELETE /api/browser-ai/controls?scope_type=&scope_id=&fields=a,b
// Removes overrides on a Customer / BU / Team / User scope so it inherits Common
// again. No fields → reset all. Common itself is never touched.
func (h *BrowserAIHandler) resetControls(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	scopeType := string(ctx.QueryArgs().Peek("scope_type"))
	scopeID := string(ctx.QueryArgs().Peek("scope_id"))
	scopeLabel := string(ctx.QueryArgs().Peek("scope_label"))
	if logstore.IsCommonScope(scopeType, scopeID) {
		SendError(ctx, fasthttp.StatusBadRequest, "pick a customer, business unit, team or user to reset")
		return
	}
	var fields []string
	if raw := strings.TrimSpace(string(ctx.QueryArgs().Peek("fields"))); raw != "" {
		fields = logstore.ParseOverriddenFields(raw)
	}
	ctrl, err := h.manager.ResetControlsForScope(ctx, scopeType, scopeID, scopeLabel, fields)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "controls": ctrl})
}

func (h *BrowserAIHandler) authorizeAISession(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	if h.manager == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Browser AI manager not initialized")
		return
	}

	var req logstore.AuthorizeAISessionRequest
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}

	agentID := string(ctx.QueryArgs().Peek("agent_id"))
	if agentID == "" {
		agentID = string(ctx.Request.Header.Peek("X-Gateway-Agent-Id"))
	}
	agentEmail := string(ctx.QueryArgs().Peek("email"))
	agentUser := string(ctx.QueryArgs().Peek("username"))
	agentUPN := string(ctx.QueryArgs().Peek("upn"))
	var resp *logstore.AuthorizeAISessionResponse
	var err error
	if agentID != "" || agentEmail != "" || agentUser != "" || agentUPN != "" {
		resp, err = h.manager.AuthorizeAISessionForAgent(safeCtx(ctx), req, agentID, agentEmail, agentUser, agentUPN)
	} else {
		resp, err = h.manager.AuthorizeAISession(ctx, req)
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}

	SendJSON(ctx, resp)
}

