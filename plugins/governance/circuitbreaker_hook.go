package governance

import (
	"context"
	"strings"
	"sync"
	"time"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/circuitbreaker"
	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

type circuitBreakerCtxKey string

const (
	circuitBreakerPrimaryProviderKey circuitBreakerCtxKey = "governance-circuit-breaker-primary-provider"
	circuitBreakerPrimaryModelKey    circuitBreakerCtxKey = "governance-circuit-breaker-primary-model"
)

var (
	cbPolicySyncMu   sync.Mutex
	cbPolicySyncedAt time.Time
)

// syncCircuitBreakerPoliciesFromStore refreshes in-memory CB policies from the
// config store. Needed when CRUD landed on another process/replica, or when
// this process started before policies existed. Throttled to avoid a DB read
// on every request.
func (p *GovernancePlugin) syncCircuitBreakerPoliciesFromStore() {
	if p == nil || p.configStore == nil {
		return
	}
	ws, ok := configstore.AsWorkspaceStore(p.configStore)
	if !ok || ws == nil {
		return
	}
	// At most one refresh every 5s, including when no policies exist (otherwise every request
	// would hit the DB). The slot is claimed before querying so concurrent requests skip
	// instead of queueing behind the read.
	cbPolicySyncMu.Lock()
	if time.Since(cbPolicySyncedAt) < 5*time.Second {
		cbPolicySyncMu.Unlock()
		return
	}
	cbPolicySyncedAt = time.Now()
	cbPolicySyncMu.Unlock()

	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	rows, err := ws.ListCircuitBreakerPolicies(ctx)
	if err != nil {
		return
	}
	circuitbreaker.Default.LoadPolicies(rows)
}

// vkAllowsEndpoint reports whether the virtual key may call provider/model, using the same
// blacklist and allowed-models rules as provider selection. A nil key allows everything.
func (p *GovernancePlugin) vkAllowsEndpoint(vk *configstoreTables.TableVirtualKey, provider, model string) bool {
	if vk == nil {
		return true
	}
	for _, cfg := range vk.ProviderConfigs {
		if !strings.EqualFold(strings.TrimSpace(cfg.Provider), strings.TrimSpace(provider)) {
			continue
		}
		if cfg.BlacklistedModels.IsBlocked(model) {
			return false
		}
		if p.modelCatalog != nil && p.inMemoryStore != nil {
			prov := schemas.ModelProvider(cfg.Provider)
			providerConfig, ok := p.inMemoryStore.GetConfiguredProviders()[prov]
			providerConfigPtr := &providerConfig
			if !ok {
				providerConfigPtr = nil
			}
			return p.modelCatalog.IsModelAllowedForProvider(prov, model, providerConfigPtr, cfg.AllowedModels)
		}
		return cfg.AllowedModels.IsAllowed(model)
	}
	return false
}

func (p *GovernancePlugin) applyCircuitBreakerFailover(ctx *schemas.GatewayContext, req *schemas.GatewayRequest, virtualKey *configstoreTables.TableVirtualKey) bool {
	p.syncCircuitBreakerPoliciesFromStore()
	provider, model, _ := req.GetRequestFields()
	if model == "" {
		return false
	}
	decision, ok := circuitbreaker.Default.ApplyFailover(provider, model)
	if !ok || decision == nil {
		return false
	}
	if !p.vkAllowsEndpoint(virtualKey, decision.ToProv, decision.ToModel) {
		ctx.AppendRoutingEngineLog(schemas.RoutingEngineCircuitBreaker, schemas.LogLevelWarn,
			"Circuit open for "+decision.FromProv+"/"+decision.FromModel+" but fallback "+decision.ToProv+"/"+decision.ToModel+
				" is not allowed for this virtual key — keeping the primary")
		return false
	}
	ctx.SetValue(schemas.GatewayContextKeyCircuitBreakerFailover,
		decision.PolicyName+"; "+decision.FromProv+"/"+decision.FromModel+" -> "+decision.ToProv+"/"+decision.ToModel)
	ctx.SetValue(circuitBreakerPrimaryProviderKey, decision.FromProv)
	ctx.SetValue(circuitBreakerPrimaryModelKey, decision.FromModel)
	if !strings.EqualFold(strings.TrimSpace(decision.FromProv), strings.TrimSpace(decision.ToProv)) {
		// Clear any routing/adaptive key pin belonging to the tripped primary provider so
		// core key selection does not send a primary-provider key ID to the fallback provider.
		ctx.ClearValue(schemas.GatewayContextKeyRoutingPinnedAPIKeyID)
	}
	req.SetProvider(schemas.ModelProvider(decision.ToProv))
	req.SetModel(decision.ToModel)
	schemas.AppendToContextList(ctx, schemas.GatewayContextKeyRoutingEnginesUsed, schemas.RoutingEngineCircuitBreaker)
	if p.logger != nil {
		p.logger.Info("[Governance] Circuit breaker failover policy=%s %s/%s → %s/%s",
			decision.PolicyName, decision.FromProv, decision.FromModel, decision.ToProv, decision.ToModel)
	}
	ctx.AppendRoutingEngineLog(schemas.RoutingEngineCircuitBreaker, schemas.LogLevelInfo,
		"Failover: "+decision.FromProv+"/"+decision.FromModel+" → "+decision.ToProv+"/"+decision.ToModel)
	return true
}

func (p *GovernancePlugin) evaluateCircuitBreakerTrip(ctx *schemas.GatewayContext, result *schemas.GatewayResponse, err *schemas.GatewayError) {
	requestType, provider, originalModel, resolvedModel := gateway.GetResponseFields(result, err)
	if gateway.IsStreamRequestType(requestType) && !gateway.IsFinalChunk(ctx) {
		return
	}
	p.syncCircuitBreakerPoliciesFromStore()
	model := originalModel
	if model == "" {
		model = resolvedModel
	}
	if model == "" {
		return
	}
	// If we failed over on this request, the upstream primary was not called — do not trip.
	if prov, _ := ctx.Value(circuitBreakerPrimaryProviderKey).(string); prov != "" {
		return
	}
	headers := collectProviderResponseHeaders(ctx, result, err)
	if len(headers) == 0 {
		return
	}
	keyID, _ := ctx.Value(schemas.GatewayContextKeySelectedKeyID).(string)
	if name, tripped := circuitbreaker.Default.EvaluateTrip(provider, model, keyID, headers); tripped {
		if p.logger != nil {
			p.logger.Info("[Governance] Circuit breaker tripped policy=%s provider=%s model=%s", name, provider, model)
		}
		ctx.AppendRoutingEngineLog(schemas.RoutingEngineCircuitBreaker, schemas.LogLevelWarn,
			"Tripped policy "+name+" — routing to fallback until cooldown expires")
	}
}

func collectProviderResponseHeaders(ctx *schemas.GatewayContext, result *schemas.GatewayResponse, err *schemas.GatewayError) map[string]string {
	if result != nil {
		if extra := result.GetExtraFields(); extra != nil && extra.ProviderResponseHeaders != nil {
			return extra.ProviderResponseHeaders
		}
	}
	if raw, ok := ctx.Value(schemas.GatewayContextKeyProviderResponseHeaders).(map[string]string); ok && len(raw) > 0 {
		return raw
	}
	return nil
}

// circuitBreakerPoliciesActive is a cheap check used by PreRequestHook gating.
func circuitBreakerPoliciesActive() bool {
	return circuitbreaker.Default.HasPolicies()
}
