package handlers

import (
	"strings"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

func (h *BrowserAIHandler) getTargetApps(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	includeDeleted := strings.EqualFold(string(ctx.QueryArgs().Peek("include_deleted")), "true")
	apps, err := h.manager.GetTargetApps(safeCtx(ctx), includeDeleted)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	scopeType := string(ctx.QueryArgs().Peek("scope_type"))
	if scopeType != "" {
		ids := h.expandScopeFilterIDs(ctx, scopeType, strings.Split(string(ctx.QueryArgs().Peek("scope_ids")), ","))
		filtered := make([]logstore.BrowserTargetApp, 0, len(apps))
		for _, a := range apps {
			if logstore.MatchGovernanceScopeFilter(a.ScopeType, a.ScopeID, scopeType, ids) {
				filtered = append(filtered, a)
			}
		}
		apps = filtered
	}
	// Agent/catalog consumers get a compact list (builtins + custom active rows).
	if strings.EqualFold(string(ctx.QueryArgs().Peek("for")), "agent") {
		out := make([]map[string]any, 0, len(apps))
		for _, a := range apps {
			if a.DeletedAt != nil {
				continue
			}
			out = append(out, map[string]any{
				"id":             a.ID,
				"app_key":        a.AppKey,
				"name":           a.Name,
				"domain":         a.Domain,
				"aliases":        a.Aliases,
				"windows_exes":   a.WindowsExes,
				"mac_bundle_ids": a.MacBundleIDs,
				"platform":       a.Platform,
				"description":    a.Description,
				"builtin":        a.Builtin,
				"scope_type":     a.ScopeType,
				"scope_id":       a.ScopeID,
			})
		}
		SendJSON(ctx, map[string]any{"apps": out})
		return
	}
	SendJSON(ctx, map[string]any{"apps": apps})
}

func (h *BrowserAIHandler) createTargetApp(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	var app logstore.BrowserTargetApp
	if err := sonic.Unmarshal(ctx.PostBody(), &app); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	if err := h.manager.CreateTargetApp(safeCtx(ctx), &app); err != nil {
		SendError(ctx, browserAITargetErrorStatus(err), err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "app": app})
}

func (h *BrowserAIHandler) updateTargetApp(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing app ID")
		return
	}
	var updates map[string]any
	if err := sonic.Unmarshal(ctx.PostBody(), &updates); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	if err := h.manager.UpdateTargetApp(safeCtx(ctx), id, updates); err != nil {
		SendError(ctx, browserAITargetErrorStatus(err), err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success"})
}

func (h *BrowserAIHandler) deleteTargetApp(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing app ID")
		return
	}
	hard := strings.EqualFold(string(ctx.QueryArgs().Peek("hard")), "true")
	if err := h.manager.DeleteTargetApp(safeCtx(ctx), id, hard); err != nil {
		SendError(ctx, browserAITargetErrorStatus(err), err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success"})
}
