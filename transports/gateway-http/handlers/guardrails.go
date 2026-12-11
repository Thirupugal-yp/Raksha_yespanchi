package handlers

import (
	"encoding/json"
	"strconv"
	"sync"

	"github.com/fasthttp/router"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/plugins/guardrails"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

// GuardrailsHandler manages runtime configuration updates for Guardrails.
type GuardrailsHandler struct {
	store         *lib.Config
	configManager ConfigManager
	saveMu        sync.Mutex
}

// NewGuardrailsHandler creates a new handler for guardrails configuration management.
func NewGuardrailsHandler(configManager ConfigManager, store *lib.Config) *GuardrailsHandler {
	return &GuardrailsHandler{
		configManager: configManager,
		store:         store,
	}
}

// RegisterRoutes registers the configuration-related routes.
func (h *GuardrailsHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	r.GET("/api/guardrails/config", lib.ChainMiddlewares(h.getConfig, middlewares...))
	r.PUT("/api/guardrails/config", lib.ChainMiddlewares(h.updateConfig, middlewares...))
	r.PUT("/api/guardrails/rules", lib.ChainMiddlewares(h.updateRules, middlewares...))
	r.POST("/api/guardrails/rules", lib.ChainMiddlewares(h.createRule, middlewares...))
	r.PUT("/api/guardrails/rules/{id}", lib.ChainMiddlewares(h.updateRuleByID, middlewares...))
	r.DELETE("/api/guardrails/rules/{id}", lib.ChainMiddlewares(h.deleteRuleByID, middlewares...))
	r.PUT("/api/guardrails/providers", lib.ChainMiddlewares(h.updateProviders, middlewares...))
	r.POST("/api/guardrails/providers", lib.ChainMiddlewares(h.createProvider, middlewares...))
	r.PUT("/api/guardrails/providers/{id}", lib.ChainMiddlewares(h.updateProviderByID, middlewares...))
	r.DELETE("/api/guardrails/providers/{id}", lib.ChainMiddlewares(h.deleteProviderByID, middlewares...))
}

// getConfig handles GET /api/guardrails/config - Get the current guardrails configuration
func (h *GuardrailsHandler) getConfig(ctx *fasthttp.RequestCtx) {
	h.store.Mu.RLock()
	defer h.store.Mu.RUnlock()

	if h.store.GuardrailsConfig == nil {
		SendJSON(ctx, &lib.GuardrailsConfig{})
		return
	}
	SendJSON(ctx, h.store.GuardrailsConfig)
}

// updateConfig handles PUT /api/guardrails/config - Updates the guardrails configuration
// and reloads the guardrails plugin so rules take effect immediately.
func (h *GuardrailsHandler) updateConfig(ctx *fasthttp.RequestCtx) {
	var payload lib.GuardrailsConfig

	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	h.saveConfig(ctx, payload)
}

// updateRules handles PUT /api/guardrails/rules - replaces only the rules, keeping providers.
func (h *GuardrailsHandler) updateRules(ctx *fasthttp.RequestCtx) {
	var body struct {
		GuardrailRules []lib.GuardrailRule `json:"guardrail_rules"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &body); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	next.GuardrailRules = body.GuardrailRules
	h.saveConfig(ctx, next)
}

// updateProviders handles PUT /api/guardrails/providers - replaces only the providers, keeping rules.
func (h *GuardrailsHandler) updateProviders(ctx *fasthttp.RequestCtx) {
	var body struct {
		GuardrailProviders []lib.GuardrailProvider `json:"guardrail_providers"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &body); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	next.GuardrailProviders = body.GuardrailProviders
	h.saveConfig(ctx, next)
}

func (h *GuardrailsHandler) currentConfig() lib.GuardrailsConfig {
	h.store.Mu.RLock()
	defer h.store.Mu.RUnlock()
	if h.store.GuardrailsConfig == nil {
		return lib.GuardrailsConfig{}
	}
	return lib.GuardrailsConfig{
		GuardrailRules:     append([]lib.GuardrailRule(nil), h.store.GuardrailsConfig.GuardrailRules...),
		GuardrailProviders: append([]lib.GuardrailProvider(nil), h.store.GuardrailsConfig.GuardrailProviders...),
	}
}

func (h *GuardrailsHandler) createRule(ctx *fasthttp.RequestCtx) {
	var rule lib.GuardrailRule
	if err := json.Unmarshal(ctx.PostBody(), &rule); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	maxID := 0
	for _, r := range next.GuardrailRules {
		if r.ID > maxID {
			maxID = r.ID
		}
	}
	rule.ID = maxID + 1
	next.GuardrailRules = append(next.GuardrailRules, rule)
	h.saveConfig(ctx, next)
}

func (h *GuardrailsHandler) updateRuleByID(ctx *fasthttp.RequestCtx) {
	id, err := strconv.Atoi(pathID(ctx, "id"))
	if err != nil || id <= 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid rule id")
		return
	}
	var rule lib.GuardrailRule
	if err := json.Unmarshal(ctx.PostBody(), &rule); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	found := false
	for i := range next.GuardrailRules {
		if next.GuardrailRules[i].ID == id {
			rule.ID = id
			next.GuardrailRules[i] = rule
			found = true
			break
		}
	}
	if !found {
		SendError(ctx, fasthttp.StatusNotFound, "Rule not found")
		return
	}
	h.saveConfig(ctx, next)
}

func (h *GuardrailsHandler) deleteRuleByID(ctx *fasthttp.RequestCtx) {
	id, err := strconv.Atoi(pathID(ctx, "id"))
	if err != nil || id <= 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid rule id")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	out := make([]lib.GuardrailRule, 0, len(next.GuardrailRules))
	found := false
	for _, r := range next.GuardrailRules {
		if r.ID == id {
			found = true
			continue
		}
		out = append(out, r)
	}
	if !found {
		SendError(ctx, fasthttp.StatusNotFound, "Rule not found")
		return
	}
	next.GuardrailRules = out
	h.saveConfig(ctx, next)
}

func (h *GuardrailsHandler) createProvider(ctx *fasthttp.RequestCtx) {
	var provider lib.GuardrailProvider
	if err := json.Unmarshal(ctx.PostBody(), &provider); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	maxID := 0
	for _, p := range next.GuardrailProviders {
		if p.ID > maxID {
			maxID = p.ID
		}
	}
	provider.ID = maxID + 1
	next.GuardrailProviders = append(next.GuardrailProviders, provider)
	h.saveConfig(ctx, next)
}

func (h *GuardrailsHandler) updateProviderByID(ctx *fasthttp.RequestCtx) {
	id, err := strconv.Atoi(pathID(ctx, "id"))
	if err != nil || id <= 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid provider id")
		return
	}
	var provider lib.GuardrailProvider
	if err := json.Unmarshal(ctx.PostBody(), &provider); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	found := false
	for i := range next.GuardrailProviders {
		if next.GuardrailProviders[i].ID == id {
			provider.ID = id
			next.GuardrailProviders[i] = provider
			found = true
			break
		}
	}
	if !found {
		SendError(ctx, fasthttp.StatusNotFound, "Provider not found")
		return
	}
	h.saveConfig(ctx, next)
}

func (h *GuardrailsHandler) deleteProviderByID(ctx *fasthttp.RequestCtx) {
	id, err := strconv.Atoi(pathID(ctx, "id"))
	if err != nil || id <= 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid provider id")
		return
	}
	h.saveMu.Lock()
	defer h.saveMu.Unlock()
	next := h.currentConfig()
	out := make([]lib.GuardrailProvider, 0, len(next.GuardrailProviders))
	found := false
	for _, p := range next.GuardrailProviders {
		if p.ID == id {
			found = true
			continue
		}
		out = append(out, p)
	}
	if !found {
		SendError(ctx, fasthttp.StatusNotFound, "Provider not found")
		return
	}
	next.GuardrailProviders = out
	h.saveConfig(ctx, next)
}

// saveConfig validates, persists and applies a full guardrails config. Callers hold saveMu.
func (h *GuardrailsHandler) saveConfig(ctx *fasthttp.RequestCtx, payload lib.GuardrailsConfig) {
	if _, err := lib.NormalizeGuardrailRuleVKs(ctx, h.store, &payload, true); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	pluginCfg := &guardrails.Config{}
	cfgBytes, err := json.Marshal(payload)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid guardrails configuration")
		return
	}
	if err := json.Unmarshal(cfgBytes, pluginCfg); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid guardrails configuration")
		return
	}
	if err := guardrails.ValidateConfig(pluginCfg); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}

	if err := h.store.PersistGuardrailsConfig(&payload); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to save guardrails config: "+err.Error())
		return
	}

	h.store.Mu.Lock()
	h.store.GuardrailsConfig = &payload
	h.store.Mu.Unlock()

	// InstantiatePlugin(guardrails) reads gatewayConfig.GuardrailsConfig — reload so CEL/providers apply now.
	if h.configManager != nil {
		if err := h.configManager.ReloadPlugin(ctx, guardrails.PluginName, nil, nil, nil, nil); err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Guardrails config saved but plugin reload failed: "+err.Error())
			return
		}
	}

	SendJSON(ctx, map[string]any{"success": true, "reloaded": true})
}
