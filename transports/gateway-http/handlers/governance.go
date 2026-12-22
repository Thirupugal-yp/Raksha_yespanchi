// Package handlers provides HTTP request handlers for the Gateway HTTP transport.
// This file contains all governance management functionality including CRUD operations for VKs, Rules, and configs.
package handlers

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/bytedance/sonic"
	"github.com/fasthttp/router"
	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/framework/modelcatalog"
	"github.com/gateway/gateway/framework/rbac"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/gateway/gateway/plugins/governance/complexity"
	"github.com/gateway/gateway/plugins/logging"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

// dbForUpdate adds a PostgreSQL row-level update lock to the query.
func dbForUpdate(db *gorm.DB) *gorm.DB {
	if db.Dialector.Name() != "postgres" {
		return db
	}
	return db.Clauses(clause.Locking{Strength: "UPDATE"})
}

// resolveVKProviderAllowAllKeys decides whether a VK provider config may use any
// provider API key. key_ids=["*"] or omitted/empty key_ids â†’ allow all keys.
// A non-empty concrete key_ids list pins those keys only.
func resolveVKProviderAllowAllKeys(keyIDs schemas.WhiteList) bool {
	return keyIDs.IsEmpty() || keyIDs.IsUnrestricted()
}

// GovernanceManager is the interface for the governance manager
type GovernanceManager interface {
	GetGovernanceData(ctx context.Context) *governance.GovernanceData
	ReloadVirtualKey(ctx context.Context, id string) (*configstoreTables.TableVirtualKey, error)
	RemoveVirtualKey(ctx context.Context, id string) error
	ReloadTeam(ctx context.Context, id string) (*configstoreTables.TableTeam, error)
	RemoveTeam(ctx context.Context, id string) error
	ReloadCustomer(ctx context.Context, id string) (*configstoreTables.TableCustomer, error)
	RemoveCustomer(ctx context.Context, id string) error
	ReloadModelConfig(ctx context.Context, id string) (*configstoreTables.TableModelConfig, error)
	RemoveModelConfig(ctx context.Context, id string) error
	ReloadProvider(ctx context.Context, provider schemas.ModelProvider) (*configstoreTables.TableProvider, error)
	RemoveProvider(ctx context.Context, provider schemas.ModelProvider) error
	ReloadRoutingRule(ctx context.Context, id string) error
	RemoveRoutingRule(ctx context.Context, id string) error
	UpsertPricingOverride(ctx context.Context, override *configstoreTables.TablePricingOverride) error
	DeletePricingOverride(ctx context.Context, id string) error
}

type complexityAnalyzerConfigReloader interface {
	// HTTP server bridge signature: GatewayHTTPServer implements this and adapts
	// to the governance plugin's in-memory ReloadComplexityAnalyzerConfig(config).
	ReloadComplexityAnalyzerConfig(ctx context.Context, config *complexity.AnalyzerConfig) error
}

// GovernanceHandler manages HTTP requests for governance operations
// ScopeNameResolver returns the human-readable name for a non-global model
// config scope target (e.g. a virtual key's Name given its ID). The second
// return value is false when no name could be resolved; the UI then falls
// back to rendering the raw scope_id. Implementations must be safe to call
// concurrently.
type ScopeNameResolver func(ctx context.Context, scopeID string) (string, bool)

// scopeNameResolvers is the package-level registry consulted by
// resolveModelConfigScopeName. OSS seeds it (virtual_key) the first time a
// GovernanceHandler is constructed; downstream builds extend it via
// RegisterScopeNameResolver at startup. Guarded by scopeNameResolversMu.
var (
	scopeNameResolversMu sync.RWMutex
	scopeNameResolvers   = map[string]ScopeNameResolver{}
)

// RegisterScopeNameResolver wires a resolver for a model_config scope value.
// Intended to be called once at process startup, before serving requests
// (e.g. an enterprise build registering a "user" resolver). Overwrites any
// previously registered resolver for the same scope. Safe to call
// concurrently.
func RegisterScopeNameResolver(scope string, fn ScopeNameResolver) {
	if scope == "" || fn == nil {
		return
	}
	scopeNameResolversMu.Lock()
	scopeNameResolvers[scope] = fn
	scopeNameResolversMu.Unlock()
}

func lookupScopeNameResolver(scope string) (ScopeNameResolver, bool) {
	scopeNameResolversMu.RLock()
	defer scopeNameResolversMu.RUnlock()
	fn, ok := scopeNameResolvers[scope]
	return fn, ok
}

type GovernanceHandler struct {
	configStore       configstore.ConfigStore
	governanceManager GovernanceManager
	// logManager sources actual per-model usage (from request logs) for the quota
	// endpoint's model_usage breakdown. Optional: nil when the logging plugin is
	// not enabled, in which case the breakdown is simply omitted.
	logManager      logging.LogManager
	promptLifecycle *PromptLifecycleManager
}

// NewGovernanceHandler creates a new governance handler instance.
// logManager is optional (may be nil); when supplied it powers the quota
// endpoint's per-budget actual per-model usage breakdown.
// Side effect: ensures the default virtual_key scope-name resolver is
// registered against the supplied configStore, so resolveModelConfigScopeName
// can render VK names for OSS-only builds without further wiring.
func NewGovernanceHandler(manager GovernanceManager, configStore configstore.ConfigStore, logManager logging.LogManager) (*GovernanceHandler, error) {
	if manager == nil {
		return nil, fmt.Errorf("governance manager is required")
	}
	if configStore == nil {
		return nil, fmt.Errorf("config store is required")
	}
	RegisterScopeNameResolver(configstoreTables.ModelConfigScopeVirtualKey, func(ctx context.Context, scopeID string) (string, bool) {
		vk, err := configStore.GetVirtualKey(ctx, scopeID)
		if err != nil || vk == nil {
			return "", false
		}
		return vk.Name, true
	})
	return &GovernanceHandler{
		governanceManager: manager,
		configStore:       configStore,
		logManager:        logManager,
		promptLifecycle:   NewPromptLifecycleManager(configStore),
	}, nil
}

// SetPromptCacheReloader attaches the prompt plugin cache reloader so customer/team/BU
// governance mutations refresh prompt permissions immediately.
func (h *GovernanceHandler) SetPromptCacheReloader(reloader PromptCacheReloader) {
	if h != nil && h.promptLifecycle != nil {
		h.promptLifecycle.SetCacheReloader(reloader)
	}
}

// CreateVirtualKeyRequest represents the request body for creating a virtual key
type CreateVirtualKeyRequest struct {
	Name            string `json:"name" validate:"required"`
	Description     string `json:"description,omitempty"`
	ProviderConfigs []struct {
		Provider          string                  `json:"provider" validate:"required"`
		Weight            *float64                `json:"weight,omitempty"`
		AllowedModels     schemas.WhiteList       `json:"allowed_models,omitempty"`     // ["*"] allows all models; empty denies all
		BlacklistedModels schemas.BlackList       `json:"blacklisted_models,omitempty"` // ["*"] blocks all models; empty blocks none
		Budgets           []CreateBudgetRequest   `json:"budgets,omitempty"`            // Multi-budget for provider config
		RateLimit         *CreateRateLimitRequest `json:"rate_limit,omitempty"`         // Provider-level rate limit
		KeyIDs            schemas.WhiteList       `json:"key_ids,omitempty"`            // List of DBKey UUIDs to associate with this provider config
	} `json:"provider_configs,omitempty"` // Empty means no providers allowed (deny-by-default)
	MCPConfigs []struct {
		MCPClientName  string            `json:"mcp_client_name" validate:"required"`
		ToolsToExecute schemas.WhiteList `json:"tools_to_execute,omitempty"`
	} `json:"mcp_configs,omitempty"` // Empty means no MCP clients allowed (deny-by-default)
	TeamIDs         []string                `json:"team_ids,omitempty"`
	CustomerIDs     []string                `json:"customer_ids,omitempty"`
	UserIDs         []string                `json:"user_ids,omitempty"`
	BusinessUnitIDs []string                `json:"business_unit_ids,omitempty"`
	TeamID          *string                 `json:"team_id,omitempty"`     // Legacy single team
	CustomerID      *string                 `json:"customer_id,omitempty"` // Legacy single customer
	Budgets         []CreateBudgetRequest   `json:"budgets,omitempty"`     // Multi-budget: each must have a unique reset_duration
	RateLimit       *CreateRateLimitRequest `json:"rate_limit,omitempty"`
	IsActive        *bool                   `json:"is_active,omitempty"`
	CalendarAligned bool                    `json:"calendar_aligned,omitempty"` // When true, all budgets reset at clean calendar boundaries
	ExpiresAt       *time.Time              `json:"expires_at,omitempty"`       // Optional expiry; nil means never expires
}

// UpdateVirtualKeyRequest represents the request body for updating a virtual key
type UpdateVirtualKeyRequest struct {
	Name            *string `json:"name,omitempty"`
	Description     *string `json:"description,omitempty"`
	ProviderConfigs []struct {
		ID                *uint                   `json:"id,omitempty"` // null for new entries
		Provider          string                  `json:"provider" validate:"required"`
		Weight            *float64                `json:"weight,omitempty"`
		AllowedModels     schemas.WhiteList       `json:"allowed_models,omitempty"`     // ["*"] allows all models; empty denies all
		BlacklistedModels schemas.BlackList       `json:"blacklisted_models,omitempty"` // ["*"] blocks all models; empty blocks none
		Budgets           []CreateBudgetRequest   `json:"budgets,omitempty"`            // Multi-budget for provider config
		RateLimit         *UpdateRateLimitRequest `json:"rate_limit,omitempty"`         // Provider-level rate limit
		KeyIDs            schemas.WhiteList       `json:"key_ids,omitempty"`            // List of DBKey UUIDs to associate with this provider config
	} `json:"provider_configs,omitempty"`
	MCPConfigs []struct {
		ID             *uint             `json:"id,omitempty"` // null for new entries
		MCPClientName  string            `json:"mcp_client_name" validate:"required"`
		ToolsToExecute schemas.WhiteList `json:"tools_to_execute,omitempty"`
	} `json:"mcp_configs,omitempty"`
	TeamIDs          *[]string                    `json:"team_ids,omitempty"`
	CustomerIDs      *[]string                    `json:"customer_ids,omitempty"`
	UserIDs          *[]string                    `json:"user_ids,omitempty"`
	BusinessUnitIDs  *[]string                    `json:"business_unit_ids,omitempty"`
	TeamID           schemas.OptionalJSON[string] `json:"team_id,omitempty"`
	CustomerID       schemas.OptionalJSON[string] `json:"customer_id,omitempty"`
	Budgets          []CreateBudgetRequest        `json:"budgets,omitempty"` // Multi-budget: replaces all VK-level budgets
	RateLimit        *UpdateRateLimitRequest      `json:"rate_limit,omitempty"`
	IsActive         *bool                        `json:"is_active,omitempty"`
	CalendarAligned  *bool                        `json:"calendar_aligned,omitempty"` // When true, all budgets reset at clean calendar boundaries
	ResetBudgetUsage *bool                        `json:"reset_budget_usage,omitempty"`
	ExpiresAt        *string                      `json:"expires_at,omitempty"` // RFC3339 timestamp sets a new expiry, "" clears it, omitted leaves it unchanged
}

// optionalJSONStringHasValue reports whether a presence-aware string contains a non-empty value.
func optionalJSONStringHasValue(value schemas.OptionalJSON[string]) bool {
	return value.Set && !value.Null && value.Value != ""
}

// applyVirtualKeyOwnershipUpdate applies presence-aware team/customer ownership changes.
func uniqueIDs(ids []string) []string {
	if len(ids) == 0 {
		return ids
	}
	out := make([]string, 0, len(ids))
	seen := make(map[string]bool, len(ids))
	for _, id := range ids {
		id = strings.TrimSpace(id)
		if id == "" || seen[id] {
			continue
		}
		seen[id] = true
		out = append(out, id)
	}
	return out
}

func uniqueIDsPtr(ids *[]string) *[]string {
	if ids == nil {
		return nil
	}
	out := uniqueIDs(*ids)
	return &out
}

func applyVirtualKeyOwnershipUpdate(vk *configstoreTables.TableVirtualKey, req *UpdateVirtualKeyRequest) error {
	if req.TeamID.Set {
		if req.TeamID.Null || req.TeamID.Value == "" {
			vk.TeamID = nil
			vk.Team = nil
		} else {
			vk.TeamID = new(req.TeamID.Value)
		}
	}
	if req.CustomerID.Set {
		if req.CustomerID.Null || req.CustomerID.Value == "" {
			vk.CustomerID = nil
			vk.Customer = nil
		} else {
			vk.CustomerID = new(req.CustomerID.Value)
		}
	}
	return nil
}

type BulkRotateVirtualKeysRequest struct {
	IDs []string `json:"ids"`
}

// CreateBudgetRequest represents the request body for creating a budget
type CreateBudgetRequest struct {
	ID            string  `json:"id,omitempty"`
	MaxLimit      float64 `json:"max_limit" validate:"required"`      // Maximum budget in dollars
	ResetDuration string  `json:"reset_duration" validate:"required"` // e.g., "30s", "5m", "1h", "1d", "1w", "1M"
}

// UpdateBudgetRequest represents the request body for updating a budget
type UpdateBudgetRequest struct {
	MaxLimit      *float64 `json:"max_limit,omitempty"`
	ResetDuration *string  `json:"reset_duration,omitempty"`
}

// RoutingTarget represents a single weighted routing target within a rule.
// All fields except Weight are optional; nil means "use the incoming request's value".
// Weights across all targets in a rule must sum to 1 (e.g. 0.7 + 0.3 = 1.0).
type RoutingTarget struct {
	Provider *string `json:"provider,omitempty"` // nil = use incoming provider
	Model    *string `json:"model,omitempty"`    // nil = use incoming model
	KeyID    *string `json:"key_id,omitempty"`   // nil = no key pin
	Weight   float64 `json:"weight"`             // must be > 0; all weights must sum to 1
}

// CreateRoutingRuleRequest represents the request body for creating a routing rule
type CreateRoutingRuleRequest struct {
	Name          string          `json:"name" validate:"required"`
	Description   string          `json:"description,omitempty"`
	Enabled       *bool           `json:"enabled,omitempty"`    // nil = use DB default (true)
	ChainRule     *bool           `json:"chain_rule,omitempty"` // nil = use DB default (false)
	CelExpression string          `json:"cel_expression"`
	Targets       []RoutingTarget `json:"targets"` // Required; weights must sum to 1
	Fallbacks     []string        `json:"fallbacks,omitempty"`
	Scope         string          `json:"scope,omitempty"` // Defaults to "global" if not provided
	ScopeID       *string         `json:"scope_id,omitempty"`
	Query         map[string]any  `json:"query,omitempty"`
	Priority      int             `json:"priority,omitempty"` // Defaults to 0 if not provided
}

// UpdateRoutingRuleRequest represents the request body for updating a routing rule
type UpdateRoutingRuleRequest struct {
	Name          *string         `json:"name,omitempty"`
	Description   *string         `json:"description,omitempty"`
	Enabled       *bool           `json:"enabled,omitempty"`
	ChainRule     *bool           `json:"chain_rule,omitempty"`
	CelExpression *string         `json:"cel_expression,omitempty"`
	Targets       []RoutingTarget `json:"targets,omitempty"` // If provided, replaces all existing targets; weights must sum to 1
	Fallbacks     []string        `json:"fallbacks,omitempty"`
	Query         map[string]any  `json:"query,omitempty"`
	Priority      *int            `json:"priority,omitempty"`
	Scope         *string         `json:"scope,omitempty"`
	ScopeID       *string         `json:"scope_id,omitempty"`
}

// CreateRateLimitRequest represents the request body for creating a rate limit using flexible approach
type CreateRateLimitRequest struct {
	TokenMaxLimit        *int64  `json:"token_max_limit,omitempty"`        // Maximum tokens allowed
	TokenResetDuration   *string `json:"token_reset_duration,omitempty"`   // e.g., "30s", "5m", "1h", "1d", "1w", "1M"
	RequestMaxLimit      *int64  `json:"request_max_limit,omitempty"`      // Maximum requests allowed
	RequestResetDuration *string `json:"request_reset_duration,omitempty"` // e.g., "30s", "5m", "1h", "1d", "1w", "1M"
}

// UpdateRateLimitRequest represents the request body for updating a rate limit using flexible approach
type UpdateRateLimitRequest struct {
	TokenMaxLimit        *int64  `json:"token_max_limit,omitempty"`        // Maximum tokens allowed
	TokenResetDuration   *string `json:"token_reset_duration,omitempty"`   // e.g., "30s", "5m", "1h", "1d", "1w", "1M"
	RequestMaxLimit      *int64  `json:"request_max_limit,omitempty"`      // Maximum requests allowed
	RequestResetDuration *string `json:"request_reset_duration,omitempty"` // e.g., "30s", "5m", "1h", "1d", "1w", "1M"
}

func isBudgetRemovalRequest(req *UpdateBudgetRequest) bool {
	return req != nil && req.MaxLimit == nil && req.ResetDuration == nil
}

// budgetLastReset returns the appropriate LastReset for a new budget.
// When calendarAligned is true it snaps to the start of the current calendar period
// (e.g. midnight on the 1st of the month for "1M"), otherwise it returns time.Now().
func budgetLastReset(calendarAligned bool, resetDuration string) time.Time {
	if calendarAligned {
		return configstoreTables.GetCalendarPeriodStart(resetDuration, time.Now())
	}
	return time.Now()
}

func rateLimitLastReset(calendarAligned bool, resetDuration *string) time.Time {
	if calendarAligned && resetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*resetDuration) {
		return configstoreTables.GetCalendarPeriodStart(*resetDuration, time.Now())
	}
	return time.Now()
}

// budgetUsageResetter is implemented by governance managers that can zero live budget counters.
type budgetUsageResetter interface {
	ResetBudgetUsageInMemory(ctx context.Context, budgetIDs []string) error
}

// calendarUsageSnapper is implemented by governance managers that can zero live counters
// and snap them to the current calendar period.
type calendarUsageSnapper interface {
	SnapBudgetUsageToCalendarInMemory(ctx context.Context, budgetIDs []string) error
	SnapRateLimitUsageToCalendarInMemory(ctx context.Context, rateLimitIDs []string) error
}

// snapLiveUsageToCalendar mirrors a calendar-align snap already written to the database
// onto the live counters. Must run before the owner reload, which keeps live usage.
func (h *GovernanceHandler) snapLiveUsageToCalendar(ctx context.Context, budgetIDs, rateLimitIDs []string) {
	if len(budgetIDs) == 0 && len(rateLimitIDs) == 0 {
		return
	}
	snapper, ok := h.governanceManager.(calendarUsageSnapper)
	if !ok {
		return
	}
	if len(budgetIDs) > 0 {
		if err := snapper.SnapBudgetUsageToCalendarInMemory(ctx, budgetIDs); err != nil {
			logger.Error("failed to snap in-memory budget usage: %v", err)
		}
	}
	if len(rateLimitIDs) > 0 {
		if err := snapper.SnapRateLimitUsageToCalendarInMemory(ctx, rateLimitIDs); err != nil {
			logger.Error("failed to snap in-memory rate limit usage: %v", err)
		}
	}
}

// resetVKBudgetUsageInTx zeros every budget owned by the virtual key (direct rows and the
// VK-scoped model configs that hold its top-level and per-provider budgets).
func resetVKBudgetUsageInTx(tx *gorm.DB, vk *configstoreTables.TableVirtualKey) ([]string, error) {
	mcIDs := tx.Model(&configstoreTables.TableModelConfig{}).Select("id").
		Where("scope = ? AND scope_id = ?", configstoreTables.ModelConfigScopeVirtualKey, vk.ID)
	var budgets []configstoreTables.TableBudget
	if err := tx.Where("virtual_key_id = ? OR model_config_id IN (?)", vk.ID, mcIDs).Find(&budgets).Error; err != nil {
		return nil, err
	}
	ids := make([]string, 0, len(budgets))
	now := time.Now()
	for i := range budgets {
		b := &budgets[i]
		ids = append(ids, b.ID)
		lastReset := now
		if vk.CalendarAligned && configstoreTables.IsCalendarAlignableDuration(b.ResetDuration) {
			lastReset = configstoreTables.GetCalendarPeriodStart(b.ResetDuration, now)
		}
		if err := tx.Session(&gorm.Session{SkipHooks: true}).Model(&configstoreTables.TableBudget{}).Where("id = ?", b.ID).
			Updates(map[string]any{"current_usage": 0, "last_reset": lastReset}).Error; err != nil {
			return nil, err
		}
	}
	return ids, nil
}

func resetBudgetUsageIfRequested(budget *configstoreTables.TableBudget, reset bool, calendarAligned bool) {
	if !reset {
		return
	}
	budget.CurrentUsage = 0
	budget.LastReset = budgetLastReset(calendarAligned, budget.ResetDuration)
}

func compareBudgetRequestDurations(left, right CreateBudgetRequest) bool {
	leftDuration, leftErr := configstoreTables.ParseDuration(left.ResetDuration)
	rightDuration, rightErr := configstoreTables.ParseDuration(right.ResetDuration)
	if leftErr == nil && rightErr == nil && leftDuration != rightDuration {
		return leftDuration < rightDuration
	}
	return left.ResetDuration < right.ResetDuration
}

func inheritUsageFromClosestShorterBudget(budget *configstoreTables.TableBudget, existing []configstoreTables.TableBudget, reset bool) {
	if reset {
		return
	}
	targetDuration, err := configstoreTables.ParseDuration(budget.ResetDuration)
	if err != nil {
		return
	}

	var closest *configstoreTables.TableBudget
	var closestDuration time.Duration
	for i := range existing {
		candidate := &existing[i]
		candidateDuration, err := configstoreTables.ParseDuration(candidate.ResetDuration)
		if err != nil || candidateDuration >= targetDuration {
			continue
		}
		if closest == nil || candidateDuration > closestDuration {
			closest = candidate
			closestDuration = candidateDuration
		}
	}
	if closest == nil {
		return
	}
	budget.CurrentUsage = closest.CurrentUsage
}

// buildBudgetLookup builds ID- and duration-keyed maps of existing budgets for
// the reconciliation pass. Rows whose ID is explicitly claimed by an
// ID-specified entry in requests are omitted from byDuration so a
// duration-only entry that sorts earlier cannot steal the row reserved for an
// ID-based rename (e.g. payload [{new 1d}, {ID:Xâ†’1w}] against existing
// {ID:X, "1d"}).
func buildBudgetLookup(existing []configstoreTables.TableBudget, requests []CreateBudgetRequest) (map[string]configstoreTables.TableBudget, map[string]configstoreTables.TableBudget) {
	claimedIDs := make(map[string]struct{}, len(requests))
	for _, r := range requests {
		if r.ID != "" {
			claimedIDs[r.ID] = struct{}{}
		}
	}
	byID := make(map[string]configstoreTables.TableBudget, len(existing))
	byDuration := make(map[string]configstoreTables.TableBudget, len(existing))
	for _, budget := range existing {
		if budget.ID != "" {
			byID[budget.ID] = budget
		}
		if _, claimed := claimedIDs[budget.ID]; claimed {
			continue
		}
		byDuration[budget.ResetDuration] = budget
	}
	return byID, byDuration
}

func findExistingBudget(request CreateBudgetRequest, byID map[string]configstoreTables.TableBudget, byDuration map[string]configstoreTables.TableBudget) (configstoreTables.TableBudget, bool, error) {
	if request.ID != "" {
		existing, found := byID[request.ID]
		if !found {
			return configstoreTables.TableBudget{}, false, &badRequestError{err: fmt.Errorf("budget %s does not belong to this entity", request.ID)}
		}
		// Consume the matched row from both maps so a later iteration cannot
		// reuse it (e.g. renaming an existing budget by ID while the same
		// payload adds a new budget with the old duration).
		delete(byID, existing.ID)
		delete(byDuration, existing.ResetDuration)
		return existing, true, nil
	}
	existing, found := byDuration[request.ResetDuration]
	if found {
		delete(byID, existing.ID)
		delete(byDuration, existing.ResetDuration)
	}
	return existing, found, nil
}

// coerceLegacyBudget converts a single UpdateBudgetRequest into a *[]CreateBudgetRequest
// so it can be handled uniformly via reconcileModelConfigBudgets. Returns nil when the
// request carries no actionable change (e.g. only one field set but no existing budget to
// merge with, leaving the budget list unchanged).
func coerceLegacyBudget(req *UpdateBudgetRequest, existing *configstoreTables.TableBudget) *[]CreateBudgetRequest {
	if isBudgetRemovalRequest(req) {
		empty := []CreateBudgetRequest{}
		return &empty
	}
	b := CreateBudgetRequest{}
	if existing != nil {
		b.ID = existing.ID
		b.MaxLimit = existing.MaxLimit
		b.ResetDuration = existing.ResetDuration
	}
	if req.MaxLimit != nil {
		b.MaxLimit = *req.MaxLimit
	}
	if req.ResetDuration != nil {
		b.ResetDuration = *req.ResetDuration
	}
	if b.MaxLimit == 0 || b.ResetDuration == "" {
		return nil
	}
	result := []CreateBudgetRequest{b}
	return &result
}

func isRateLimitRemovalRequest(req *UpdateRateLimitRequest) bool {
	return req != nil && req.TokenMaxLimit == nil && req.RequestMaxLimit == nil &&
		req.TokenResetDuration == nil && req.RequestResetDuration == nil
}

// reconcileModelConfigBudgets upserts the desired set of budgets owned by a model config
// (via TableBudget.ModelConfigID), preserving usage on matched rows and deleting removed
// ones. It mutates mc.Budgets to the reconciled set. The model config row must already
// exist (callers create it first). Mirrors the VK/team multi-budget reconciliation.
func (h *GovernanceHandler) reconcileModelConfigBudgets(ctx context.Context, tx *gorm.DB, mc *configstoreTables.TableModelConfig, requests []CreateBudgetRequest) error {
	seenDurations := make(map[string]bool, len(requests))
	for _, b := range requests {
		if b.MaxLimit < 0 {
			return &badRequestError{err: fmt.Errorf("budget max_limit cannot be negative: %.2f", b.MaxLimit)}
		}
		if _, err := configstoreTables.ParseDuration(b.ResetDuration); err != nil {
			return &badRequestError{err: fmt.Errorf("invalid reset duration format: %s", b.ResetDuration)}
		}
		if seenDurations[b.ResetDuration] {
			return &badRequestError{err: fmt.Errorf("duplicate reset_duration in budgets: %s", b.ResetDuration)}
		}
		seenDurations[b.ResetDuration] = true
	}

	existingByID, existingByDuration := buildBudgetLookup(mc.Budgets, requests)
	var reconciled []configstoreTables.TableBudget
	matchedIDs := make(map[string]bool)
	for _, b := range requests {
		existing, found, err := findExistingBudget(b, existingByID, existingByDuration)
		if err != nil {
			return err
		}
		if found {
			existing.MaxLimit = b.MaxLimit
			existing.ResetDuration = b.ResetDuration
			if err := validateBudget(&existing); err != nil {
				return err
			}
			if err := h.configStore.UpdateBudget(ctx, &existing, tx); err != nil {
				return err
			}
			reconciled = append(reconciled, existing)
			matchedIDs[existing.ID] = true
		} else {
			budget := configstoreTables.TableBudget{
				ID:            uuid.NewString(),
				MaxLimit:      b.MaxLimit,
				ResetDuration: b.ResetDuration,
				LastReset:     budgetLastReset(mc.CalendarAligned, b.ResetDuration),
				CurrentUsage:  0,
				ModelConfigID: &mc.ID,
			}
			inheritUsageFromClosestShorterBudget(&budget, mc.Budgets, false)
			if err := validateBudget(&budget); err != nil {
				return err
			}
			if err := h.configStore.CreateBudget(ctx, &budget, tx); err != nil {
				return err
			}
			reconciled = append(reconciled, budget)
		}
	}
	// Delete budgets no longer present.
	for _, existing := range mc.Budgets {
		if !matchedIDs[existing.ID] {
			if err := h.configStore.DeleteBudget(ctx, existing.ID, tx); err != nil {
				return fmt.Errorf("failed to delete removed model config budget: %w", err)
			}
		}
	}
	mc.Budgets = reconciled
	return nil
}

// reconcileCustomerBudgets upserts the desired set of budgets owned by a customer
// (via TableBudget.CustomerID), preserving usage on matched rows and deleting removed ones.
// It mutates customer.Budgets to the reconciled set. Mirrors reconcileModelConfigBudgets.
func (h *GovernanceHandler) reconcileCustomerBudgets(ctx context.Context, tx *gorm.DB, customer *configstoreTables.TableCustomer, requests []CreateBudgetRequest) error {
	seenDurations := make(map[string]bool, len(requests))
	for _, b := range requests {
		if b.MaxLimit < 0 {
			return &badRequestError{err: fmt.Errorf("budget max_limit cannot be negative: %.2f", b.MaxLimit)}
		}
		if _, err := configstoreTables.ParseDuration(b.ResetDuration); err != nil {
			return &badRequestError{err: fmt.Errorf("invalid reset duration format: %s", b.ResetDuration)}
		}
		if seenDurations[b.ResetDuration] {
			return &badRequestError{err: fmt.Errorf("duplicate reset_duration in budgets: %s", b.ResetDuration)}
		}
		seenDurations[b.ResetDuration] = true
	}

	existingByID, existingByDuration := buildBudgetLookup(customer.Budgets, requests)
	var reconciled []configstoreTables.TableBudget
	matchedIDs := make(map[string]bool)
	for _, b := range requests {
		existing, found, err := findExistingBudget(b, existingByID, existingByDuration)
		if err != nil {
			return err
		}
		if found {
			existing.MaxLimit = b.MaxLimit
			existing.ResetDuration = b.ResetDuration
			if err := validateBudget(&existing); err != nil {
				return err
			}
			if err := h.configStore.UpdateBudget(ctx, &existing, tx); err != nil {
				return err
			}
			reconciled = append(reconciled, existing)
			matchedIDs[existing.ID] = true
		} else {
			cid := customer.ID
			budget := configstoreTables.TableBudget{
				ID:            uuid.NewString(),
				MaxLimit:      b.MaxLimit,
				ResetDuration: b.ResetDuration,
				LastReset:     budgetLastReset(customer.CalendarAligned, b.ResetDuration),
				CurrentUsage:  0,
				CustomerID:    &cid,
			}
			inheritUsageFromClosestShorterBudget(&budget, customer.Budgets, false)
			if err := validateBudget(&budget); err != nil {
				return err
			}
			if err := h.configStore.CreateBudget(ctx, &budget, tx); err != nil {
				return err
			}
			reconciled = append(reconciled, budget)
		}
	}
	for _, existing := range customer.Budgets {
		if !matchedIDs[existing.ID] {
			if err := h.configStore.DeleteBudget(ctx, existing.ID, tx); err != nil {
				return fmt.Errorf("failed to delete removed customer budget: %w", err)
			}
		}
	}
	customer.Budgets = reconciled
	return nil
}

// vkModelConfigDesired is the desired governance state for one VK-scoped model config tier
// (provider=nil for the VK top-level, or a specific provider). The *Provided flags distinguish
// "leave unchanged" (false, used by partial VK updates) from "set to the given value" (true).
// The rateLimit carries only the limit/duration fields (no ID/usage).
type vkModelConfigDesired struct {
	provider          *string
	budgetsProvided   bool
	budgets           []CreateBudgetRequest
	rateLimitProvided bool
	rateLimitRemove   bool
	rateLimit         *configstoreTables.TableRateLimit
}

// syncVKGovernanceToModelConfigs folds a virtual key's governance (top-level + per-provider
// budgets/rate-limits) into VK-scoped model configs, the single source of truth. It reconciles
// the top-level and per-provider configs and removes configs for providers no longer configured.
// Must run inside the VK create/update transaction. reconcileProviders controls per-provider
// handling: true treats perProvider as the full desired set (reconciling and removing absent
// providers); false leaves all per-provider configs untouched (for a partial VK update that
// omits provider_configs).
func (h *GovernanceHandler) syncVKGovernanceToModelConfigs(ctx context.Context, tx *gorm.DB, vk *configstoreTables.TableVirtualKey, top vkModelConfigDesired, perProvider []vkModelConfigDesired, reconcileProviders bool) error {
	if err := h.reconcileVKModelConfig(ctx, tx, vk, top); err != nil {
		return err
	}
	if !reconcileProviders {
		return nil
	}
	keep := make(map[string]bool, len(perProvider))
	for _, pg := range perProvider {
		if pg.provider == nil {
			continue
		}
		keep[*pg.provider] = true
		if err := h.reconcileVKModelConfig(ctx, tx, vk, pg); err != nil {
			return err
		}
	}
	// Delete VK-scoped provider model configs whose provider is no longer configured.
	var existing []configstoreTables.TableModelConfig
	if err := tx.Preload("Budgets").
		Where("scope = ? AND scope_id = ? AND model_name = ? AND provider IS NOT NULL",
			configstoreTables.ModelConfigScopeVirtualKey, vk.ID, configstoreTables.ModelConfigAllModels).
		Find(&existing).Error; err != nil {
		return err
	}
	for i := range existing {
		mc := &existing[i]
		if mc.Provider != nil && !keep[*mc.Provider] {
			if err := h.deleteVKModelConfig(ctx, tx, mc); err != nil {
				return err
			}
		}
	}
	return nil
}

// reconcileVKModelConfig reconciles a single VK-scoped model config to the desired state.
func (h *GovernanceHandler) reconcileVKModelConfig(ctx context.Context, tx *gorm.DB, vk *configstoreTables.TableVirtualKey, d vkModelConfigDesired) error {
	q := tx.Preload("Budgets").Where("scope = ? AND scope_id = ? AND model_name = ?",
		configstoreTables.ModelConfigScopeVirtualKey, vk.ID, configstoreTables.ModelConfigAllModels)
	if d.provider == nil {
		q = q.Where("provider IS NULL")
	} else {
		q = q.Where("provider = ?", *d.provider)
	}
	var existingList []configstoreTables.TableModelConfig
	if err := q.Limit(1).Find(&existingList).Error; err != nil {
		return err
	}
	isNew := len(existingList) == 0

	var mc configstoreTables.TableModelConfig
	if isNew {
		mc = configstoreTables.TableModelConfig{
			ID:              uuid.NewString(),
			ModelName:       configstoreTables.ModelConfigAllModels,
			Provider:        d.provider,
			Scope:           configstoreTables.ModelConfigScopeVirtualKey,
			ScopeID:         &vk.ID,
			CalendarAligned: vk.CalendarAligned,
			CreatedAt:       time.Now(),
			UpdatedAt:       time.Now(),
		}
	} else {
		mc = existingList[0]
		mc.CalendarAligned = vk.CalendarAligned // keep in sync with the owning VK
	}

	// Rate limit (mc references it via RateLimitID, so resolve before persisting the mc).
	var rateLimitIDToDelete string
	if d.rateLimitProvided {
		switch {
		case d.rateLimitRemove:
			if mc.RateLimitID != nil {
				rateLimitIDToDelete = *mc.RateLimitID
				mc.RateLimitID = nil
				mc.RateLimit = nil
			}
		case mc.RateLimitID != nil:
			rl := configstoreTables.TableRateLimit{}
			if err := tx.First(&rl, "id = ?", *mc.RateLimitID).Error; err != nil {
				return err
			}
			rl.TokenMaxLimit = d.rateLimit.TokenMaxLimit
			rl.TokenResetDuration = d.rateLimit.TokenResetDuration
			rl.RequestMaxLimit = d.rateLimit.RequestMaxLimit
			rl.RequestResetDuration = d.rateLimit.RequestResetDuration
			if err := validateRateLimit(&rl); err != nil {
				return err
			}
			if err := h.configStore.UpdateRateLimit(ctx, &rl, tx); err != nil {
				return err
			}
			mc.RateLimit = &rl
		default:
			rl := configstoreTables.TableRateLimit{
				ID:                   uuid.NewString(),
				TokenMaxLimit:        d.rateLimit.TokenMaxLimit,
				TokenResetDuration:   d.rateLimit.TokenResetDuration,
				RequestMaxLimit:      d.rateLimit.RequestMaxLimit,
				RequestResetDuration: d.rateLimit.RequestResetDuration,
				TokenLastReset:       rateLimitLastReset(vk.CalendarAligned, d.rateLimit.TokenResetDuration),
				RequestLastReset:     rateLimitLastReset(vk.CalendarAligned, d.rateLimit.RequestResetDuration),
			}
			if err := validateRateLimit(&rl); err != nil {
				return err
			}
			if err := h.configStore.CreateRateLimit(ctx, &rl, tx); err != nil {
				return err
			}
			mc.RateLimitID = &rl.ID
			mc.RateLimit = &rl
		}
	}

	// Resulting budget count: the desired set if provided, else the existing set.
	finalBudgetCount := len(mc.Budgets)
	if d.budgetsProvided {
		finalBudgetCount = len(d.budgets)
	}
	hasGovernance := mc.RateLimitID != nil || finalBudgetCount > 0

	if !hasGovernance {
		// No governance left â†’ drop the model config (and its budgets) if it existed.
		if !isNew {
			for i := range mc.Budgets {
				if err := h.configStore.DeleteBudget(ctx, mc.Budgets[i].ID, tx); err != nil {
					return err
				}
			}
			if err := tx.Delete(&configstoreTables.TableModelConfig{}, "id = ?", mc.ID).Error; err != nil {
				return err
			}
		}
		if rateLimitIDToDelete != "" {
			if err := tx.Delete(&configstoreTables.TableRateLimit{}, "id = ?", rateLimitIDToDelete).Error; err != nil {
				return err
			}
		}
		return nil
	}

	// Persist the mc (create or update) before touching budgets, which FK to it.
	if isNew {
		if err := h.configStore.CreateModelConfig(ctx, &mc, tx); err != nil {
			return err
		}
	} else {
		mc.UpdatedAt = time.Now()
		if err := h.configStore.UpdateModelConfig(ctx, &mc, tx); err != nil {
			return err
		}
	}

	if d.budgetsProvided {
		if err := h.reconcileModelConfigBudgets(ctx, tx, &mc, d.budgets); err != nil {
			return err
		}
	}

	if rateLimitIDToDelete != "" {
		if err := tx.Delete(&configstoreTables.TableRateLimit{}, "id = ?", rateLimitIDToDelete).Error; err != nil {
			return err
		}
	}
	return nil
}

// deleteVKModelConfig removes a VK-scoped model config and its owned
// budgets/rate-limit (used when a provider config is removed from the VK).
func (h *GovernanceHandler) deleteVKModelConfig(ctx context.Context, tx *gorm.DB, mc *configstoreTables.TableModelConfig) error {
	for i := range mc.Budgets {
		if err := h.configStore.DeleteBudget(ctx, mc.Budgets[i].ID, tx); err != nil {
			return err
		}
	}
	rlID := mc.RateLimitID
	if err := tx.Delete(&configstoreTables.TableModelConfig{}, "id = ?", mc.ID).Error; err != nil {
		return err
	}
	if rlID != nil {
		if err := tx.Delete(&configstoreTables.TableRateLimit{}, "id = ?", *rlID).Error; err != nil {
			return err
		}
	}
	return nil
}

// rateLimitFromRequestFields builds a transient TableRateLimit (limit/duration fields only)
// for the VK governance sync, from the shared rate-limit request field shape.
func rateLimitFromRequestFields(tokenMax *int64, tokenDur *string, reqMax *int64, reqDur *string) *configstoreTables.TableRateLimit {
	return &configstoreTables.TableRateLimit{
		TokenMaxLimit:        tokenMax,
		TokenResetDuration:   tokenDur,
		RequestMaxLimit:      reqMax,
		RequestResetDuration: reqDur,
	}
}

// vkModelConfigIndexKey builds a lookup key for a VK-scoped model config by scope target + provider.
func vkModelConfigIndexKey(scopeID string, provider *string) string {
	if provider == nil {
		return scopeID + "|"
	}
	return scopeID + "|" + *provider
}

// applyVKGovernanceFromModelConfigs repopulates a VK's (and each provider config's) budgets and
// rate-limit from the VK-scoped model configs that own them â€” for serialization only (so the VK
// sheet still renders the governance it edits). byKey is keyed by vkModelConfigIndexKey.
// The reverse of syncVKGovernanceToModelConfigs.
func applyVKGovernanceFromModelConfigs(vk *configstoreTables.TableVirtualKey, byKey map[string]*configstoreTables.TableModelConfig) {
	if mc := byKey[vkModelConfigIndexKey(vk.ID, nil)]; mc != nil {
		if len(mc.Budgets) > 0 || len(vk.Budgets) == 0 {
			vk.Budgets = mc.Budgets
		}
		if mc.RateLimit != nil || vk.RateLimitID == nil {
			vk.RateLimit = mc.RateLimit
			vk.RateLimitID = mc.RateLimitID
		}
	}
	for i := range vk.ProviderConfigs {
		pc := &vk.ProviderConfigs[i]
		if mc := byKey[vkModelConfigIndexKey(vk.ID, &pc.Provider)]; mc != nil {
			if len(mc.Budgets) > 0 || len(pc.Budgets) == 0 {
				pc.Budgets = mc.Budgets
			}
			if mc.RateLimit != nil || pc.RateLimitID == nil {
				pc.RateLimit = mc.RateLimit
				pc.RateLimitID = mc.RateLimitID
			}
		}
	}
}

func cloneAndOverlayBudgets(budgets []configstoreTables.TableBudget, liveBudgets map[string]*configstoreTables.TableBudget) []configstoreTables.TableBudget {
	if len(budgets) == 0 || len(liveBudgets) == 0 {
		return budgets
	}
	out := make([]configstoreTables.TableBudget, len(budgets))
	copy(out, budgets)
	for i := range out {
		if live, ok := liveBudgets[out[i].ID]; ok && live != nil {
			out[i].CurrentUsage = live.CurrentUsage
			out[i].LastReset = live.LastReset
		}
	}
	return out
}

func cloneAndOverlayRateLimit(rl *configstoreTables.TableRateLimit, liveRLs map[string]*configstoreTables.TableRateLimit) *configstoreTables.TableRateLimit {
	if rl == nil || len(liveRLs) == 0 {
		return rl
	}
	live, ok := liveRLs[rl.ID]
	if !ok || live == nil {
		return rl
	}
	cp := *rl
	cp.TokenCurrentUsage = live.TokenCurrentUsage
	cp.TokenLastReset = live.TokenLastReset
	cp.RequestCurrentUsage = live.RequestCurrentUsage
	cp.RequestLastReset = live.RequestLastReset
	return &cp
}

func (h *GovernanceHandler) overlayLiveVKGovernance(vk *configstoreTables.TableVirtualKey, data *governance.GovernanceData) {
	if vk == nil || data == nil {
		return
	}
	vk.Budgets = cloneAndOverlayBudgets(vk.Budgets, data.Budgets)
	vk.RateLimit = cloneAndOverlayRateLimit(vk.RateLimit, data.RateLimits)
	if len(vk.ProviderConfigs) > 0 {
		pcs := make([]configstoreTables.TableVirtualKeyProviderConfig, len(vk.ProviderConfigs))
		copy(pcs, vk.ProviderConfigs)
		for i := range pcs {
			pcs[i].Budgets = cloneAndOverlayBudgets(pcs[i].Budgets, data.Budgets)
			pcs[i].RateLimit = cloneAndOverlayRateLimit(pcs[i].RateLimit, data.RateLimits)
		}
		vk.ProviderConfigs = pcs
	}
	if vk.Team != nil {
		t := *vk.Team
		t.Budgets = cloneAndOverlayBudgets(t.Budgets, data.Budgets)
		t.RateLimit = cloneAndOverlayRateLimit(t.RateLimit, data.RateLimits)
		vk.Team = &t
	}
	if len(vk.Teams) > 0 {
		teams := make([]configstoreTables.TableTeam, len(vk.Teams))
		copy(teams, vk.Teams)
		for i := range teams {
			teams[i].Budgets = cloneAndOverlayBudgets(teams[i].Budgets, data.Budgets)
			teams[i].RateLimit = cloneAndOverlayRateLimit(teams[i].RateLimit, data.RateLimits)
		}
		vk.Teams = teams
	}
	if vk.Customer != nil {
		c := *vk.Customer
		c.Budgets = cloneAndOverlayBudgets(c.Budgets, data.Budgets)
		c.RateLimit = cloneAndOverlayRateLimit(c.RateLimit, data.RateLimits)
		vk.Customer = &c
	}
	if len(vk.Customers) > 0 {
		custs := make([]configstoreTables.TableCustomer, len(vk.Customers))
		copy(custs, vk.Customers)
		for i := range custs {
			custs[i].Budgets = cloneAndOverlayBudgets(custs[i].Budgets, data.Budgets)
			custs[i].RateLimit = cloneAndOverlayRateLimit(custs[i].RateLimit, data.RateLimits)
		}
		vk.Customers = custs
	}
	if len(vk.BusinessUnits) > 0 {
		bus := make([]configstoreTables.TableBusinessUnit, len(vk.BusinessUnits))
		copy(bus, vk.BusinessUnits)
		for i := range bus {
			if liveB, ok := data.Budgets["bu_"+bus[i].ID]; ok && liveB != nil {
				copied := make(map[string]any, len(bus[i].ParsedBudget)+2)
				for k, v := range bus[i].ParsedBudget {
					copied[k] = v
				}
				copied["current_usage"] = liveB.CurrentUsage
				if !liveB.LastReset.IsZero() {
					copied["last_reset"] = liveB.LastReset.UTC().Format(time.RFC3339Nano)
				}
				bus[i].ParsedBudget = copied
			}
			if liveRL, ok := data.RateLimits["bu_rl_"+bus[i].ID]; ok && liveRL != nil {
				copied := make(map[string]any, len(bus[i].ParsedRateLimit)+4)
				for k, v := range bus[i].ParsedRateLimit {
					copied[k] = v
				}
				copied["token_current_usage"] = liveRL.TokenCurrentUsage
				copied["request_current_usage"] = liveRL.RequestCurrentUsage
				if !liveRL.TokenLastReset.IsZero() {
					copied["token_last_reset"] = liveRL.TokenLastReset.UTC().Format(time.RFC3339Nano)
				}
				if !liveRL.RequestLastReset.IsZero() {
					copied["request_last_reset"] = liveRL.RequestLastReset.UTC().Format(time.RFC3339Nano)
				}
				bus[i].ParsedRateLimit = copied
			}
		}
		vk.BusinessUnits = bus
	}
}

// hydrateVKGovernance reverse-maps a single VK's governance from its VK-scoped model configs.
func (h *GovernanceHandler) hydrateVKGovernance(ctx context.Context, vk *configstoreTables.TableVirtualKey) {
	if vk == nil {
		return
	}
	byKey := make(map[string]*configstoreTables.TableModelConfig)
	add := func(provider *string) {
		mc, err := h.configStore.GetModelConfig(ctx, configstoreTables.ModelConfigScopeVirtualKey, &vk.ID, configstoreTables.ModelConfigAllModels, provider)
		if err != nil {
			if !errors.Is(err, configstore.ErrNotFound) {
				logger.Error("failed to get model config for VK governance hydration: %v", err)
			}
			return
		}
		if mc != nil {
			byKey[vkModelConfigIndexKey(vk.ID, provider)] = mc
		}
	}
	add(nil)
	for i := range vk.ProviderConfigs {
		prov := vk.ProviderConfigs[i].Provider
		add(&prov)
	}
	applyVKGovernanceFromModelConfigs(vk, byKey)
	if h.governanceManager != nil {
		if data := h.governanceManager.GetGovernanceData(ctx); data != nil {
			h.overlayLiveVKGovernance(vk, data)
		}
	}
	populateVKEntityIDs(vk)
}

// validateVKEntityAssignment verifies that referenced customer and team IDs exist.
// Shared teams and multi-customer teams are supported so that teams can serve multiple clients.
func (h *GovernanceHandler) validateVKEntityAssignment(ctx context.Context, teamIDs, customerIDs []string) error {
	for _, id := range customerIDs {
		if _, err := h.configStore.GetCustomer(ctx, id); err != nil {
			if errors.Is(err, configstore.ErrNotFound) {
				return &badRequestError{err: fmt.Errorf("customer %s not found", id)}
			}
			return err
		}
	}
	for _, id := range teamIDs {
		if _, err := h.configStore.GetTeam(ctx, id); err != nil {
			if errors.Is(err, configstore.ErrNotFound) {
				return &badRequestError{err: fmt.Errorf("team %s not found", id)}
			}
			return err
		}
	}
	return nil
}

// sendEntityAssignmentError writes the HTTP error for a validateVKEntityAssignment failure.
func sendEntityAssignmentError(ctx *fasthttp.RequestCtx, err error) {
	var badReqErr *badRequestError
	if errors.As(err, &badReqErr) {
		SendError(ctx, 400, err.Error())
		return
	}
	SendError(ctx, 500, fmt.Sprintf("Failed to validate team/customer assignment: %v", err))
}

func (h *GovernanceHandler) validateBusinessUnitIDs(ctx context.Context, ids []string) error {
	if len(ids) == 0 || h.configStore == nil {
		return nil
	}
	ws, ok := configstore.AsWorkspaceStore(h.configStore)
	if !ok || ws == nil {
		return fmt.Errorf("business units are not available")
	}
	for _, id := range ids {
		if _, err := ws.GetBusinessUnit(ctx, id); err != nil {
			if errors.Is(err, configstore.ErrNotFound) {
				return fmt.Errorf("business unit not found")
			}
			return fmt.Errorf("failed to load business unit")
		}
	}
	return nil
}

// populateVKEntityIDs populates TeamIDs, CustomerIDs, and UserIDs slices from relations
func populateVKEntityIDs(vk *configstoreTables.TableVirtualKey) {
	if vk == nil {
		return
	}
	if len(vk.Teams) > 0 {
		vk.TeamIDs = make([]string, len(vk.Teams))
		for i, t := range vk.Teams {
			vk.TeamIDs[i] = t.ID
		}
	} else if vk.TeamID != nil && *vk.TeamID != "" {
		vk.TeamIDs = []string{*vk.TeamID}
	} else {
		vk.TeamIDs = []string{}
	}

	if len(vk.Customers) > 0 {
		vk.CustomerIDs = make([]string, len(vk.Customers))
		for i, c := range vk.Customers {
			vk.CustomerIDs[i] = c.ID
		}
	} else if vk.CustomerID != nil && *vk.CustomerID != "" {
		vk.CustomerIDs = []string{*vk.CustomerID}
	} else {
		vk.CustomerIDs = []string{}
	}

	if len(vk.Users) > 0 {
		vk.UserIDs = make([]string, len(vk.Users))
		for i, u := range vk.Users {
			vk.UserIDs[i] = u.UserID
		}
	} else {
		vk.UserIDs = []string{}
	}

	if len(vk.BusinessUnits) > 0 {
		vk.BusinessUnitIDs = make([]string, len(vk.BusinessUnits))
		for i, unit := range vk.BusinessUnits {
			vk.BusinessUnitIDs[i] = unit.ID
		}
	} else {
		vk.BusinessUnitIDs = []string{}
	}
}

// buildVKModelConfigIndex builds a lookup map of VK-scoped model configs keyed by
// vkModelConfigIndexKey, from a slice of model-config pointers.
func buildVKModelConfigIndex(mcs []*configstoreTables.TableModelConfig) map[string]*configstoreTables.TableModelConfig {
	byKey := make(map[string]*configstoreTables.TableModelConfig)
	for _, mc := range mcs {
		if mc != nil && mc.Scope == configstoreTables.ModelConfigScopeVirtualKey && mc.ModelName == configstoreTables.ModelConfigAllModels && mc.ScopeID != nil {
			byKey[vkModelConfigIndexKey(*mc.ScopeID, mc.Provider)] = mc
		}
	}
	return byKey
}

// hydrateVKListGovernance reverse-maps governance for a list of VKs using a single bulk load
// of all VK-scoped model configs (avoids per-VK/per-provider queries).
func (h *GovernanceHandler) hydrateVKListGovernance(ctx context.Context, vks []configstoreTables.TableVirtualKey) {
	if len(vks) == 0 {
		return
	}
	allMCs, err := h.configStore.GetModelConfigs(ctx)
	if err != nil {
		logger.Error("failed to load model configs for VK governance hydration: %v", err)
		return
	}
	byKey := make(map[string]*configstoreTables.TableModelConfig)
	for i := range allMCs {
		mc := &allMCs[i]
		if mc.Scope == configstoreTables.ModelConfigScopeVirtualKey && mc.ModelName == configstoreTables.ModelConfigAllModels && mc.ScopeID != nil {
			byKey[vkModelConfigIndexKey(*mc.ScopeID, mc.Provider)] = mc
		}
	}
	var liveData *governance.GovernanceData
	if h.governanceManager != nil {
		liveData = h.governanceManager.GetGovernanceData(ctx)
	}
	for i := range vks {
		applyVKGovernanceFromModelConfigs(&vks[i], byKey)
		h.overlayLiveVKGovernance(&vks[i], liveData)
		populateVKEntityIDs(&vks[i])
	}
}

func collectProviderConfigDeleteIDs(
	config configstoreTables.TableVirtualKeyProviderConfig,
	budgetIDs []string,
	rateLimitIDs []string,
) ([]string, []string) {
	for _, b := range config.Budgets {
		budgetIDs = append(budgetIDs, b.ID)
	}
	if config.RateLimitID != nil {
		rateLimitIDs = append(rateLimitIDs, *config.RateLimitID)
	}
	return budgetIDs, rateLimitIDs
}

// CreateTeamRequest represents the request body for creating a team
type CreateTeamRequest struct {
	Name            string                  `json:"name" validate:"required"`
	CustomerID      *string                 `json:"customer_id,omitempty"`      // Team can belong to a customer
	BusinessUnitID  *string                 `json:"business_unit_id,omitempty"` // Team can belong to a business unit
	Budgets         []CreateBudgetRequest   `json:"budgets,omitempty"`          // Multi-budget: each must have a unique reset_duration
	RateLimit       *CreateRateLimitRequest `json:"rate_limit,omitempty"`       // Team can have its own rate limit
	CalendarAligned bool                    `json:"calendar_aligned,omitempty"` // Team-wide: snap all team budgets and rate-limit resets to calendar boundaries
}

// UpdateTeamRequest represents the request body for updating a team
type UpdateTeamRequest struct {
	Name            *string                 `json:"name,omitempty"`
	CustomerID      *string                 `json:"customer_id,omitempty"`
	BusinessUnitID  *string                 `json:"business_unit_id,omitempty"`
	Budgets         []CreateBudgetRequest   `json:"budgets,omitempty"` // Multi-budget: replaces all team budgets
	RateLimit       *UpdateRateLimitRequest `json:"rate_limit,omitempty"`
	CalendarAligned *bool                   `json:"calendar_aligned,omitempty"` // Team-wide setting; nil means "leave unchanged"
}

// CreateCustomerRequest represents the request body for creating a customer
type CreateCustomerRequest struct {
	Name            string                  `json:"name" validate:"required"`
	Budgets         []CreateBudgetRequest   `json:"budgets,omitempty"` // Multi-budget: each must have a unique reset_duration
	Budget          *CreateBudgetRequest    `json:"budget,omitempty"`  // Deprecated: use budgets
	RateLimit       *CreateRateLimitRequest `json:"rate_limit,omitempty"`
	CalendarAligned bool                    `json:"calendar_aligned,omitempty"`
}

// UpdateCustomerRequest represents the request body for updating a customer
type UpdateCustomerRequest struct {
	Name            *string                 `json:"name,omitempty"`
	Budgets         *[]CreateBudgetRequest  `json:"budgets,omitempty"` // nil=no change, []=remove all
	Budget          *UpdateBudgetRequest    `json:"budget,omitempty"`  // Deprecated: use budgets
	RateLimit       *UpdateRateLimitRequest `json:"rate_limit,omitempty"`
	CalendarAligned *bool                   `json:"calendar_aligned,omitempty"`
}

// CreateModelConfigRequest represents the request body for creating a model config
type CreateModelConfigRequest struct {
	ModelName string                  `json:"model_name" validate:"required"`
	Provider  *string                 `json:"provider,omitempty"` // Optional provider, nil means all providers
	Scope     string                  `json:"scope,omitempty"`    // Defaults to "global" if not provided
	ScopeID   *string                 `json:"scope_id,omitempty"` // Required for non-global scopes (e.g. the virtual key ID)
	Budgets   []CreateBudgetRequest   `json:"budgets,omitempty"`  // A model config may carry multiple budgets (distinct reset windows)
	RateLimit *CreateRateLimitRequest `json:"rate_limit,omitempty"`
}

// UpdateModelConfigRequest represents the request body for updating a model config.
// Scope and scope_id are part of a config's identity and are intentionally not
// editable here (mirroring model_name/provider) â€” change them by recreating the config.
type UpdateModelConfigRequest struct {
	ModelName *string                 `json:"model_name,omitempty"`
	Provider  *string                 `json:"provider,omitempty"` // Optional provider, nil means no change
	Budgets   []CreateBudgetRequest   `json:"budgets,omitempty"`  // Full desired set of budgets (reconciled against existing)
	RateLimit *UpdateRateLimitRequest `json:"rate_limit,omitempty"`
}

// UpdateProviderGovernanceRequest represents the request body for updating provider governance
type UpdateProviderGovernanceRequest struct {
	Budget          *UpdateBudgetRequest    `json:"budget,omitempty"`  // deprecated; use budgets
	Budgets         *[]CreateBudgetRequest  `json:"budgets,omitempty"` // nil=no change, []=remove all
	RateLimit       *UpdateRateLimitRequest `json:"rate_limit,omitempty"`
	CalendarAligned *bool                   `json:"calendar_aligned,omitempty"`
}

// RegisterRoutes registers all governance-related routes for the new hierarchical system
func (h *GovernanceHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	r.GET("/api/governance/complexity-analyzer-config", lib.ChainMiddlewares(h.getComplexityAnalyzerConfig, middlewares...))
	r.PUT("/api/governance/complexity-analyzer-config", lib.ChainMiddlewares(h.updateComplexityAnalyzerConfig, middlewares...))
	r.POST("/api/governance/complexity-analyzer-config/reset", lib.ChainMiddlewares(h.resetComplexityAnalyzerConfig, middlewares...))

	// Virtual Key CRUD operations
	r.GET("/api/governance/virtual-keys", lib.ChainMiddlewares(h.getVirtualKeys, middlewares...))
	r.POST("/api/governance/virtual-keys", lib.ChainMiddlewares(h.createVirtualKey, middlewares...))
	r.POST("/api/governance/virtual-keys/rotate", lib.ChainMiddlewares(h.rotateVirtualKeys, middlewares...))
	r.GET("/api/governance/virtual-keys/billing-blocks", lib.ChainMiddlewares(h.getVirtualKeyBillingBlocks, middlewares...))
	r.GET("/api/governance/virtual-keys/{vk_id}", lib.ChainMiddlewares(h.getVirtualKey, middlewares...))
	r.PUT("/api/governance/virtual-keys/{vk_id}", lib.ChainMiddlewares(h.updateVirtualKey, middlewares...))
	r.POST("/api/governance/virtual-keys/{vk_id}/rotate", lib.ChainMiddlewares(h.rotateVirtualKey, middlewares...))
	r.DELETE("/api/governance/virtual-keys/{vk_id}", lib.ChainMiddlewares(h.deleteVirtualKey, middlewares...))
	r.GET("/api/governance/virtual-keys/{vk_id}/users", lib.ChainMiddlewares(h.getVirtualKeyUsers, middlewares...))
	r.PUT("/api/governance/virtual-keys/{vk_id}/users", lib.ChainMiddlewares(h.setVirtualKeyUser, middlewares...))
	r.DELETE("/api/governance/virtual-keys/{vk_id}/users", lib.ChainMiddlewares(h.deleteVirtualKeyUser, middlewares...))

	// Team CRUD operations
	r.GET("/api/governance/teams", lib.ChainMiddlewares(h.getTeams, middlewares...))
	r.POST("/api/governance/teams", lib.ChainMiddlewares(h.createTeam, middlewares...))
	r.GET("/api/governance/teams/{team_id}", lib.ChainMiddlewares(h.getTeam, middlewares...))
	r.PUT("/api/governance/teams/{team_id}", lib.ChainMiddlewares(h.updateTeam, middlewares...))
	r.DELETE("/api/governance/teams/{team_id}", lib.ChainMiddlewares(h.deleteTeam, middlewares...))
	r.GET("/api/governance/teams/{team_id}/members", lib.ChainMiddlewares(h.getTeamMembers, middlewares...))
	r.POST("/api/governance/teams/{team_id}/members", lib.ChainMiddlewares(h.addTeamMember, middlewares...))
	r.DELETE("/api/governance/teams/{team_id}/members/{user_id}", lib.ChainMiddlewares(h.removeTeamMember, middlewares...))
	r.GET("/api/governance/users/{user_id}/teams", lib.ChainMiddlewares(h.getUserTeams, middlewares...))
	r.GET("/api/governance/users/{user_id}/virtual-keys", lib.ChainMiddlewares(h.getUserVirtualKeys, middlewares...))
	// Legacy alias for migration-cli
	r.POST("/api/teams/{id}/members", lib.ChainMiddlewares(h.addTeamMember, middlewares...))

	// Customer CRUD operations
	r.GET("/api/governance/customers", lib.ChainMiddlewares(h.getCustomers, middlewares...))
	r.POST("/api/governance/customers", lib.ChainMiddlewares(h.createCustomer, middlewares...))
	r.GET("/api/governance/customers/{customer_id}", lib.ChainMiddlewares(h.getCustomer, middlewares...))
	r.PUT("/api/governance/customers/{customer_id}", lib.ChainMiddlewares(h.updateCustomer, middlewares...))
	r.DELETE("/api/governance/customers/{customer_id}", lib.ChainMiddlewares(h.deleteCustomer, middlewares...))

	// Budget and Rate Limit GET operations
	r.GET("/api/governance/budgets", lib.ChainMiddlewares(h.getBudgets, middlewares...))
	r.GET("/api/governance/rate-limits", lib.ChainMiddlewares(h.getRateLimits, middlewares...))

	// Routing Rules CRUD operations
	r.GET("/api/governance/routing-rules", lib.ChainMiddlewares(h.getRoutingRules, middlewares...))
	r.POST("/api/governance/routing-rules", lib.ChainMiddlewares(h.createRoutingRule, middlewares...))
	r.GET("/api/governance/routing-rules/{rule_id}", lib.ChainMiddlewares(h.getRoutingRule, middlewares...))
	r.PUT("/api/governance/routing-rules/{rule_id}", lib.ChainMiddlewares(h.updateRoutingRule, middlewares...))
	r.DELETE("/api/governance/routing-rules/{rule_id}", lib.ChainMiddlewares(h.deleteRoutingRule, middlewares...))

	// Model Config CRUD operations
	r.GET("/api/governance/model-configs", lib.ChainMiddlewares(h.getModelConfigs, middlewares...))
	r.POST("/api/governance/model-configs", lib.ChainMiddlewares(h.createModelConfig, middlewares...))
	r.GET("/api/governance/model-configs/{mc_id}", lib.ChainMiddlewares(h.getModelConfig, middlewares...))
	r.PUT("/api/governance/model-configs/{mc_id}", lib.ChainMiddlewares(h.updateModelConfig, middlewares...))
	r.DELETE("/api/governance/model-configs/{mc_id}", lib.ChainMiddlewares(h.deleteModelConfig, middlewares...))

	// Provider Governance operations
	r.GET("/api/governance/providers", lib.ChainMiddlewares(h.getProviderGovernance, middlewares...))
	r.PUT("/api/governance/providers/{provider_name}", lib.ChainMiddlewares(h.updateProviderGovernance, middlewares...))
	r.DELETE("/api/governance/providers/{provider_name}", lib.ChainMiddlewares(h.deleteProviderGovernance, middlewares...))

	// Pricing override operations
	r.GET("/api/governance/pricing-overrides", lib.ChainMiddlewares(h.getPricingOverrides, middlewares...))
	r.POST("/api/governance/pricing-overrides", lib.ChainMiddlewares(h.createPricingOverride, middlewares...))
	r.PUT("/api/governance/pricing-overrides/{id}", lib.ChainMiddlewares(h.updatePricingOverride, middlewares...))
	r.DELETE("/api/governance/pricing-overrides/{id}", lib.ChainMiddlewares(h.deletePricingOverride, middlewares...))

	// Self-service endpoint â€” no admin auth, VK in header is the credential.
	// Registered without admin middlewares; only common middlewares (telemetry) are applied.
	r.GET("/api/governance/virtual-keys/quota", h.getVirtualKeyQuota)
}

func (h *GovernanceHandler) getComplexityAnalyzerConfig(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}

	cfg, err := h.configStore.GetComplexityAnalyzerConfig(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get complexity analyzer config: %v", err))
		return
	}
	if cfg == nil {
		defaults := complexity.DefaultAnalyzerConfig()
		SendJSON(ctx, defaults)
		return
	}
	SendJSON(ctx, cfg)
}

func (h *GovernanceHandler) updateComplexityAnalyzerConfig(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}

	var payload complexity.AnalyzerConfig
	decoder := json.NewDecoder(bytes.NewReader(ctx.PostBody()))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	if err := decoder.Decode(&struct{}{}); err != io.EOF {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid request format: multiple JSON values")
		return
	}

	normalized, err := complexity.ValidateAndNormalize(&payload)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}

	if err := h.configStore.UpdateComplexityAnalyzerConfig(ctx, normalized); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to update complexity analyzer config: %v", err))
		return
	}
	if err := h.reloadComplexityAnalyzerConfig(ctx, normalized); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to reload complexity analyzer config in memory: %v, please restart gateway to sync with the database", err))
		return
	}

	SendJSON(ctx, normalized)
}

func (h *GovernanceHandler) resetComplexityAnalyzerConfig(ctx *fasthttp.RequestCtx) {
	if h.configStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}

	defaults := complexity.DefaultAnalyzerConfig()
	if err := h.configStore.UpdateComplexityAnalyzerConfig(ctx, &defaults); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to reset complexity analyzer config: %v", err))
		return
	}
	if err := h.reloadComplexityAnalyzerConfig(ctx, &defaults); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to reload complexity analyzer config in memory: %v, please restart gateway to sync with the database", err))
		return
	}

	SendJSON(ctx, defaults)
}

func (h *GovernanceHandler) reloadComplexityAnalyzerConfig(ctx context.Context, config *complexity.AnalyzerConfig) error {
	reloader, ok := h.governanceManager.(complexityAnalyzerConfigReloader)
	if !ok {
		return fmt.Errorf("governance manager does not support complexity analyzer config reload")
	}
	return reloader.ReloadComplexityAnalyzerConfig(ctx, config)
}

// Virtual Key CRUD Operations

// allowedVKIDsForCaller returns (nil, false) for admins (no filter), or the set of
// assigned VK IDs for non-admin members. Empty map = member sees no keys.
func (h *GovernanceHandler) allowedVKIDsForCaller(ctx *fasthttp.RequestCtx) (map[string]bool, bool) {
	if h == nil {
		return nil, false
	}
	return allowedVKIDsForRequest(ctx, h.configStore)
}

// allowedVKIDsForRequest returns (nil, false) for workspace admins and requests without a
// dashboard session, or the VK IDs a non-admin session may see. Empty map = no keys.
func allowedVKIDsForRequest(ctx *fasthttp.RequestCtx, store configstore.ConfigStore) (map[string]bool, bool) {
	if store == nil {
		return nil, false
	}
	token, _ := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string)
	if token == "" {
		token = sessionToken(ctx)
	}
	if token == "" {
		return nil, false
	}
	session, err := store.GetSession(ctx, token)
	if err != nil && !errors.Is(err, configstore.ErrNotFound) {
		// A lookup failure must not lift the filter and expose every key's data.
		return map[string]bool{}, true
	}
	if err != nil || session == nil || isWorkspaceAdminRole(session.Role) {
		return nil, false
	}
	dbUser, err := store.GetUserByUsername(ctx, session.Username)
	if err != nil || dbUser == nil {
		return map[string]bool{}, true
	}
	allowed, err := ResolveAllowedVirtualKeyIDsForUser(ctx, store, dbUser.ID)
	if err != nil {
		return map[string]bool{}, true
	}
	return allowed, true
}

// callerCanAccessVK sends 404 and returns false when the caller is limited to assigned
// virtual keys and vkID is not one of them (same rule as the read endpoints).
func (h *GovernanceHandler) callerCanAccessVK(ctx *fasthttp.RequestCtx, vkID string) bool {
	if allowed, filter := h.allowedVKIDsForCaller(ctx); filter && !allowed[vkID] {
		SendError(ctx, fasthttp.StatusNotFound, "Virtual key not found")
		return false
	}
	return true
}

// callerCanModifyVK is the write-side check: non-admin members may only change keys
// assigned to them directly or created by them. Seeing a key through a team or customer
// is not enough, since that key is shared with everyone else in the team/customer.
func (h *GovernanceHandler) callerCanModifyVK(ctx *fasthttp.RequestCtx, vkID string) bool {
	if !h.callerCanAccessVK(ctx, vkID) {
		return false
	}
	if _, filter := h.allowedVKIDsForCaller(ctx); !filter {
		return true
	}
	userID := requestSessionUserID(ctx, h.configStore)
	if userID != "" && userOwnsVirtualKey(ctx, h.configStore, userID, vkID) {
		return true
	}
	SendError(ctx, fasthttp.StatusForbidden, "Only an admin, the key's creator or its directly assigned user can modify this virtual key")
	return false
}

// requestSessionUserID returns the user ID behind the request's dashboard session, or ""
// when there is no session or the session user has no user record.
func requestSessionUserID(ctx *fasthttp.RequestCtx, store configstore.ConfigStore) string {
	if store == nil {
		return ""
	}
	token, _ := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string)
	if token == "" {
		token = sessionToken(ctx)
	}
	if token == "" {
		return ""
	}
	session, err := store.GetSession(ctx, token)
	if err != nil || session == nil {
		return ""
	}
	dbUser, err := store.GetUserByUsername(ctx, session.Username)
	if err != nil || dbUser == nil {
		return ""
	}
	return dbUser.ID
}

// userOwnsVirtualKey reports whether the key is assigned directly to the user or was
// created by them.
func userOwnsVirtualKey(ctx context.Context, store configstore.ConfigStore, userID, vkID string) bool {
	if ws, ok := configstore.AsWorkspaceStore(store); ok && ws != nil {
		if links, err := ws.ListVirtualKeysForUser(ctx, userID); err == nil {
			for _, l := range links {
				if l.VirtualKeyID == vkID {
					return true
				}
			}
		}
	}
	if store.DB() == nil {
		return false
	}
	var count int64
	if err := store.DB().WithContext(ctx).Model(&configstoreTables.TableVirtualKey{}).
		Where("id = ? AND created_by_user_id = ?", vkID, userID).Count(&count).Error; err != nil {
		return false
	}
	return count > 0
}

// getVirtualKeys handles GET /api/governance/virtual-keys - Get all virtual keys with relationships
func (h *GovernanceHandler) getVirtualKeys(ctx *fasthttp.RequestCtx) {
	// Check if "from_memory" query parameter is set to true
	fromMemory := string(ctx.QueryArgs().Peek("from_memory")) == "true"
	if fromMemory {
		data := h.governanceManager.GetGovernanceData(ctx)
		if data == nil {
			SendError(ctx, 500, "Governance data is not available")
			return
		}
		// Convert map to slice to match the non-memory response format (array)
		virtualKeys := make([]*configstoreTables.TableVirtualKey, 0, len(data.VirtualKeys))
		for _, vk := range data.VirtualKeys {
			virtualKeys = append(virtualKeys, vk)
		}
		sort.Slice(virtualKeys, func(i, j int) bool {
			return virtualKeys[i].CreatedAt.Before(virtualKeys[j].CreatedAt)
		})
		byKey := buildVKModelConfigIndex(data.ModelConfigs)
		hydratedVKs := make([]*configstoreTables.TableVirtualKey, len(virtualKeys))
		for i, vk := range virtualKeys {
			clone := *vk
			pcs := make([]configstoreTables.TableVirtualKeyProviderConfig, len(vk.ProviderConfigs))
			copy(pcs, vk.ProviderConfigs)
			clone.ProviderConfigs = pcs
			applyVKGovernanceFromModelConfigs(&clone, byKey)
			h.overlayLiveVKGovernance(&clone, data)
			populateVKEntityIDs(&clone)
			hydratedVKs[i] = &clone
		}
		if allowed, filter := h.allowedVKIDsForCaller(ctx); filter {
			filtered := make([]*configstoreTables.TableVirtualKey, 0, len(hydratedVKs))
			for _, vk := range hydratedVKs {
				if vk != nil && allowed[vk.ID] {
					filtered = append(filtered, vk)
				}
			}
			hydratedVKs = filtered
		}
		SendJSON(ctx, map[string]interface{}{
			"virtual_keys": hydratedVKs,
			"count":        len(hydratedVKs),
			"total_count":  len(hydratedVKs),
			"limit":        len(hydratedVKs),
			"offset":       0,
		})
		return
	}
	// Check for pagination/filter parameters
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))
	search := string(ctx.QueryArgs().Peek("search"))
	customerID := string(ctx.QueryArgs().Peek("customer_id"))
	teamID := string(ctx.QueryArgs().Peek("team_id"))
	userID := string(ctx.QueryArgs().Peek("user_id"))
	sortBy := string(ctx.QueryArgs().Peek("sort_by"))
	order := string(ctx.QueryArgs().Peek("order"))
	isExport := string(ctx.QueryArgs().Peek("export")) == "true"
	excludeAccessProfileManagedVirtual := string(ctx.QueryArgs().Peek("exclude_access_profile_managed_virtual")) == "true"
	excludeAssignedVirtualKeys := string(ctx.QueryArgs().Peek("exclude_assigned_virtual_keys")) == "true"
	forUserAssignment := string(ctx.QueryArgs().Peek("for_user_assignment")) == "true"

	if limitStr != "" || offsetStr != "" || search != "" || customerID != "" || teamID != "" || userID != "" || sortBy != "" || isExport || excludeAccessProfileManagedVirtual || excludeAssignedVirtualKeys || forUserAssignment {
		// Paginated/filtered path
		params := configstore.VirtualKeyQueryParams{
			Search:                             search,
			CustomerID:                         customerID,
			TeamID:                             teamID,
			UserID:                             userID,
			SortBy:                             sortBy,
			Order:                              order,
			Export:                             isExport,
			ExcludeAccessProfileManagedVirtual: excludeAccessProfileManagedVirtual,
			ExcludeAssignedVirtualKeys:         excludeAssignedVirtualKeys,
			ForUserAssignment:                  forUserAssignment,
		}
		if limitStr != "" {
			n, err := strconv.Atoi(limitStr)
			if err != nil {
				SendError(ctx, 400, "Invalid limit parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid limit parameter: must be non-negative")
				return
			}
			params.Limit = n
		}
		if offsetStr != "" {
			n, err := strconv.Atoi(offsetStr)
			if err != nil {
				SendError(ctx, 400, "Invalid offset parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid offset parameter: must be non-negative")
				return
			}
			params.Offset = n
		}

		if !params.Export {
			params.Limit, params.Offset = ClampPaginationParams(params.Limit, params.Offset)
		} else if params.Offset < 0 {
			params.Offset = 0
		}
		virtualKeys, totalCount, err := h.configStore.GetVirtualKeysPaginated(ctx, params)
		if err != nil {
			logger.Error("failed to retrieve virtual keys: %v", err)
			SendError(ctx, 500, "Failed to retrieve virtual keys")
			return
		}
		// Reverse-map governance from VK-scoped model configs for display.
		h.hydrateVKListGovernance(ctx, virtualKeys)
		if allowed, filter := h.allowedVKIDsForCaller(ctx); filter {
			filtered := make([]configstoreTables.TableVirtualKey, 0, len(virtualKeys))
			for _, vk := range virtualKeys {
				if allowed[vk.ID] {
					filtered = append(filtered, vk)
				}
			}
			virtualKeys = filtered
			totalCount = int64(len(filtered))
		}
		if virtualKeys == nil {
			virtualKeys = []configstoreTables.TableVirtualKey{}
		}
		SendJSON(ctx, map[string]interface{}{
			"virtual_keys": virtualKeys,
			"count":        len(virtualKeys),
			"total_count":  totalCount,
			"limit":        params.Limit,
			"offset":       params.Offset,
		})
		return
	}

	// Non-paginated path: return all virtual keys
	virtualKeys, err := h.configStore.GetVirtualKeys(ctx)
	if err != nil {
		logger.Error("failed to retrieve virtual keys: %v", err)
		SendError(ctx, 500, "Failed to retrieve virtual keys")
		return
	}
	h.hydrateVKListGovernance(ctx, virtualKeys)
	if allowed, filter := h.allowedVKIDsForCaller(ctx); filter {
		filtered := make([]configstoreTables.TableVirtualKey, 0, len(virtualKeys))
		for _, vk := range virtualKeys {
			if allowed[vk.ID] {
				filtered = append(filtered, vk)
			}
		}
		virtualKeys = filtered
	}
	if virtualKeys == nil {
		virtualKeys = []configstoreTables.TableVirtualKey{}
	}
	SendJSON(ctx, map[string]interface{}{
		"virtual_keys": virtualKeys,
		"count":        len(virtualKeys),
		"total_count":  len(virtualKeys),
		"limit":        len(virtualKeys),
		"offset":       0,
	})
}

// createVirtualKey handles POST /api/governance/virtual-keys - Create a new virtual key
func (h *GovernanceHandler) createVirtualKey(ctx *fasthttp.RequestCtx) {
	var req CreateVirtualKeyRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	// Validate required fields
	if req.Name == "" {
		SendError(ctx, 400, "Virtual key name is required")
		return
	}
	// Synchronize legacy and multi-entity fields
	req.TeamIDs = uniqueIDs(req.TeamIDs)
	req.CustomerIDs = uniqueIDs(req.CustomerIDs)
	req.UserIDs = uniqueIDs(req.UserIDs)
	req.BusinessUnitIDs = uniqueIDs(req.BusinessUnitIDs)
	if err := h.validateBusinessUnitIDs(ctx, req.BusinessUnitIDs); err != nil {
		SendError(ctx, 400, err.Error())
		return
	}
	if len(req.TeamIDs) > 0 && req.TeamID == nil {
		req.TeamID = &req.TeamIDs[0]
	} else if req.TeamID != nil && len(req.TeamIDs) == 0 {
		req.TeamIDs = []string{*req.TeamID}
	}
	if len(req.CustomerIDs) > 0 && req.CustomerID == nil {
		req.CustomerID = &req.CustomerIDs[0]
	} else if req.CustomerID != nil && len(req.CustomerIDs) == 0 {
		req.CustomerIDs = []string{*req.CustomerID}
	}
	if err := h.validateVKEntityAssignment(ctx, req.TeamIDs, req.CustomerIDs); err != nil {
		sendEntityAssignmentError(ctx, err)
		return
	}
	// Validate budgets if provided
	if len(req.Budgets) > 0 {
		seenDurations := make(map[string]bool)
		for _, b := range req.Budgets {
			if b.MaxLimit < 0 {
				SendError(ctx, 400, fmt.Sprintf("Budget max_limit cannot be negative: %.2f", b.MaxLimit))
				return
			}
			if _, err := configstoreTables.ParseDuration(b.ResetDuration); err != nil {
				SendError(ctx, 400, fmt.Sprintf("Invalid reset duration format: %s", b.ResetDuration))
				return
			}
			if seenDurations[b.ResetDuration] {
				SendError(ctx, 400, fmt.Sprintf("Duplicate reset_duration in budgets: %s", b.ResetDuration))
				return
			}
			seenDurations[b.ResetDuration] = true
		}
	}
	// Validate expires_at: must be in the future if provided
	if req.ExpiresAt != nil {
		now := time.Now().UTC()
		if !req.ExpiresAt.After(now) {
			SendError(ctx, 400, "expires_at must be a future timestamp")
			return
		}
	}
	// Set defaults: nil means "use DB default (true)"
	isActive := req.IsActive
	if isActive == nil {
		isActive = new(true)
	}
	// Fetch providers from DB to ensure up-to-date data in cluster mode.
	providerSet := map[schemas.ModelProvider]struct{}{}
	if req.ProviderConfigs != nil {
		var err error
		providerSet, err = h.getConfiguredProviderSet(ctx)
		if err != nil {
			SendError(ctx, 500, fmt.Sprintf("Failed to load providers: %v", err))
			return
		}
	}
	var createdBy *string
	if userID := requestSessionUserID(ctx, h.configStore); userID != "" {
		createdBy = &userID
	}
	var vk configstoreTables.TableVirtualKey
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		vk = configstoreTables.TableVirtualKey{
			ID:              uuid.NewString(),
			Name:            req.Name,
			Value:           *schemas.NewSecretVar(governance.GenerateVirtualKey()),
			Description:     req.Description,
			TeamID:          req.TeamID,
			CustomerID:      req.CustomerID,
			IsActive:        isActive,
			CalendarAligned: req.CalendarAligned,
			ExpiresAt:       req.ExpiresAt,
			CreatedByUserID: createdBy,
		}
		if err := h.configStore.CreateVirtualKey(ctx, &vk, tx); err != nil {
			return err
		}
		// Synchronize multi-entity join table rows
		if ws, ok := configstore.AsWorkspaceStore(h.configStore); ok && ws != nil {
			if len(req.TeamIDs) > 0 {
				if err := ws.SetVirtualKeyTeams(ctx, vk.ID, req.TeamIDs, tx); err != nil {
					return err
				}
			}
			if len(req.CustomerIDs) > 0 {
				if err := ws.SetVirtualKeyCustomers(ctx, vk.ID, req.CustomerIDs, tx); err != nil {
					return err
				}
			}
			if len(req.UserIDs) > 0 {
				if err := ws.SetVirtualKeyUsers(ctx, vk.ID, req.UserIDs, tx); err != nil {
					return err
				}
			}
			if len(req.BusinessUnitIDs) > 0 {
				if err := ws.SetVirtualKeyBusinessUnits(ctx, vk.ID, req.BusinessUnitIDs, tx); err != nil {
					return err
				}
			}
		}
		// VK top-level and per-provider budgets/rate-limits are stored in VK-scoped model configs,
		// the single source of truth, written via syncVKGovernanceToModelConfigs below.
		// The per-provider desired state is accumulated while creating the provider configs.
		var vkGovProviders []vkModelConfigDesired
		if req.ProviderConfigs != nil {
			for _, pc := range req.ProviderConfigs {
				providerName := schemas.ModelProvider(strings.TrimSpace(pc.Provider))
				if providerName == "" {
					return &badRequestError{err: fmt.Errorf("provider name is required")}
				}
				if _, ok := providerSet[providerName]; !ok {
					return &badRequestError{err: fmt.Errorf("invalid provider name: %s", pc.Provider)}
				}
				if err := pc.AllowedModels.Validate(); err != nil {
					return &badRequestError{err: fmt.Errorf("invalid allowed_models for provider %s: %w", pc.Provider, err)}
				}
				if err := pc.BlacklistedModels.Validate(); err != nil {
					return &badRequestError{err: fmt.Errorf("invalid blacklisted_models for provider %s: %w", pc.Provider, err)}
				}
				if err := pc.KeyIDs.Validate(); err != nil {
					return &badRequestError{err: fmt.Errorf("invalid key_ids for provider %s: %w", pc.Provider, err)}
				}

				// Get keys for this provider config if specified
				var keys []configstoreTables.TableKey
				allowAllKeys := resolveVKProviderAllowAllKeys(pc.KeyIDs)
				if !allowAllKeys {
					var err error
					keys, err = h.configStore.GetKeysByIDs(ctx, pc.KeyIDs)
					if err != nil {
						return fmt.Errorf("failed to get keys by IDs for provider %s: %w", pc.Provider, err)
					}
					if len(keys) != len(pc.KeyIDs) {
						return fmt.Errorf("some keys not found for provider %s: expected %d, found %d", pc.Provider, len(pc.KeyIDs), len(keys))
					}
				}

				providerConfig := &configstoreTables.TableVirtualKeyProviderConfig{
					VirtualKeyID:      vk.ID,
					Provider:          string(providerName),
					Weight:            pc.Weight,
					AllowedModels:     pc.AllowedModels,
					BlacklistedModels: pc.BlacklistedModels,
					AllowAllKeys:      allowAllKeys,
					Keys:              keys,
				}

				if err := h.configStore.CreateVirtualKeyProviderConfig(ctx, providerConfig, tx); err != nil {
					return err
				}
				// Provider-config budgets/rate-limit are stored in the VK-scoped model config
				// for this provider (written by syncVKGovernanceToModelConfigs).
				providerNameStr := string(providerName)
				var pcRateLimit *configstoreTables.TableRateLimit
				if pc.RateLimit != nil {
					pcRateLimit = rateLimitFromRequestFields(pc.RateLimit.TokenMaxLimit, pc.RateLimit.TokenResetDuration, pc.RateLimit.RequestMaxLimit, pc.RateLimit.RequestResetDuration)
				}
				vkGovProviders = append(vkGovProviders, vkModelConfigDesired{
					provider:          &providerNameStr,
					budgetsProvided:   true,
					budgets:           pc.Budgets,
					rateLimitProvided: pc.RateLimit != nil,
					rateLimit:         pcRateLimit,
				})
			}
		}
		// Fold VK top-level + per-provider governance into VK-scoped model configs.
		var topRateLimit *configstoreTables.TableRateLimit
		if req.RateLimit != nil {
			topRateLimit = rateLimitFromRequestFields(req.RateLimit.TokenMaxLimit, req.RateLimit.TokenResetDuration, req.RateLimit.RequestMaxLimit, req.RateLimit.RequestResetDuration)
		}
		if err := h.syncVKGovernanceToModelConfigs(ctx, tx, &vk, vkModelConfigDesired{
			budgetsProvided:   true,
			budgets:           req.Budgets,
			rateLimitProvided: req.RateLimit != nil,
			rateLimit:         topRateLimit,
		}, vkGovProviders, true); err != nil {
			return err
		}
		if req.MCPConfigs != nil {
			// Check for duplicate MCPClientName values before processing
			seenMCPClientNames := make(map[string]bool)
			for _, mc := range req.MCPConfigs {
				if seenMCPClientNames[mc.MCPClientName] {
					return &badRequestError{err: fmt.Errorf("duplicate mcp_client_name: %s", mc.MCPClientName)}
				}
				seenMCPClientNames[mc.MCPClientName] = true
			}

			for _, mc := range req.MCPConfigs {
				if err := mc.ToolsToExecute.Validate(); err != nil {
					return &badRequestError{err: fmt.Errorf("invalid tools_to_execute for mcp client %s: %w", mc.MCPClientName, err)}
				}
				mcpClient, err := h.configStore.GetMCPClientByName(ctx, mc.MCPClientName)
				if err != nil {
					return fmt.Errorf("failed to get MCP client: %w", err)
				}
				if err := h.configStore.CreateVirtualKeyMCPConfig(ctx, &configstoreTables.TableVirtualKeyMCPConfig{
					VirtualKeyID:   vk.ID,
					MCPClientID:    mcpClient.ID,
					ToolsToExecute: mc.ToolsToExecute,
				}, tx); err != nil {
					return err
				}
			}
		}
		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, err.Error())
			return
		}
		if errors.Is(err, configstore.ErrAlreadyExists) {
			SendError(ctx, 409, "A virtual key with this name already exists")
			return
		}
		SendError(ctx, 500, err.Error())
		return
	}
	preloadedVk, err := h.governanceManager.ReloadVirtualKey(ctx, vk.ID)
	if err != nil {
		logger.Error("failed to reload virtual key: %v", err)
		preloadedVk = &vk
	}
	// Reverse-map governance from the model configs just written, for display.
	h.hydrateVKGovernance(ctx, preloadedVk)

	SendJSON(ctx, map[string]any{
		"message":     "Virtual key created successfully",
		"virtual_key": preloadedVk,
	})
}

// getVirtualKey handles GET /api/governance/virtual-keys/{vk_id} - Get a specific virtual key
func (h *GovernanceHandler) getVirtualKey(ctx *fasthttp.RequestCtx) {
	vkID := ctx.UserValue("vk_id").(string)
	if allowed, filter := h.allowedVKIDsForCaller(ctx); filter {
		if !allowed[vkID] {
			SendError(ctx, 404, "Virtual key not found")
			return
		}
	}
	// Check if "from_memory" query parameter is set to true
	fromMemory := string(ctx.QueryArgs().Peek("from_memory")) == "true"
	if fromMemory {
		data := h.governanceManager.GetGovernanceData(ctx)
		if data == nil {
			SendError(ctx, 500, "Governance data is not available")
			return
		}
		byKey := buildVKModelConfigIndex(data.ModelConfigs)
		for _, vk := range data.VirtualKeys {
			if vk.ID == vkID {
				clone := *vk
				pcs := make([]configstoreTables.TableVirtualKeyProviderConfig, len(vk.ProviderConfigs))
				copy(pcs, vk.ProviderConfigs)
				clone.ProviderConfigs = pcs
				applyVKGovernanceFromModelConfigs(&clone, byKey)
				h.overlayLiveVKGovernance(&clone, data)
				populateVKEntityIDs(&clone)
				SendJSON(ctx, map[string]interface{}{
					"virtual_key": &clone,
				})
				return
			}
		}
		SendError(ctx, 404, "Virtual key not found")
		return
	}
	vk, err := h.configStore.GetVirtualKey(ctx, vkID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Virtual key not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve virtual key")
		return
	}
	// Reverse-map governance from VK-scoped model configs for display.
	h.hydrateVKGovernance(ctx, vk)

	SendJSON(ctx, map[string]interface{}{
		"virtual_key": vk,
	})
}

// updateVirtualKey handles PUT /api/governance/virtual-keys/{vk_id} - Update a virtual key
func (h *GovernanceHandler) updateVirtualKey(ctx *fasthttp.RequestCtx) {
	vkID := ctx.UserValue("vk_id").(string)
	if !h.callerCanModifyVK(ctx, vkID) {
		return
	}
	var req UpdateVirtualKeyRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	// Parse expires_at when provided: a timestamp must be in the future, "" clears the expiry.
	var newExpiresAt *time.Time
	if req.ExpiresAt != nil && *req.ExpiresAt != "" {
		parsed, err := time.Parse(time.RFC3339, *req.ExpiresAt)
		if err != nil {
			SendError(ctx, 400, "expires_at must be an RFC3339 timestamp")
			return
		}
		if !parsed.After(time.Now().UTC()) {
			SendError(ctx, 400, "expires_at must be a future timestamp")
			return
		}
		newExpiresAt = &parsed
	}
	vk, err := h.configStore.GetVirtualKey(ctx, vkID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Virtual key not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve virtual key")
		return
	}
	if unitIDs := uniqueIDsPtr(req.BusinessUnitIDs); unitIDs != nil {
		if err := h.validateBusinessUnitIDs(ctx, *unitIDs); err != nil {
			SendError(ctx, 400, err.Error())
			return
		}
	}
	if req.TeamIDs != nil || req.TeamID.Set || req.CustomerIDs != nil || req.CustomerID.Set {
		populateVKEntityIDs(vk)
		nextTeamIDs, nextCustomerIDs := vk.TeamIDs, vk.CustomerIDs
		if ids := uniqueIDsPtr(req.TeamIDs); ids != nil {
			nextTeamIDs = *ids
		} else if req.TeamID.Set {
			nextTeamIDs = nil
			if !req.TeamID.Null && req.TeamID.Value != "" {
				nextTeamIDs = []string{req.TeamID.Value}
			}
		}
		if ids := uniqueIDsPtr(req.CustomerIDs); ids != nil {
			nextCustomerIDs = *ids
		} else if req.CustomerID.Set {
			nextCustomerIDs = nil
			if !req.CustomerID.Null && req.CustomerID.Value != "" {
				nextCustomerIDs = []string{req.CustomerID.Value}
			}
		}
		if err := h.validateVKEntityAssignment(ctx, nextTeamIDs, nextCustomerIDs); err != nil {
			sendEntityAssignmentError(ctx, err)
			return
		}
	}
	providerSet := map[schemas.ModelProvider]struct{}{}
	if len(req.ProviderConfigs) > 0 {
		providerSet, err = h.getConfiguredProviderSet(ctx)
		if err != nil {
			SendError(ctx, 500, fmt.Sprintf("Failed to load providers: %v", err))
			return
		}
	}
	var resetBudgetIDs []string
	var snappedBudgetIDs, snappedRateLimitIDs []string
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		resetBudgetIDs = nil
		snappedBudgetIDs = nil
		snappedRateLimitIDs = nil
		var rateLimitIDToDelete string
		var providerBudgetIDsToDelete []string
		var providerRateLimitIDsToDelete []string
		var lockedVK configstoreTables.TableVirtualKey
		if err := dbForUpdate(tx.WithContext(ctx)).
			Preload("Budgets").
			Preload("RateLimit").
			Preload("ProviderConfigs").
			First(&lockedVK, "id = ?", vkID).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return configstore.ErrNotFound
			}
			return err
		}
		vk = &lockedVK
		sort.Slice(vk.Budgets, func(i, j int) bool {
			if vk.Budgets[i].ResetDuration == vk.Budgets[j].ResetDuration {
				return vk.Budgets[i].ID < vk.Budgets[j].ID
			}
			return vk.Budgets[i].ResetDuration < vk.Budgets[j].ResetDuration
		})

		// Update fields if provided
		if req.Name != nil {
			vk.Name = *req.Name
		}
		if req.Description != nil {
			vk.Description = *req.Description
		}
		if err := applyVirtualKeyOwnershipUpdate(vk, &req); err != nil {
			return err
		}
		// Synchronize multi-entity join table rows if provided. A legacy single team_id /
		// customer_id update (no *_ids list) also rewrites the join table, otherwise the
		// stale links keep feeding Teams/Customers (budgets, access, UI) for the old entity.
		if ws, ok := configstore.AsWorkspaceStore(h.configStore); ok && ws != nil {
			teamIDs := uniqueIDsPtr(req.TeamIDs)
			if teamIDs == nil && req.TeamID.Set {
				legacy := []string{}
				if vk.TeamID != nil {
					legacy = []string{*vk.TeamID}
				}
				teamIDs = &legacy
			}
			if teamIDs != nil {
				if err := ws.SetVirtualKeyTeams(ctx, vk.ID, *teamIDs, tx); err != nil {
					return err
				}
				if len(*teamIDs) > 0 {
					vk.TeamID = &(*teamIDs)[0]
				} else {
					vk.TeamID = nil
					vk.Team = nil
				}
			}
			customerIDs := uniqueIDsPtr(req.CustomerIDs)
			if customerIDs == nil && req.CustomerID.Set {
				legacy := []string{}
				if vk.CustomerID != nil {
					legacy = []string{*vk.CustomerID}
				}
				customerIDs = &legacy
			}
			if customerIDs != nil {
				if err := ws.SetVirtualKeyCustomers(ctx, vk.ID, *customerIDs, tx); err != nil {
					return err
				}
				if len(*customerIDs) > 0 {
					vk.CustomerID = &(*customerIDs)[0]
				} else {
					vk.CustomerID = nil
					vk.Customer = nil
				}
			}
			if userIDs := uniqueIDsPtr(req.UserIDs); userIDs != nil {
				if err := ws.SetVirtualKeyUsers(ctx, vk.ID, *userIDs, tx); err != nil {
					return err
				}
			}
			if unitIDs := uniqueIDsPtr(req.BusinessUnitIDs); unitIDs != nil {
				if err := ws.SetVirtualKeyBusinessUnits(ctx, vk.ID, *unitIDs, tx); err != nil {
					return err
				}
			}
		}
		if req.IsActive != nil {
			vk.IsActive = req.IsActive
		}
		if req.ExpiresAt != nil {
			vk.ExpiresAt = newExpiresAt
		}
		wasCalendarAligned := vk.CalendarAligned
		if req.CalendarAligned != nil {
			vk.CalendarAligned = *req.CalendarAligned
		}
		calendarAlignmentJustEnabled := !wasCalendarAligned && vk.CalendarAligned
		// VK top-level and per-provider budgets/rate-limits are stored in VK-scoped model
		// configs (the single source of truth), written by syncVKGovernanceToModelConfigs
		// below. Per-provider desired state is accumulated while reconciling provider config rows.
		var vkGovProviders []vkModelConfigDesired

		if err := h.configStore.UpdateVirtualKey(ctx, vk, tx); err != nil {
			return err
		}
		if req.ProviderConfigs != nil {
			// Get existing provider configs for comparison
			var existingConfigs []configstoreTables.TableVirtualKeyProviderConfig
			if err := tx.Where("virtual_key_id = ?", vk.ID).
				Preload("Budgets").
				Find(&existingConfigs).Error; err != nil {
				return err
			}
			sort.Slice(existingConfigs, func(i, j int) bool { return existingConfigs[i].ID < existingConfigs[j].ID })
			sort.Slice(req.ProviderConfigs, func(i, j int) bool {
				if req.ProviderConfigs[i].ID == nil && req.ProviderConfigs[j].ID != nil {
					return false
				}
				if req.ProviderConfigs[i].ID != nil && req.ProviderConfigs[j].ID == nil {
					return true
				}
				if req.ProviderConfigs[i].ID != nil && req.ProviderConfigs[j].ID != nil && *req.ProviderConfigs[i].ID != *req.ProviderConfigs[j].ID {
					return *req.ProviderConfigs[i].ID < *req.ProviderConfigs[j].ID
				}
				return req.ProviderConfigs[i].Provider < req.ProviderConfigs[j].Provider
			})
			// Create maps for easier lookup
			existingConfigsMap := make(map[uint]configstoreTables.TableVirtualKeyProviderConfig)
			for _, config := range existingConfigs {
				existingConfigsMap[config.ID] = config
			}
			requestConfigsMap := make(map[uint]bool)
			// Process new configs: create new ones and update existing ones
			for _, pc := range req.ProviderConfigs {
				providerName := schemas.ModelProvider(strings.TrimSpace(pc.Provider))
				if providerName == "" {
					return &badRequestError{err: fmt.Errorf("provider name is required")}
				}
				if _, ok := providerSet[providerName]; !ok {
					return &badRequestError{err: fmt.Errorf("invalid provider name: %s", pc.Provider)}
				}
				if pc.ID == nil {
					if err := pc.AllowedModels.Validate(); err != nil {
						return &badRequestError{err: fmt.Errorf("invalid allowed_models for provider %s: %w", pc.Provider, err)}
					}
					if err := pc.BlacklistedModels.Validate(); err != nil {
						return &badRequestError{err: fmt.Errorf("invalid blacklisted_models for provider %s: %w", pc.Provider, err)}
					}
					if err := pc.KeyIDs.Validate(); err != nil {
						return &badRequestError{err: fmt.Errorf("invalid key_ids for provider %s: %w", pc.Provider, err)}
					}

					// Get keys for this provider config if specified
					var keys []configstoreTables.TableKey
					allowAllKeys := resolveVKProviderAllowAllKeys(pc.KeyIDs)
					if !allowAllKeys {
						var err error
						keys, err = h.configStore.GetKeysByIDs(ctx, pc.KeyIDs)
						if err != nil {
							return fmt.Errorf("failed to get keys by IDs for provider %s: %w", pc.Provider, err)
						}
						if len(keys) != len(pc.KeyIDs) {
							return fmt.Errorf("some keys not found for provider %s: expected %d, found %d", pc.Provider, len(pc.KeyIDs), len(keys))
						}
					}

					// Create new provider config
					providerConfig := &configstoreTables.TableVirtualKeyProviderConfig{
						VirtualKeyID:      vk.ID,
						Provider:          string(providerName),
						Weight:            pc.Weight,
						AllowedModels:     pc.AllowedModels,
						BlacklistedModels: pc.BlacklistedModels,
						AllowAllKeys:      allowAllKeys,
						Keys:              keys,
					}
					if err := h.configStore.CreateVirtualKeyProviderConfig(ctx, providerConfig, tx); err != nil {
						return err
					}
					// Provider-config governance is stored in the VK-scoped model config for this provider.
					pName := string(providerName)
					var pcRL *configstoreTables.TableRateLimit
					if pc.RateLimit != nil {
						pcRL = rateLimitFromRequestFields(pc.RateLimit.TokenMaxLimit, pc.RateLimit.TokenResetDuration, pc.RateLimit.RequestMaxLimit, pc.RateLimit.RequestResetDuration)
					}
					vkGovProviders = append(vkGovProviders, vkModelConfigDesired{
						provider:          &pName,
						budgetsProvided:   true,
						budgets:           pc.Budgets,
						rateLimitProvided: pc.RateLimit != nil,
						rateLimit:         pcRL,
					})
				} else {
					// Update existing provider config
					existing, ok := existingConfigsMap[*pc.ID]
					if !ok {
						return fmt.Errorf("provider config %d does not belong to this virtual key", *pc.ID)
					}
					requestConfigsMap[*pc.ID] = true
					if err := pc.AllowedModels.Validate(); err != nil {
						return &badRequestError{err: fmt.Errorf("invalid allowed_models for provider %s: %w", pc.Provider, err)}
					}
					if err := pc.BlacklistedModels.Validate(); err != nil {
						return &badRequestError{err: fmt.Errorf("invalid blacklisted_models for provider %s: %w", pc.Provider, err)}
					}
					if err := pc.KeyIDs.Validate(); err != nil {
						return &badRequestError{err: fmt.Errorf("invalid key_ids for provider %s: %w", pc.Provider, err)}
					}
					existing.Provider = string(providerName)
					existing.Weight = pc.Weight
					existing.AllowedModels = pc.AllowedModels
					existing.BlacklistedModels = pc.BlacklistedModels

					// Get keys for this provider config if specified
					var keys []configstoreTables.TableKey
					allowAllKeys := resolveVKProviderAllowAllKeys(pc.KeyIDs)
					if !allowAllKeys {
						var err error
						keys, err = h.configStore.GetKeysByIDs(ctx, pc.KeyIDs)
						if err != nil {
							return fmt.Errorf("failed to get keys by IDs for provider %s: %w", pc.Provider, err)
						}
						if len(keys) != len(pc.KeyIDs) {
							return fmt.Errorf("some keys not found for provider %s: expected %d, found %d", pc.Provider, len(pc.KeyIDs), len(keys))
						}
					}
					existing.AllowAllKeys = allowAllKeys
					existing.Keys = keys

					// Provider-config governance is stored in the VK-scoped model config for this
					// provider (written by syncVKGovernanceToModelConfigs). pc.Budgets == nil
					// leaves existing budgets unchanged; an explicit set reconciles them.
					pName := string(providerName)
					rlRemove := false
					var pcRL *configstoreTables.TableRateLimit
					if pc.RateLimit != nil {
						if isRateLimitRemovalRequest(pc.RateLimit) {
							rlRemove = true
						} else {
							pcRL = rateLimitFromRequestFields(pc.RateLimit.TokenMaxLimit, pc.RateLimit.TokenResetDuration, pc.RateLimit.RequestMaxLimit, pc.RateLimit.RequestResetDuration)
						}
					}
					vkGovProviders = append(vkGovProviders, vkModelConfigDesired{
						provider:          &pName,
						budgetsProvided:   pc.Budgets != nil,
						budgets:           pc.Budgets,
						rateLimitProvided: pc.RateLimit != nil,
						rateLimitRemove:   rlRemove,
						rateLimit:         pcRL,
					})
					if err := h.configStore.UpdateVirtualKeyProviderConfig(ctx, &existing, tx); err != nil {
						return err
					}
				}
			}
			// Delete provider configs that are not in the request
			configIDs := make([]uint, 0, len(existingConfigsMap))
			for id := range existingConfigsMap {
				configIDs = append(configIDs, id)
			}
			sort.Slice(configIDs, func(i, j int) bool { return configIDs[i] < configIDs[j] })
			for _, id := range configIDs {
				if !requestConfigsMap[id] {
					providerBudgetIDsToDelete, providerRateLimitIDsToDelete = collectProviderConfigDeleteIDs(
						existingConfigsMap[id],
						providerBudgetIDsToDelete,
						providerRateLimitIDsToDelete,
					)
					if err := h.configStore.DeleteVirtualKeyProviderConfig(ctx, id, tx); err != nil {
						return err
					}
				}
			}
		}
		// Fold VK governance into VK-scoped model configs. The top-level is always reconciled
		// (provided-aware); per-provider configs are reconciled only when the request supplied
		// provider_configs (else they're left untouched).
		top := vkModelConfigDesired{
			budgetsProvided:   req.Budgets != nil,
			budgets:           req.Budgets,
			rateLimitProvided: req.RateLimit != nil,
		}
		if req.RateLimit != nil {
			if isRateLimitRemovalRequest(req.RateLimit) {
				top.rateLimitRemove = true
			} else {
				top.rateLimit = rateLimitFromRequestFields(req.RateLimit.TokenMaxLimit, req.RateLimit.TokenResetDuration, req.RateLimit.RequestMaxLimit, req.RateLimit.RequestResetDuration)
			}
		}
		if err := h.syncVKGovernanceToModelConfigs(ctx, tx, vk, top, vkGovProviders, req.ProviderConfigs != nil); err != nil {
			return err
		}
		if calendarAlignmentJustEnabled {
			now := time.Now()
			mcIDsSubquery := tx.Model(&configstoreTables.TableModelConfig{}).Select("id").
				Where("scope = ? AND scope_id = ?", configstoreTables.ModelConfigScopeVirtualKey, vk.ID)
			var vkBudgets []configstoreTables.TableBudget
			if err := tx.Where("virtual_key_id = ? OR model_config_id IN (?)", vk.ID, mcIDsSubquery).Find(&vkBudgets).Error; err != nil {
				return err
			}
			for i := range vkBudgets {
				b := &vkBudgets[i]
				if !configstoreTables.IsCalendarAlignableDuration(b.ResetDuration) {
					continue
				}
				b.LastReset = configstoreTables.GetCalendarPeriodStart(b.ResetDuration, now)
				b.CurrentUsage = 0
				if err := h.configStore.UpdateBudget(ctx, b, tx); err != nil {
					return fmt.Errorf("failed to snap virtual key budget %s on calendar-align enable: %w", b.ID, err)
				}
				snappedBudgetIDs = append(snappedBudgetIDs, b.ID)
			}
			var vkMCs []configstoreTables.TableModelConfig
			if err := tx.Preload("RateLimit").
				Where("scope = ? AND scope_id = ?", configstoreTables.ModelConfigScopeVirtualKey, vk.ID).
				Find(&vkMCs).Error; err != nil {
				return err
			}
			rlIDSeen := map[string]bool{}
			snapRL := func(rl *configstoreTables.TableRateLimit) error {
				if rl == nil || rlIDSeen[rl.ID] {
					return nil
				}
				rlIDSeen[rl.ID] = true
				snapped := false
				if rl.TokenResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.TokenResetDuration) {
					rl.TokenLastReset = configstoreTables.GetCalendarPeriodStart(*rl.TokenResetDuration, now)
					rl.TokenCurrentUsage = 0
					snapped = true
				}
				if rl.RequestResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.RequestResetDuration) {
					rl.RequestLastReset = configstoreTables.GetCalendarPeriodStart(*rl.RequestResetDuration, now)
					rl.RequestCurrentUsage = 0
					snapped = true
				}
				if snapped {
					if err := h.configStore.UpdateRateLimit(ctx, rl, tx); err != nil {
						return fmt.Errorf("failed to snap virtual key rate limit %s on calendar-align enable: %w", rl.ID, err)
					}
					snappedRateLimitIDs = append(snappedRateLimitIDs, rl.ID)
				}
				return nil
			}
			if vk.RateLimit != nil {
				if err := snapRL(vk.RateLimit); err != nil {
					return err
				}
			}
			for i := range vkMCs {
				if err := snapRL(vkMCs[i].RateLimit); err != nil {
					return err
				}
			}
		}
		if req.ResetBudgetUsage != nil && *req.ResetBudgetUsage {
			ids, err := resetVKBudgetUsageInTx(tx, vk)
			if err != nil {
				return fmt.Errorf("failed to reset budget usage: %w", err)
			}
			resetBudgetIDs = ids
		}
		if req.MCPConfigs != nil {
			// Check for duplicate MCPClientName values among all configs before processing
			seenMCPClientNames := make(map[string]bool)
			for _, mc := range req.MCPConfigs {
				if seenMCPClientNames[mc.MCPClientName] {
					return &badRequestError{err: fmt.Errorf("duplicate mcp_client_name: %s", mc.MCPClientName)}
				}
				seenMCPClientNames[mc.MCPClientName] = true
			}
			// Get existing MCP configs for comparison
			var existingMCPConfigs []configstoreTables.TableVirtualKeyMCPConfig
			if err := tx.Where("virtual_key_id = ?", vk.ID).Find(&existingMCPConfigs).Error; err != nil {
				return err
			}
			sort.Slice(existingMCPConfigs, func(i, j int) bool { return existingMCPConfigs[i].ID < existingMCPConfigs[j].ID })
			sort.Slice(req.MCPConfigs, func(i, j int) bool {
				if req.MCPConfigs[i].ID == nil && req.MCPConfigs[j].ID != nil {
					return false
				}
				if req.MCPConfigs[i].ID != nil && req.MCPConfigs[j].ID == nil {
					return true
				}
				if req.MCPConfigs[i].ID != nil && req.MCPConfigs[j].ID != nil && *req.MCPConfigs[i].ID != *req.MCPConfigs[j].ID {
					return *req.MCPConfigs[i].ID < *req.MCPConfigs[j].ID
				}
				return req.MCPConfigs[i].MCPClientName < req.MCPConfigs[j].MCPClientName
			})
			// Create maps for easier lookup
			existingMCPConfigsMap := make(map[uint]configstoreTables.TableVirtualKeyMCPConfig)
			for _, config := range existingMCPConfigs {
				existingMCPConfigsMap[config.ID] = config
			}
			requestMCPConfigsMap := make(map[uint]bool)
			// Process new configs: create new ones and update existing ones
			for _, mc := range req.MCPConfigs {
				if err := mc.ToolsToExecute.Validate(); err != nil {
					return &badRequestError{err: fmt.Errorf("invalid tools_to_execute for mcp client %s: %w", mc.MCPClientName, err)}
				}
				if mc.ID == nil {
					mcpClient, err := h.configStore.GetMCPClientByName(ctx, mc.MCPClientName)
					if err != nil {
						return fmt.Errorf("failed to get MCP client: %w", err)
					}
					// Create new MCP config
					if err := h.configStore.CreateVirtualKeyMCPConfig(ctx, &configstoreTables.TableVirtualKeyMCPConfig{
						VirtualKeyID:   vk.ID,
						MCPClientID:    mcpClient.ID,
						ToolsToExecute: mc.ToolsToExecute,
					}, tx); err != nil {
						return err
					}
				} else {
					// Update existing MCP config
					existing, ok := existingMCPConfigsMap[*mc.ID]
					if !ok {
						return fmt.Errorf("MCP config %d does not belong to this virtual key", *mc.ID)
					}
					requestMCPConfigsMap[*mc.ID] = true
					existing.ToolsToExecute = mc.ToolsToExecute
					if err := h.configStore.UpdateVirtualKeyMCPConfig(ctx, &existing, tx); err != nil {
						return err
					}
				}
			}
			// Delete MCP configs that are not in the request
			mcpConfigIDs := make([]uint, 0, len(existingMCPConfigsMap))
			for id := range existingMCPConfigsMap {
				mcpConfigIDs = append(mcpConfigIDs, id)
			}
			sort.Slice(mcpConfigIDs, func(i, j int) bool { return mcpConfigIDs[i] < mcpConfigIDs[j] })
			for _, id := range mcpConfigIDs {
				if !requestMCPConfigsMap[id] {
					if err := h.configStore.DeleteVirtualKeyMCPConfig(ctx, id, tx); err != nil {
						return err
					}
				}
			}
		}

		if rateLimitIDToDelete != "" {
			if err := h.configStore.DeleteRateLimit(ctx, rateLimitIDToDelete, tx); err != nil {
				return err
			}
		}
		sort.Strings(providerBudgetIDsToDelete)
		for _, id := range providerBudgetIDsToDelete {
			if err := h.configStore.DeleteBudget(ctx, id, tx); err != nil && !errors.Is(err, configstore.ErrNotFound) {
				return err
			}
		}
		sort.Strings(providerRateLimitIDsToDelete)
		for _, id := range providerRateLimitIDsToDelete {
			if err := h.configStore.DeleteRateLimit(ctx, id, tx); err != nil && !errors.Is(err, configstore.ErrNotFound) {
				return err
			}
		}

		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, fmt.Sprintf("Failed to update virtual key: %v", err))
			return
		}
		if errors.Is(err, configstore.ErrAlreadyExists) {
			SendError(ctx, 409, "A virtual key with this name already exists")
			return
		}
		SendError(ctx, 500, fmt.Sprintf("Failed to update virtual key: %v", err))
		return
	}
	// Load relationships for response
	preloadedVk, err := h.configStore.GetVirtualKey(ctx, vk.ID)
	if err != nil {
		logger.Error("failed to load relationships for updated VK: %v", err)
		preloadedVk = vk
	}
	if len(resetBudgetIDs) > 0 {
		// Live counters win over DB values on reload, so they must be zeroed first.
		if resetter, ok := h.governanceManager.(budgetUsageResetter); ok {
			if err := resetter.ResetBudgetUsageInMemory(ctx, resetBudgetIDs); err != nil {
				logger.Error("failed to reset in-memory budget usage for VK %s: %v", vk.ID, err)
			}
		}
	}
	h.snapLiveUsageToCalendar(ctx, snappedBudgetIDs, snappedRateLimitIDs)
	// Reverse-map governance from VK-scoped model configs for display.
	h.hydrateVKGovernance(ctx, preloadedVk)
	if _, err := h.governanceManager.ReloadVirtualKey(ctx, vk.ID); err != nil {
		// Should never happen but just in case
		logger.Error("failed to reload virtual key after update: %v", err)
		SendError(ctx, 500, "Virtual key updated in database but failed to reload in-memory state")
		return
	}

	// Per-user credential reconciliation when the VK's MCP allowlist
	// changed. Mirrors the AP-propagation path: enterprise orphans /
	// reactivates credentials keyed to this VK (vk-keyed creds) and to the
	// VK's owner (user-keyed creds) against the new effective allowlist
	// (explicit rows âˆª MCPs with AllowOnAllVirtualKeys=true). OSS no-ops.
	if req.MCPConfigs != nil && h.configStore != nil {
		if err := h.configStore.ReconcileOauthAfterVKChange(ctx, vk.ID); err != nil {
			logger.Error("reconcile OAuth credentials after VK %s update failed: %v", vk.ID, err)
		}
		if err := h.configStore.ReconcileMCPHeadersAfterVKChange(ctx, vk.ID); err != nil {
			logger.Error("reconcile per-user-headers credentials after VK %s update failed: %v", vk.ID, err)
		}
	}

	SendJSON(ctx, map[string]interface{}{
		"message":     "Virtual key updated successfully",
		"virtual_key": preloadedVk,
	})
}

func (h *GovernanceHandler) rotateVirtualKeyByID(ctx context.Context, vkID string) (*configstoreTables.TableVirtualKey, error) {
	vk, err := h.configStore.GetVirtualKey(ctx, vkID)
	if err != nil {
		return nil, err
	}
	oldValue := vk.Value.GetValue()
	vk.Value = *schemas.NewSecretVar(governance.GenerateVirtualKey())
	if vk.Value.GetValue() == oldValue {
		return nil, fmt.Errorf("generated virtual key matched existing value")
	}
	if err := h.configStore.UpdateVirtualKey(ctx, vk); err != nil {
		return nil, err
	}
	if _, err := h.governanceManager.ReloadVirtualKey(ctx, vk.ID); err != nil {
		return nil, fmt.Errorf("virtual key rotated in database but failed to reload in-memory state: %w", err)
	}
	// Hydrate a fresh copy for the response; the reloaded object backs live in-memory state.
	responseVk, err := h.configStore.GetVirtualKey(ctx, vk.ID)
	if err != nil {
		return nil, err
	}
	h.hydrateVKGovernance(ctx, responseVk)
	return responseVk, nil
}

// rotateVirtualKey handles POST /api/governance/virtual-keys/{vk_id}/rotate - Rotate only the virtual key value
func (h *GovernanceHandler) rotateVirtualKey(ctx *fasthttp.RequestCtx) {
	vkID := ctx.UserValue("vk_id").(string)
	if !h.callerCanModifyVK(ctx, vkID) {
		return
	}
	preloadedVk, err := h.rotateVirtualKeyByID(ctx, vkID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Virtual key not found")
			return
		}
		logger.Error("failed to rotate virtual key: %v", err)
		SendError(ctx, 500, fmt.Sprintf("Failed to rotate virtual key: %v", err))
		return
	}
	SendJSON(ctx, map[string]interface{}{
		"message":     "Virtual key rotated successfully",
		"virtual_key": preloadedVk,
	})
}

// rotateVirtualKeys handles POST /api/governance/virtual-keys/rotate - Rotate multiple virtual key values
func (h *GovernanceHandler) rotateVirtualKeys(ctx *fasthttp.RequestCtx) {
	var req BulkRotateVirtualKeysRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	if len(req.IDs) == 0 {
		SendError(ctx, 400, "At least one virtual key ID is required")
		return
	}

	seen := make(map[string]struct{}, len(req.IDs))
	ids := make([]string, 0, len(req.IDs))
	for _, id := range req.IDs {
		id = strings.TrimSpace(id)
		if id == "" {
			SendError(ctx, 400, "Virtual key ID cannot be empty")
			return
		}
		if _, exists := seen[id]; exists {
			continue
		}
		seen[id] = struct{}{}
		ids = append(ids, id)
	}

	allowedVKs, filterVKs := h.allowedVKIDsForCaller(ctx)
	rotated := make([]*configstoreTables.TableVirtualKey, 0, len(ids))
	failures := make(map[string]string)
	for _, id := range ids {
		if filterVKs && !allowedVKs[id] {
			failures[id] = "Virtual key not found"
			continue
		}
		vk, err := h.rotateVirtualKeyByID(ctx, id)
		if err != nil {
			if errors.Is(err, configstore.ErrNotFound) {
				failures[id] = "virtual key not found"
			} else {
				failures[id] = err.Error()
			}
			logger.Error("failed to rotate virtual key %s: %v", id, err)
			continue
		}
		rotated = append(rotated, vk)
	}

	response := map[string]interface{}{
		"message":      "Virtual keys rotated successfully",
		"virtual_keys": rotated,
	}
	if len(failures) > 0 {
		response["errors"] = failures
	}
	if len(rotated) == 0 {
		response["message"] = "Failed to rotate virtual keys"
		SendJSONWithStatus(ctx, response, 500)
		return
	}
	SendJSON(ctx, response)
}

// deleteVirtualKey handles DELETE /api/governance/virtual-keys/{vk_id} - Delete a virtual key
func (h *GovernanceHandler) deleteVirtualKey(ctx *fasthttp.RequestCtx) {
	vkID := ctx.UserValue("vk_id").(string)
	if !h.callerCanModifyVK(ctx, vkID) {
		return
	}
	// Fetch the virtual key from the database to get the budget and rate limit
	vk, err := h.configStore.GetVirtualKey(ctx, vkID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Virtual key not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve virtual key")
		return
	}
	// Deleting key from database
	if err := h.configStore.DeleteVirtualKey(ctx, vkID); err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Virtual key not found")
			return
		}
		logger.Error("failed to delete virtual key: %v", err)
		SendError(ctx, 500, "Failed to delete virtual key")
		return
	}
	// Removing key from in-memory store
	err = h.governanceManager.RemoveVirtualKey(ctx, vk.ID)
	if err != nil {
		// But we ignore this error because its not
		logger.Error("failed to remove virtual key: %v", err)
	}
	SendJSON(ctx, map[string]interface{}{
		"message": "Virtual key deleted successfully",
	})
}

// Team CRUD Operations

func (h *GovernanceHandler) overlayLiveTeamGovernance(ctx context.Context, teams []configstoreTables.TableTeam) {
	if h.governanceManager == nil || len(teams) == 0 {
		return
	}
	data := h.governanceManager.GetGovernanceData(ctx)
	if data == nil {
		return
	}
	for i := range teams {
		teams[i].Budgets = cloneAndOverlayBudgets(teams[i].Budgets, data.Budgets)
		teams[i].RateLimit = cloneAndOverlayRateLimit(teams[i].RateLimit, data.RateLimits)
	}
}

func (h *GovernanceHandler) overlaySingleTeamGovernance(ctx context.Context, team *configstoreTables.TableTeam) {
	if h.governanceManager == nil || team == nil {
		return
	}
	data := h.governanceManager.GetGovernanceData(ctx)
	if data == nil {
		return
	}
	team.Budgets = cloneAndOverlayBudgets(team.Budgets, data.Budgets)
	team.RateLimit = cloneAndOverlayRateLimit(team.RateLimit, data.RateLimits)
}

func (h *GovernanceHandler) overlayLiveCustomerGovernance(ctx context.Context, customers []configstoreTables.TableCustomer) {
	if h.governanceManager == nil || len(customers) == 0 {
		return
	}
	data := h.governanceManager.GetGovernanceData(ctx)
	if data == nil {
		return
	}
	for i := range customers {
		customers[i].Budgets = cloneAndOverlayBudgets(customers[i].Budgets, data.Budgets)
		customers[i].RateLimit = cloneAndOverlayRateLimit(customers[i].RateLimit, data.RateLimits)
	}
}

func (h *GovernanceHandler) overlaySingleCustomerGovernance(ctx context.Context, customer *configstoreTables.TableCustomer) {
	if h.governanceManager == nil || customer == nil {
		return
	}
	data := h.governanceManager.GetGovernanceData(ctx)
	if data == nil {
		return
	}
	customer.Budgets = cloneAndOverlayBudgets(customer.Budgets, data.Budgets)
	customer.RateLimit = cloneAndOverlayRateLimit(customer.RateLimit, data.RateLimits)
}

// getTeams handles GET /api/governance/teams - Get all teams
func (h *GovernanceHandler) getTeams(ctx *fasthttp.RequestCtx) {
	customerID := string(ctx.QueryArgs().Peek("customer_id"))

	// Check for pagination parameters
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))
	search := string(ctx.QueryArgs().Peek("search"))

	if limitStr != "" || offsetStr != "" || search != "" {
		limit, _ := strconv.Atoi(limitStr)
		offset, _ := strconv.Atoi(offsetStr)
		limit, offset = ClampPaginationParams(limit, offset)
		teams, totalCount, err := h.configStore.GetTeamsPaginated(ctx, configstore.TeamsQueryParams{
			Limit:      limit,
			Offset:     offset,
			Search:     search,
			CustomerID: customerID,
		})
		if err != nil {
			logger.Error("failed to retrieve teams: %v", err)
			SendError(ctx, 500, fmt.Sprintf("Failed to retrieve teams: %v", err))
			return
		}
		if teams == nil {
			teams = []configstoreTables.TableTeam{}
		}
		h.overlayLiveTeamGovernance(ctx, teams)
		SendJSON(ctx, map[string]interface{}{
			"teams":       teams,
			"count":       len(teams),
			"total_count": totalCount,
			"limit":       limit,
			"offset":      offset,
		})
		return
	}

	// Non-paginated path: return all teams
	teams, err := h.configStore.GetTeams(ctx, customerID)
	if err != nil {
		logger.Error("failed to retrieve teams: %v", err)
		SendError(ctx, 500, fmt.Sprintf("Failed to retrieve teams: %v", err))
		return
	}
	if teams == nil {
		teams = []configstoreTables.TableTeam{}
	}
	h.overlayLiveTeamGovernance(ctx, teams)
	SendJSON(ctx, map[string]interface{}{
		"teams":       teams,
		"count":       len(teams),
		"total_count": len(teams),
		"limit":       len(teams),
		"offset":      0,
	})
}

// createTeam handles POST /api/governance/teams - Create a new team
func (h *GovernanceHandler) createTeam(ctx *fasthttp.RequestCtx) {
	var req CreateTeamRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	// Validate required fields
	if req.Name == "" {
		SendError(ctx, 400, "Team name is required")
		return
	}
	// Validate rate limit if provided
	if req.RateLimit != nil {
		rateLimit := configstoreTables.TableRateLimit{
			TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
			TokenResetDuration:   req.RateLimit.TokenResetDuration,
			RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
			RequestResetDuration: req.RateLimit.RequestResetDuration,
		}
		if err := validateRateLimit(&rateLimit); err != nil {
			SendError(ctx, 400, fmt.Sprintf("Invalid rate limit: %s", err.Error()))
			return
		}
	}
	// The business unit must exist and belong to the team's customer.
	requestedBU := strPtrValue(req.BusinessUnitID)
	if requestedBU != "" {
		ws, _ := configstore.AsWorkspaceStore(h.configStore)
		if _, err := validateTeamBusinessUnitTarget(ctx, ws, req.Name, strPtrValue(req.CustomerID), requestedBU); err != nil {
			status, msg := businessUnitLinkStatus(err)
			SendError(ctx, status, msg)
			return
		}
	}
	// Creating team in database
	var team configstoreTables.TableTeam
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		teamLimits := requestedLimitsByPeriod(req.Budgets)
		if req.CustomerID != nil && *req.CustomerID != "" && len(req.Budgets) > 0 {
			if err := h.checkCustomerBudgetAllocationWithTx(ctx, tx, *req.CustomerID, "", teamLimits, nil); err != nil {
				return err
			}
		}
		if requestedBU != "" && len(req.Budgets) > 0 {
			if err := h.checkTeamsUnderBUWithTx(ctx, tx, requestedBU, "", teamLimits, nil); err != nil {
				return err
			}
		}
		team = configstoreTables.TableTeam{
			ID:              uuid.NewString(),
			Name:            req.Name,
			CustomerID:      req.CustomerID,
			BusinessUnitID:  req.BusinessUnitID,
			CalendarAligned: req.CalendarAligned,
		}
		if req.RateLimit != nil {
			rateLimit := configstoreTables.TableRateLimit{
				ID:                   uuid.NewString(),
				TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
				TokenResetDuration:   req.RateLimit.TokenResetDuration,
				RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
				RequestResetDuration: req.RateLimit.RequestResetDuration,
				TokenLastReset:       rateLimitLastReset(req.CalendarAligned, req.RateLimit.TokenResetDuration),
				RequestLastReset:     rateLimitLastReset(req.CalendarAligned, req.RateLimit.RequestResetDuration),
			}
			if err := h.configStore.CreateRateLimit(ctx, &rateLimit, tx); err != nil {
				return err
			}
			team.RateLimitID = &rateLimit.ID
		}
		// Team row must exist before child budgets (FK on governance_budgets.team_id)
		if err := h.configStore.CreateTeam(ctx, &team, tx); err != nil {
			return err
		}
		// Create owned multi-budgets; enforce unique reset_duration per team
		seenDurations := make(map[string]bool)
		for _, b := range req.Budgets {
			if b.MaxLimit < 0 {
				return &badRequestError{err: fmt.Errorf("budget max_limit cannot be negative: %.2f", b.MaxLimit)}
			}
			if _, err := configstoreTables.ParseDuration(b.ResetDuration); err != nil {
				return &badRequestError{err: fmt.Errorf("invalid reset duration format: %s", b.ResetDuration)}
			}
			if seenDurations[b.ResetDuration] {
				return &badRequestError{err: fmt.Errorf("duplicate reset_duration in budgets: %s", b.ResetDuration)}
			}
			seenDurations[b.ResetDuration] = true
			budget := configstoreTables.TableBudget{
				ID:            uuid.NewString(),
				MaxLimit:      b.MaxLimit,
				ResetDuration: b.ResetDuration,
				LastReset:     budgetLastReset(team.CalendarAligned, b.ResetDuration),
				CurrentUsage:  0,
				TeamID:        &team.ID,
			}
			if err := validateBudget(&budget); err != nil {
				return err
			}
			if err := h.configStore.CreateBudget(ctx, &budget, tx); err != nil {
				return err
			}
			team.Budgets = append(team.Budgets, budget)
		}
		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, err.Error())
			return
		}
		if errors.Is(err, configstore.ErrAlreadyExists) {
			SendError(ctx, 409, "A team with this name already exists")
			return
		}
		logger.Error("failed to create team: %v", err)
		SendError(ctx, 500, "failed to create team")
		return
	}
	// Reloading team from in-memory store
	preloadedTeam, err := h.governanceManager.ReloadTeam(ctx, team.ID)
	if err != nil {
		logger.Error("failed to reload team: %v", err)
		preloadedTeam = &team
	}
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnTeamCreated(ctx, &team)
	}
	if requestedBU != "" {
		h.syncTeamBusinessUnit(ctx, team.ID, requestedBU)
	}
	SendJSON(ctx, map[string]interface{}{
		"message": "Team created successfully",
		"team":    preloadedTeam,
	})
}

// syncTeamBusinessUnit puts the team into buID's team list (and out of any other BU), so
// the BU budgets and log stamping, which read the BU team lists, match the team's
// business_unit_id. Empty buID removes the team from every BU.
func (h *GovernanceHandler) syncTeamBusinessUnit(ctx context.Context, teamID, buID string) {
	ws, ok := configstore.AsWorkspaceStore(h.configStore)
	if !ok || ws == nil {
		return
	}
	businessUnitWriteMu.Lock()
	left, joined, err := moveTeamToBusinessUnit(ctx, ws, h.configStore, teamID, buID)
	businessUnitWriteMu.Unlock()
	if err != nil {
		logger.Error("failed to sync business unit of team %s: %v", teamID, err)
	}
	if reloader, ok := h.governanceManager.(interface{ ReloadBusinessUnitTeamIndex(context.Context) }); ok {
		reloader.ReloadBusinessUnitTeamIndex(ctx)
	}
	if h.promptLifecycle != nil {
		for _, old := range left {
			_ = h.promptLifecycle.OnTeamRemovedFromBusinessUnit(ctx, teamID, old)
		}
		if joined {
			_ = h.promptLifecycle.OnTeamAssignedToBusinessUnit(ctx, teamID, buID)
		}
	}
}

// getTeam handles GET /api/governance/teams/{team_id} - Get a specific team
func (h *GovernanceHandler) getTeam(ctx *fasthttp.RequestCtx) {
	// The router matches on the raw (percent-encoded) path, so SCIM/IdP-synced team
	// IDs containing spaces or other URL-sensitive characters arrive still encoded.
	teamID, err := url.PathUnescape(ctx.UserValue("team_id").(string))
	if err != nil {
		SendError(ctx, 400, "Invalid team ID encoding")
		return
	}
	team, err := h.configStore.GetTeam(ctx, teamID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Team not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve team")
		return
	}
	h.overlaySingleTeamGovernance(ctx, team)
	SendJSON(ctx, map[string]interface{}{
		"team": team,
	})
}

// updateTeam handles PUT /api/governance/teams/{team_id} - Update a team
func (h *GovernanceHandler) updateTeam(ctx *fasthttp.RequestCtx) {
	// The router matches on the raw (percent-encoded) path, so SCIM/IdP-synced team
	// IDs containing spaces or other URL-sensitive characters arrive still encoded.
	teamID, err := url.PathUnescape(ctx.UserValue("team_id").(string))
	if err != nil {
		SendError(ctx, 400, "Invalid team ID encoding")
		return
	}

	var req UpdateTeamRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	// Fetching team from database
	team, err := h.configStore.GetTeam(ctx, teamID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Team not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve team")
		return
	}

	oldTeamName := team.Name
	oldCustomerID := team.CustomerID
	var snappedBudgetIDs, snappedRateLimitIDs []string

	targetCustomerID := ""
	if team.CustomerID != nil {
		targetCustomerID = *team.CustomerID
	}
	if req.CustomerID != nil {
		targetCustomerID = *req.CustomerID
	}
	customerChanged := oldCustomerID == nil && targetCustomerID != "" || oldCustomerID != nil && *oldCustomerID != targetCustomerID
	if targetCustomerID != "" && customerChanged {
		if ws, ok := configstore.AsWorkspaceStore(h.configStore); ok && ws != nil {
			members, err := ws.ListTeamMembers(ctx, team.ID)
			if err != nil {
				SendError(ctx, 500, "Failed to check team members")
				return
			}
			for _, m := range members {
				other, err := h.conflictingCustomerTeam(ctx, ws, m.UserID, targetCustomerID, team.ID)
				if err != nil {
					SendError(ctx, 500, "Failed to check team members")
					return
				}
				if other != "" {
					SendError(ctx, 409, fmt.Sprintf(
						"A member of this team is also in team %q under that customer. A user can belong to only one team — remove them from the other team first.",
						other))
					return
				}
			}
		}
	}

	// Business unit link: the new BU must exist and match the team's customer; when only the
	// customer changes, the team's current BU must still match it.
	if ws, ok := configstore.AsWorkspaceStore(h.configStore); ok && ws != nil {
		teamName := team.Name
		if req.Name != nil && strings.TrimSpace(*req.Name) != "" {
			teamName = *req.Name
		}
		if req.BusinessUnitID != nil {
			if _, err := validateTeamBusinessUnitTarget(ctx, ws, teamName, targetCustomerID, strPtrValue(req.BusinessUnitID)); err != nil {
				status, msg := businessUnitLinkStatus(err)
				SendError(ctx, status, msg)
				return
			}
		} else if customerChanged && targetCustomerID != "" {
			current, err := businessUnitsOfTeam(ctx, ws, team.ID)
			if err != nil {
				SendError(ctx, 500, "Failed to check the team's business unit")
				return
			}
			for i := range current {
				if msg := teamBusinessUnitCustomerConflict(teamName, targetCustomerID, &current[i]); msg != "" {
					SendError(ctx, 409, msg+" Remove the team from that business unit first.")
					return
				}
			}
		}
	}

	// Updating team in database
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		// Re-load locked team row and check customer budget allocation atomically inside the transaction.
		var lockedTeam configstoreTables.TableTeam
		if err := dbForUpdate(tx.WithContext(ctx)).Preload("Budgets").Preload("RateLimit").First(&lockedTeam, "id = ?", teamID).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return configstore.ErrNotFound
			}
			return err
		}
		team = &lockedTeam
		teamLimits := budgetLimitsByPeriod(team.Budgets)
		if req.Budgets != nil {
			teamLimits = requestedLimitsByPeriod(req.Budgets)
		}
		if targetCustomerID != "" && (req.Budgets != nil || customerChanged) {
			if err := h.checkCustomerBudgetAllocationWithTx(ctx, tx, targetCustomerID, team.ID, teamLimits, nil); err != nil {
				return err
			}
		}
		targetBU := strPtrValue(team.BusinessUnitID)
		if req.BusinessUnitID != nil {
			targetBU = strPtrValue(req.BusinessUnitID)
		}
		buChanged := strPtrValue(team.BusinessUnitID) != targetBU
		if targetBU != "" && (req.Budgets != nil || buChanged) {
			if err := h.checkTeamsUnderBUWithTx(ctx, tx, targetBU, team.ID, teamLimits, nil); err != nil {
				return err
			}
		}
		if req.Budgets != nil {
			if err := h.checkUsersUnderTeam(ctx, team.ID, "", 0, teamLimits, false); err != nil {
				return err
			}
		}
		// Track rate-limit ID to delete after updating the team (to avoid FK constraint)
		var rateLimitIDToDelete string

		// Update fields if provided
		if req.Name != nil {
			team.Name = *req.Name
		}
		if req.CustomerID != nil {
			if *req.CustomerID == "" {
				team.CustomerID = nil
			} else {
				team.CustomerID = req.CustomerID
			}
		}
		if req.BusinessUnitID != nil {
			if *req.BusinessUnitID == "" {
				team.BusinessUnitID = nil
			} else {
				team.BusinessUnitID = req.BusinessUnitID
			}
		}
		// Resolve team-level calendar alignment for this update:
		//   - explicit team-level field wins (req.CalendarAligned != nil)
		//   - else leave existing team.CalendarAligned untouched
		wasCalendarAligned := team.CalendarAligned
		if req.CalendarAligned != nil {
			team.CalendarAligned = *req.CalendarAligned
		}
		calendarAlignmentJustEnabled := !wasCalendarAligned && team.CalendarAligned
		// Snap-to-calendar-period happens after budget/rate-limit reconciliation
		// below, so combined `calendar_aligned + budgets/rate_limit` updates see
		// the final persisted state.

		// Multi-budget reconciliation: match by reset_duration, preserve usage on update,
		// create new budgets for new durations, delete unmatched existing budgets.
		// Mirrors VK multi-budget handling above.
		if req.Budgets != nil {
			// Validate incoming budgets
			seenDurations := make(map[string]bool)
			for _, b := range req.Budgets {
				if b.MaxLimit < 0 {
					return &badRequestError{err: fmt.Errorf("budget max_limit cannot be negative: %.2f", b.MaxLimit)}
				}
				if _, err := configstoreTables.ParseDuration(b.ResetDuration); err != nil {
					return &badRequestError{err: fmt.Errorf("invalid reset duration format: %s", b.ResetDuration)}
				}
				if seenDurations[b.ResetDuration] {
					return &badRequestError{err: fmt.Errorf("duplicate reset_duration in budgets: %s", b.ResetDuration)}
				}
				seenDurations[b.ResetDuration] = true
			}

			existingByDuration := make(map[string]configstoreTables.TableBudget)
			for _, existing := range team.Budgets {
				existingByDuration[existing.ResetDuration] = existing
			}

			var reconciledBudgets []configstoreTables.TableBudget
			matchedIDs := make(map[string]bool)
			for _, b := range req.Budgets {
				if existing, found := existingByDuration[b.ResetDuration]; found {
					existing.MaxLimit = b.MaxLimit
					// LastReset / CurrentUsage are preserved on update; if calendar
					// alignment was just enabled in this request, the post-reconciliation
					// snap block below resets them.
					if err := validateBudget(&existing); err != nil {
						return err
					}
					if err := h.configStore.UpdateBudget(ctx, &existing, tx); err != nil {
						return err
					}
					reconciledBudgets = append(reconciledBudgets, existing)
					matchedIDs[existing.ID] = true
				} else {
					budget := configstoreTables.TableBudget{
						ID:            uuid.NewString(),
						MaxLimit:      b.MaxLimit,
						ResetDuration: b.ResetDuration,
						LastReset:     budgetLastReset(team.CalendarAligned, b.ResetDuration),
						CurrentUsage:  0,
						TeamID:        &team.ID,
					}
					if err := validateBudget(&budget); err != nil {
						return err
					}
					if err := h.configStore.CreateBudget(ctx, &budget, tx); err != nil {
						return err
					}
					reconciledBudgets = append(reconciledBudgets, budget)
				}
			}
			// Delete budgets that are no longer present
			for _, existing := range team.Budgets {
				if !matchedIDs[existing.ID] {
					if err := h.configStore.DeleteBudget(ctx, existing.ID, tx); err != nil {
						return fmt.Errorf("failed to delete removed team budget: %w", err)
					}
				}
			}
			team.Budgets = reconciledBudgets
		}
		// Handle rate limit updates
		if req.RateLimit != nil {
			// Check if rate limit values are empty - means remove rate limit (reset durations don't matter)
			rateLimitIsEmpty := req.RateLimit.TokenMaxLimit == nil && req.RateLimit.RequestMaxLimit == nil
			if rateLimitIsEmpty {
				// Mark rate limit for deletion after FK is removed
				if team.RateLimitID != nil {
					rateLimitIDToDelete = *team.RateLimitID
					team.RateLimitID = nil
					team.RateLimit = nil
				}
			} else if team.RateLimitID != nil {
				// Update existing rate limit
				rateLimit := configstoreTables.TableRateLimit{}
				if err := tx.First(&rateLimit, "id = ?", *team.RateLimitID).Error; err != nil {
					return err
				}
				rateLimit.TokenMaxLimit = req.RateLimit.TokenMaxLimit
				rateLimit.TokenResetDuration = req.RateLimit.TokenResetDuration
				rateLimit.RequestMaxLimit = req.RateLimit.RequestMaxLimit
				rateLimit.RequestResetDuration = req.RateLimit.RequestResetDuration
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.UpdateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				team.RateLimit = &rateLimit
			} else {
				// Create new rate limit
				rateLimit := configstoreTables.TableRateLimit{
					ID:                   uuid.NewString(),
					TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
					TokenResetDuration:   req.RateLimit.TokenResetDuration,
					RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
					RequestResetDuration: req.RateLimit.RequestResetDuration,
					TokenLastReset:       time.Now(),
					RequestLastReset:     time.Now(),
				}
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.CreateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				team.RateLimitID = &rateLimit.ID
				team.RateLimit = &rateLimit
			}
		}
		// Snap budgets and rate limit to the current calendar period when calendar
		// alignment transitions false -> true in this request. Runs after budget/
		// rate-limit reconciliation so both the standalone-toggle and the combined
		// (toggle + budgets/rate_limit in the same request) cases are covered, and
		// only fires once per transition.
		if calendarAlignmentJustEnabled {
			now := time.Now()
			for i := range team.Budgets {
				b := &team.Budgets[i]
				if !configstoreTables.IsCalendarAlignableDuration(b.ResetDuration) {
					continue
				}
				b.LastReset = configstoreTables.GetCalendarPeriodStart(b.ResetDuration, now)
				b.CurrentUsage = 0
				if err := h.configStore.UpdateBudget(ctx, b, tx); err != nil {
					return fmt.Errorf("failed to snap team budget %s on calendar-align enable: %w", b.ID, err)
				}
				snappedBudgetIDs = append(snappedBudgetIDs, b.ID)
			}
			if team.RateLimit != nil {
				rl := team.RateLimit
				snapped := false
				if rl.TokenResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.TokenResetDuration) {
					rl.TokenLastReset = configstoreTables.GetCalendarPeriodStart(*rl.TokenResetDuration, now)
					rl.TokenCurrentUsage = 0
					snapped = true
				}
				if rl.RequestResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.RequestResetDuration) {
					rl.RequestLastReset = configstoreTables.GetCalendarPeriodStart(*rl.RequestResetDuration, now)
					rl.RequestCurrentUsage = 0
					snapped = true
				}
				if snapped {
					if err := h.configStore.UpdateRateLimit(ctx, rl, tx); err != nil {
						return fmt.Errorf("failed to snap team rate limit on calendar-align enable: %w", err)
					}
					snappedRateLimitIDs = append(snappedRateLimitIDs, rl.ID)
				}
			}
		}
		if err := h.configStore.UpdateTeam(ctx, team, tx); err != nil {
			return err
		}

		// Now that FK references are removed, delete the orphaned rate limit.
		// Budgets are reconciled above (deletion of unmatched rows happens inside
		// the reconciliation loop), so nothing to clean up here.
		if rateLimitIDToDelete != "" {
			if err := tx.Delete(&configstoreTables.TableRateLimit{}, "id = ?", rateLimitIDToDelete).Error; err != nil {
				return err
			}
		}

		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, err.Error())
			return
		}
		if errors.Is(err, configstore.ErrAlreadyExists) {
			SendError(ctx, 409, "A team with this name already exists")
			return
		}
		logger.Error("failed to update team: %v", err)
		SendError(ctx, 500, "Failed to update team")
		return
	}
	h.snapLiveUsageToCalendar(ctx, snappedBudgetIDs, snappedRateLimitIDs)
	// Reloading team from in-memory store
	preloadedTeam, err := h.governanceManager.ReloadTeam(ctx, team.ID)
	if err != nil {
		logger.Error("failed to reload team: %v", err)
		preloadedTeam = team
	}
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnTeamUpdated(ctx, team, oldTeamName, oldCustomerID)
	}
	if req.BusinessUnitID != nil {
		h.syncTeamBusinessUnit(ctx, team.ID, strPtrValue(req.BusinessUnitID))
	}
	SendJSON(ctx, map[string]interface{}{
		"message": "Team updated successfully",
		"team":    preloadedTeam,
	})
}

// deleteTeam handles DELETE /api/governance/teams/{team_id} - Delete a team
func (h *GovernanceHandler) deleteTeam(ctx *fasthttp.RequestCtx) {
	// The router matches on the raw (percent-encoded) path, so SCIM/IdP-synced team
	// IDs containing spaces or other URL-sensitive characters arrive still encoded.
	teamID, err := url.PathUnescape(ctx.UserValue("team_id").(string))
	if err != nil {
		SendError(ctx, 400, "Invalid team ID encoding")
		return
	}
	team, err := h.configStore.GetTeam(ctx, teamID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Team not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve team")
		return
	}
	// The prompt hook needs the memberships, which DeleteTeam removes: snapshot them first and
	// run the hook only after the delete succeeds, so a failed delete leaves prompts untouched.
	var members []configstoreTables.TableTeamMember
	if h.promptLifecycle != nil {
		members = h.promptLifecycle.TeamMembersSnapshot(ctx, team.ID)
	}
	// Database first: if it fails the team keeps being enforced from memory.
	if err := h.configStore.DeleteTeam(ctx, teamID); err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Team not found")
			return
		}
		SendError(ctx, 500, "Failed to delete team")
		return
	}
	// Drop Browser AI Target Domains / Guard Rules / Browser Settings scoped to this team.
	purgeBrowserAIGovernanceScope(ctx, h.configStore.DB(), "team", teamID)
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnTeamDeletedWithMembers(ctx, team, members); err != nil {
			logger.Error("failed to archive Prompt Repository folder of deleted team %s: %v", team.ID, err)
		}
	}
	if err := h.governanceManager.RemoveTeam(ctx, team.ID); err != nil {
		logger.Error("failed to remove team: %v", err)
	}
	removeRBACScopeGrant(ctx, h.configStore, rbacScopeTeam, teamID)
	if reloader, ok := h.governanceManager.(interface{ ReloadBusinessUnitTeamIndex(context.Context) }); ok {
		reloader.ReloadBusinessUnitTeamIndex(ctx)
	}
	SendJSON(ctx, map[string]interface{}{
		"message": "Team deleted successfully",
	})
}

// Customer CRUD Operations

// getCustomers handles GET /api/governance/customers - Get all customers
func (h *GovernanceHandler) getCustomers(ctx *fasthttp.RequestCtx) {
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))
	search := string(ctx.QueryArgs().Peek("search"))

	if limitStr != "" || offsetStr != "" || search != "" {
		limit, _ := strconv.Atoi(limitStr)
		offset, _ := strconv.Atoi(offsetStr)
		limit, offset = ClampPaginationParams(limit, offset)
		customers, totalCount, err := h.configStore.GetCustomersPaginated(ctx, configstore.CustomersQueryParams{
			Limit:  limit,
			Offset: offset,
			Search: search,
		})
		if err != nil {
			logger.Error("failed to retrieve customers: %v", err)
			SendError(ctx, 500, "failed to retrieve customers")
			return
		}
		if customers == nil {
			customers = []configstoreTables.TableCustomer{}
		}
		h.overlayLiveCustomerGovernance(ctx, customers)
		SendJSON(ctx, map[string]interface{}{
			"customers":   customers,
			"count":       len(customers),
			"total_count": totalCount,
			"limit":       limit,
			"offset":      offset,
		})
		return
	}

	customers, err := h.configStore.GetCustomers(ctx)
	if err != nil {
		logger.Error("failed to retrieve customers: %v", err)
		SendError(ctx, 500, "failed to retrieve customers")
		return
	}
	if customers == nil {
		customers = []configstoreTables.TableCustomer{}
	}
	h.overlayLiveCustomerGovernance(ctx, customers)
	SendJSON(ctx, map[string]interface{}{
		"customers":   customers,
		"count":       len(customers),
		"total_count": len(customers),
		"limit":       len(customers),
		"offset":      0,
	})
}

// createCustomer handles POST /api/governance/customers - Create a new customer
func (h *GovernanceHandler) createCustomer(ctx *fasthttp.RequestCtx) {
	var req CreateCustomerRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	if len(req.Budgets) > 0 && req.Budget != nil {
		SendError(ctx, 400, "only one of 'budget' or 'budgets' may be set")
		return
	}
	// Validate required fields
	if req.Name == "" {
		SendError(ctx, 400, "Customer name is required")
		return
	}
	// Validate rate limit if provided
	if req.RateLimit == nil || req.RateLimit.TokenMaxLimit == nil || req.RateLimit.RequestMaxLimit == nil {
		SendError(ctx, 400, "Maximum tokens and maximum requests are required")
		return
	}
	if req.RateLimit != nil {
		rateLimit := configstoreTables.TableRateLimit{
			TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
			TokenResetDuration:   req.RateLimit.TokenResetDuration,
			RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
			RequestResetDuration: req.RateLimit.RequestResetDuration,
		}
		if err := validateRateLimit(&rateLimit); err != nil {
			SendError(ctx, 400, fmt.Sprintf("Invalid rate limit: %s", err.Error()))
			return
		}
	}
	// Coerce legacy singular budget into the multi-budget slice.
	budgetRequests := req.Budgets
	if len(budgetRequests) == 0 && req.Budget != nil {
		budgetRequests = []CreateBudgetRequest{{
			MaxLimit:      req.Budget.MaxLimit,
			ResetDuration: req.Budget.ResetDuration,
		}}
	}
	if len(budgetRequests) == 0 {
		SendError(ctx, 400, "Budget is required")
		return
	}
	var customer configstoreTables.TableCustomer
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		customer = configstoreTables.TableCustomer{
			ID:              uuid.NewString(),
			Name:            req.Name,
			CalendarAligned: req.CalendarAligned,
		}
		if err := h.configStore.CreateCustomer(ctx, &customer, tx); err != nil {
			return err
		}
		if len(budgetRequests) > 0 {
			if err := h.reconcileCustomerBudgets(ctx, tx, &customer, budgetRequests); err != nil {
				return err
			}
		}
		if req.RateLimit != nil {
			rateLimit := configstoreTables.TableRateLimit{
				ID:                   uuid.NewString(),
				TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
				TokenResetDuration:   req.RateLimit.TokenResetDuration,
				RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
				RequestResetDuration: req.RateLimit.RequestResetDuration,
				TokenLastReset:       rateLimitLastReset(customer.CalendarAligned, req.RateLimit.TokenResetDuration),
				RequestLastReset:     rateLimitLastReset(customer.CalendarAligned, req.RateLimit.RequestResetDuration),
			}
			if err := h.configStore.CreateRateLimit(ctx, &rateLimit, tx); err != nil {
				return err
			}
			customer.RateLimitID = &rateLimit.ID
			if err := h.configStore.UpdateCustomer(ctx, &customer, tx); err != nil {
				return err
			}
		}
		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, err.Error())
			return
		}
		if errors.Is(err, configstore.ErrAlreadyExists) {
			SendError(ctx, 409, "A customer with this name already exists")
			return
		}
		SendError(ctx, 500, "failed to create customer")
		return
	}
	preloadedCustomer, err := h.governanceManager.ReloadCustomer(ctx, customer.ID)
	if err != nil {
		logger.Error("failed to reload customer: %v", err)
		preloadedCustomer = &customer
	}
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnCustomerCreated(ctx, &customer)
	}
	SendJSON(ctx, map[string]interface{}{
		"message":  "Customer created successfully",
		"customer": preloadedCustomer,
	})
}

// getCustomer handles GET /api/governance/customers/{customer_id} - Get a specific customer
func (h *GovernanceHandler) getCustomer(ctx *fasthttp.RequestCtx) {
	customerID := ctx.UserValue("customer_id").(string)
	customer, err := h.configStore.GetCustomer(ctx, customerID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Customer not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve customer")
		return
	}
	h.overlaySingleCustomerGovernance(ctx, customer)
	SendJSON(ctx, map[string]interface{}{
		"customer": customer,
	})
}

// updateCustomer handles PUT /api/governance/customers/{customer_id} - Update a customer
func (h *GovernanceHandler) updateCustomer(ctx *fasthttp.RequestCtx) {
	customerID := ctx.UserValue("customer_id").(string)
	var req UpdateCustomerRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	if req.Budgets != nil && req.Budget != nil {
		SendError(ctx, 400, "only one of 'budget' or 'budgets' may be set")
		return
	}
	// Fetching customer from database
	customer, err := h.configStore.GetCustomer(ctx, customerID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Customer not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve customer")
		return
	}

	oldCustomerName := customer.Name
	var snappedBudgetIDs, snappedRateLimitIDs []string

	// Updating customer in database
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		var lockedCust configstoreTables.TableCustomer
		if err := dbForUpdate(tx.WithContext(ctx)).Preload("Budgets").Preload("RateLimit").First(&lockedCust, "id = ?", customerID).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return configstore.ErrNotFound
			}
			return err
		}
		customer = &lockedCust
		var rateLimitIDToDelete string

		// Update fields if provided
		if req.Name != nil {
			customer.Name = *req.Name
		}
		wasCalendarAligned := customer.CalendarAligned
		if req.CalendarAligned != nil {
			customer.CalendarAligned = *req.CalendarAligned
		}
		calendarAlignmentJustEnabled := !wasCalendarAligned && customer.CalendarAligned
		// Handle budget updates: prefer Budgets slice; coerce legacy Budget if needed.
		effectiveBudgets := req.Budgets
		if effectiveBudgets == nil && req.Budget != nil {
			if len(customer.Budgets) > 1 {
				return &badRequestError{err: fmt.Errorf("deprecated 'budget' field cannot be used when multiple budgets already exist; use 'budgets'")}
			}
			var existingBudget *configstoreTables.TableBudget
			if len(customer.Budgets) == 1 {
				existingBudget = &customer.Budgets[0]
			}
			effectiveBudgets = coerceLegacyBudget(req.Budget, existingBudget)
			if effectiveBudgets == nil && !isBudgetRemovalRequest(req.Budget) {
				return &badRequestError{err: fmt.Errorf("both max_limit and reset_duration are required when creating a new budget")}
			}
		}
		if effectiveBudgets != nil {
			newCustomerLimits := requestedLimitsByPeriod(*effectiveBudgets)
			if err := h.checkCustomerBudgetAllocationWithTx(ctx, tx, customer.ID, "", nil, newCustomerLimits); err != nil {
				return err
			}
			if err := h.checkCustomerBUAllocationWithTx(ctx, tx, customer.ID, "", nil, newCustomerLimits); err != nil {
				return err
			}
			if err := h.reconcileCustomerBudgets(ctx, tx, customer, *effectiveBudgets); err != nil {
				return err
			}
		}
		// Handle rate limit updates
		if req.RateLimit != nil {
			// Check if rate limit values are empty - means remove rate limit (reset durations don't matter)
			rateLimitIsEmpty := req.RateLimit.TokenMaxLimit == nil && req.RateLimit.RequestMaxLimit == nil
			if rateLimitIsEmpty {
				// Mark rate limit for deletion after FK is removed
				if customer.RateLimitID != nil {
					rateLimitIDToDelete = *customer.RateLimitID
					customer.RateLimitID = nil
					customer.RateLimit = nil
				}
			} else if customer.RateLimitID != nil {
				// Update existing rate limit
				rateLimit := configstoreTables.TableRateLimit{}
				if err := tx.First(&rateLimit, "id = ?", *customer.RateLimitID).Error; err != nil {
					return err
				}
				rateLimit.TokenMaxLimit = req.RateLimit.TokenMaxLimit
				rateLimit.TokenResetDuration = req.RateLimit.TokenResetDuration
				rateLimit.RequestMaxLimit = req.RateLimit.RequestMaxLimit
				rateLimit.RequestResetDuration = req.RateLimit.RequestResetDuration
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.UpdateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				customer.RateLimit = &rateLimit
			} else {
				// Create new rate limit
				rateLimit := configstoreTables.TableRateLimit{
					ID:                   uuid.NewString(),
					TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
					TokenResetDuration:   req.RateLimit.TokenResetDuration,
					RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
					RequestResetDuration: req.RateLimit.RequestResetDuration,
					TokenLastReset:       time.Now(),
					RequestLastReset:     time.Now(),
				}
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.CreateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				customer.RateLimitID = &rateLimit.ID
				customer.RateLimit = &rateLimit
			}
		}
		// Snap budgets and rate limit to the current calendar period when calendar
		// alignment transitions false â†’ true. Runs after reconciliation so combined
		// "toggle + budgets" requests see the final reconciled state.
		if calendarAlignmentJustEnabled {
			now := time.Now()
			for i := range customer.Budgets {
				b := &customer.Budgets[i]
				if !configstoreTables.IsCalendarAlignableDuration(b.ResetDuration) {
					continue
				}
				b.LastReset = configstoreTables.GetCalendarPeriodStart(b.ResetDuration, now)
				b.CurrentUsage = 0
				if err := h.configStore.UpdateBudget(ctx, b, tx); err != nil {
					return fmt.Errorf("failed to snap customer budget %s on calendar-align enable: %w", b.ID, err)
				}
				snappedBudgetIDs = append(snappedBudgetIDs, b.ID)
			}
			if customer.RateLimit != nil {
				rl := customer.RateLimit
				snapped := false
				if rl.TokenResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.TokenResetDuration) {
					rl.TokenLastReset = configstoreTables.GetCalendarPeriodStart(*rl.TokenResetDuration, now)
					rl.TokenCurrentUsage = 0
					snapped = true
				}
				if rl.RequestResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.RequestResetDuration) {
					rl.RequestLastReset = configstoreTables.GetCalendarPeriodStart(*rl.RequestResetDuration, now)
					rl.RequestCurrentUsage = 0
					snapped = true
				}
				if snapped {
					if err := h.configStore.UpdateRateLimit(ctx, rl, tx); err != nil {
						return fmt.Errorf("failed to snap customer rate limit on calendar-align enable: %w", err)
					}
					snappedRateLimitIDs = append(snappedRateLimitIDs, rl.ID)
				}
			}
		}
		if err := h.configStore.UpdateCustomer(ctx, customer, tx); err != nil {
			return err
		}

		if rateLimitIDToDelete != "" {
			if err := tx.Delete(&configstoreTables.TableRateLimit{}, "id = ?", rateLimitIDToDelete).Error; err != nil {
				return err
			}
		}

		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, err.Error())
			return
		}
		if errors.Is(err, configstore.ErrAlreadyExists) {
			SendError(ctx, 409, "A customer with this name already exists")
			return
		}
		logger.Error("failed to update customer: %v", err)
		SendError(ctx, 500, "Failed to update customer")
		return
	}

	h.snapLiveUsageToCalendar(ctx, snappedBudgetIDs, snappedRateLimitIDs)
	preloadedCustomer, err := h.governanceManager.ReloadCustomer(ctx, customer.ID)
	if err != nil {
		logger.Error("failed to reload customer: %v", err)
		preloadedCustomer = customer
	}
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnCustomerUpdated(ctx, customer, oldCustomerName)
	}

	SendJSON(ctx, map[string]interface{}{
		"message":  "Customer updated successfully",
		"customer": preloadedCustomer,
	})
}

// deleteCustomer handles DELETE /api/governance/customers/{customer_id} - Delete a customer
func (h *GovernanceHandler) deleteCustomer(ctx *fasthttp.RequestCtx) {
	customerID := ctx.UserValue("customer_id").(string)

	customer, err := h.configStore.GetCustomer(ctx, customerID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Customer not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve customer")
		return
	}
	// DeleteCustomer unlinks the customer's teams, which the prompt hook needs: snapshot them
	// first and run the hook only after the delete succeeds.
	var customerTeamIDs []string
	if h.promptLifecycle != nil {
		customerTeamIDs = h.promptLifecycle.CustomerTeamsSnapshot(ctx, customer.ID)
	}
	// Database first: if it fails the customer keeps being enforced from memory.
	if err := h.configStore.DeleteCustomer(ctx, customerID); err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Customer not found")
			return
		}
		SendError(ctx, 500, "Failed to delete customer")
		return
	}
	// Drop Browser AI Target Domains / Guard Rules / Browser Settings scoped to this customer.
	purgeBrowserAIGovernanceScope(ctx, h.configStore.DB(), "customer", customerID)
	if h.promptLifecycle != nil {
		if err := h.promptLifecycle.OnCustomerDeletedWithTeams(ctx, customer, customerTeamIDs); err != nil {
			logger.Error("failed to archive Prompt Repository folder of deleted customer %s: %v", customer.ID, err)
		}
	}
	if err := h.governanceManager.RemoveCustomer(ctx, customer.ID); err != nil {
		logger.Error("failed to remove customer: %v", err)
	}
	removeRBACScopeGrant(ctx, h.configStore, rbacScopeCustomer, customerID)
	SendJSON(ctx, map[string]interface{}{
		"message": "Customer deleted successfully",
	})
}

// Budget and Rate Limit GET operations

// getBudgets handles GET /api/governance/budgets - Get all budgets
func (h *GovernanceHandler) getBudgets(ctx *fasthttp.RequestCtx) {
	budgets, err := h.configStore.GetBudgets(ctx)
	if err != nil {
		logger.Error("failed to retrieve budgets: %v", err)
		SendError(ctx, 500, "failed to retrieve budgets")
		return
	}
	if h.governanceManager != nil {
		if data := h.governanceManager.GetGovernanceData(ctx); data != nil && len(data.Budgets) > 0 {
			for i := range budgets {
				if live, ok := data.Budgets[budgets[i].ID]; ok && live != nil {
					budgets[i].CurrentUsage = live.CurrentUsage
				}
			}
		}
	}
	SendJSON(ctx, map[string]interface{}{
		"budgets": budgets,
		"count":   len(budgets),
	})
}

// getRateLimits handles GET /api/governance/rate-limits - Get all rate limits
func (h *GovernanceHandler) getRateLimits(ctx *fasthttp.RequestCtx) {
	rateLimits, err := h.configStore.GetRateLimits(ctx)
	if err != nil {
		logger.Error("failed to retrieve rate limits: %v", err)
		SendError(ctx, 500, "failed to retrieve rate limits")
		return
	}
	SendJSON(ctx, map[string]interface{}{
		"rate_limits": rateLimits,
		"count":       len(rateLimits),
	})
}

// validateRateLimit validates the rate limit; failures are client errors (HTTP 400).
func validateRateLimit(rateLimit *configstoreTables.TableRateLimit) error {
	if err := rateLimitValidationError(rateLimit); err != nil {
		return &badRequestError{err: err}
	}
	return nil
}

func rateLimitValidationError(rateLimit *configstoreTables.TableRateLimit) error {
	if rateLimit.TokenMaxLimit != nil && *rateLimit.TokenMaxLimit < 0 {
		return fmt.Errorf("rate limit token max limit cannot be negative: %d", *rateLimit.TokenMaxLimit)
	}
	// Only require token reset duration if token limit is set
	if rateLimit.TokenMaxLimit != nil {
		if rateLimit.TokenResetDuration == nil {
			return fmt.Errorf("rate limit token reset duration is required")
		}
		if _, err := configstoreTables.ParseDuration(*rateLimit.TokenResetDuration); err != nil {
			return fmt.Errorf("invalid rate limit token reset duration format: %s", *rateLimit.TokenResetDuration)
		}
	}
	if rateLimit.RequestMaxLimit != nil && *rateLimit.RequestMaxLimit < 0 {
		return fmt.Errorf("rate limit request max limit cannot be negative: %d", *rateLimit.RequestMaxLimit)
	}
	// Only require request reset duration if request limit is set
	if rateLimit.RequestMaxLimit != nil {
		if rateLimit.RequestResetDuration == nil {
			return fmt.Errorf("rate limit request reset duration is required")
		}
		if _, err := configstoreTables.ParseDuration(*rateLimit.RequestResetDuration); err != nil {
			return fmt.Errorf("invalid rate limit request reset duration format: %s", *rateLimit.RequestResetDuration)
		}
	}
	return nil
}

func (h *GovernanceHandler) getConfiguredProviderSet(ctx context.Context) (map[schemas.ModelProvider]struct{}, error) {
	providers, err := h.configStore.GetProviders(ctx)
	if err != nil {
		return nil, err
	}
	providerSet := make(map[schemas.ModelProvider]struct{}, len(providers))
	for _, provider := range providers {
		providerName := schemas.ModelProvider(strings.TrimSpace(provider.Name))
		if providerName == "" {
			continue
		}
		providerSet[providerName] = struct{}{}
	}
	return providerSet, nil
}

// validateBudget validates the budget; failures are client errors (HTTP 400).
func validateBudget(budget *configstoreTables.TableBudget) error {
	if err := budgetValidationError(budget); err != nil {
		return &badRequestError{err: err}
	}
	return nil
}

func budgetValidationError(budget *configstoreTables.TableBudget) error {
	if budget.MaxLimit < 0 {
		return fmt.Errorf("budget max limit cannot be negative: %.2f", budget.MaxLimit)
	}
	if budget.ResetDuration == "" {
		return fmt.Errorf("budget reset duration is required")
	}
	if _, err := configstoreTables.ParseDuration(budget.ResetDuration); err != nil {
		return fmt.Errorf("invalid budget reset duration format: %s", budget.ResetDuration)
	}
	return nil
}

// Model Config CRUD Operations

// getModelConfigs handles GET /api/governance/model-configs - Get all model configs
func callerHasAnyPermission(ctx *fasthttp.RequestCtx, store configstore.ConfigStore, required ...[2]string) bool {
	if store == nil {
		return true
	}
	session := callerSession(ctx, store)
	if session == nil {
		return true
	}
	ws, ok := configstore.AsWorkspaceStore(store)
	if !ok || ws == nil {
		return isWorkspaceAdminRole(session.Role)
	}
	var grantedSections string
	var userRbacIDs string
	if session.Username != "" {
		if user, err := store.GetUserByUsername(ctx, session.Username); err == nil && user != nil {
			grantedSections = effectiveAllowedSections(ctx, store, user)
			userRbacIDs = user.RbacPermissionIDs
		}
	}
	if strings.EqualFold(session.Role, "admin") && strings.TrimSpace(userRbacIDs) == "" && strings.TrimSpace(grantedSections) == "" {
		return true
	}
	if strings.EqualFold(session.Role, "sub_admin") && strings.TrimSpace(grantedSections) == "" && strings.TrimSpace(userRbacIDs) == "" {
		return false
	}
	var perms rbac.PermissionSet
	if strings.EqualFold(session.Role, "user") {
		// Built-in "user" carries View/Read across all resources in the role table so
		// sidebar views can open once enabled; effective feature visibility is bounded by
		// Workspace Access sections (defaulting to prompt-repository) + per-user RBAC raises.
		perms = rbac.PermissionSet{}
		applyUserRolePermissions(perms, ensureUserRoleAllowedSections("user", grantedSections), userRbacIDs)
	} else if strings.TrimSpace(userRbacIDs) != "" {
		perms = rbac.PermissionSet{}
		applyRbacPermissionIDs(perms, parseRbacPermissionIDs(userRbacIDs))
	} else if strings.EqualFold(session.Role, "sub_admin") {
		perms = rbac.PermissionSet{}
		applySectionFullPermissions(perms, grantedSections)
	} else if grantedSections != "" && strings.EqualFold(session.Role, "admin") {
		perms = rbac.PermissionSet{}
		applySectionFullPermissions(perms, grantedSections)
	} else {
		var err error
		perms, err = rbac.ResolvePermissions(ctx, ws, session.Role)
		if err != nil {
			return isWorkspaceAdminRole(session.Role)
		}
		if strings.TrimSpace(grantedSections) != "" {
			sectionAllowed := make(map[string]bool)
			for _, res := range resourcesForGrantedSections(grantedSections) {
				sectionAllowed[res] = true
			}
			for res := range perms {
				if !sectionAllowed[res] {
					delete(perms, res)
				}
			}
		}
	}
	for _, perm := range required {
		if rbac.HasPermission(perms, perm[0], perm[1]) {
			return true
		}
	}
	return false
}

func (h *GovernanceHandler) callerHasFullModelConfigAccess(ctx *fasthttp.RequestCtx) bool {
	if h == nil {
		return true
	}
	return callerHasAnyPermission(ctx, h.configStore, [2]string{"BudgetsLimits", "View"}, [2]string{"Governance", "View"})
}

func isModelConfigVisibleToCaller(mc *configstoreTables.TableModelConfig, allowedVKs map[string]bool, callerUserID string) bool {
	if mc == nil {
		return false
	}
	switch mc.Scope {
	case "", configstoreTables.ModelConfigScopeGlobal:
		return true
	case configstoreTables.ModelConfigScopeVirtualKey:
		return mc.ScopeID != nil && allowedVKs[*mc.ScopeID]
	case configstoreTables.ModelConfigScopeUser:
		return mc.ScopeID != nil && callerUserID != "" && *mc.ScopeID == callerUserID
	default:
		return false
	}
}

func (h *GovernanceHandler) getModelConfigs(ctx *fasthttp.RequestCtx) {
	fullAccess := h.callerHasFullModelConfigAccess(ctx)
	var allowedVKs map[string]bool
	var callerUserID string
	if !fullAccess {
		allowedVKs, _ = h.allowedVKIDsForCaller(ctx)
		callerUserID = requestSessionUserID(ctx, h.configStore)
	}
	fromMemory := string(ctx.QueryArgs().Peek("from_memory")) == "true"
	if fromMemory {
		data := h.governanceManager.GetGovernanceData(ctx)
		if data == nil {
			SendError(ctx, 500, "Governance data is not available")
			return
		}
		search := string(ctx.QueryArgs().Peek("search"))
		scopeFilter := string(ctx.QueryArgs().Peek("scope"))
		providerFilter := string(ctx.QueryArgs().Peek("provider"))
		// Deep-copy into a value slice: top-level struct copy + nested pointer/slice fields
		// so we never alias or mutate live governance state during serialization.
		all := make([]configstoreTables.TableModelConfig, 0, len(data.ModelConfigs))
		for _, mc := range data.ModelConfigs {
			if mc == nil {
				continue
			}
			if !fullAccess && !isModelConfigVisibleToCaller(mc, allowedVKs, callerUserID) {
				continue
			}
			if search != "" && !strings.Contains(strings.ToLower(mc.ModelName), strings.ToLower(search)) {
				continue
			}
			if scopeFilter != "" && mc.Scope != scopeFilter {
				continue
			}
			if providerFilter != "" {
				if mc.Provider == nil || *mc.Provider != providerFilter {
					continue
				}
			}
			clone := *mc
			if len(mc.Budgets) > 0 {
				bs := make([]configstoreTables.TableBudget, len(mc.Budgets))
				copy(bs, mc.Budgets)
				clone.Budgets = bs
			}
			if mc.Budget != nil {
				b := *mc.Budget
				clone.Budget = &b
			}
			if mc.RateLimit != nil {
				rl := *mc.RateLimit
				clone.RateLimit = &rl
			}
			all = append(all, clone)
		}
		totalCount := len(all)
		// Apply pagination if requested, otherwise return all (consistent with DB path).
		limitStr := string(ctx.QueryArgs().Peek("limit"))
		offsetStr := string(ctx.QueryArgs().Peek("offset"))
		offset := 0
		limit := totalCount
		if offsetStr != "" {
			if n, err := strconv.Atoi(offsetStr); err == nil && n >= 0 {
				offset = n
			}
		}
		if limitStr != "" {
			if n, err := strconv.Atoi(limitStr); err == nil && n > 0 {
				limit = n
			}
		}
		if offset > totalCount {
			offset = totalCount
		}
		end := offset + limit
		if end > totalCount {
			end = totalCount
		}
		page := all[offset:end]
		h.enrichModelConfigScopeNames(ctx, page)
		SendJSON(ctx, map[string]any{
			"model_configs": page,
			"count":         len(page),
			"total_count":   totalCount,
			"limit":         limit,
			"offset":        offset,
		})
		return
	}

	// Check for pagination parameters
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))
	search := string(ctx.QueryArgs().Peek("search"))
	scope := string(ctx.QueryArgs().Peek("scope"))
	provider := string(ctx.QueryArgs().Peek("provider"))

	if fullAccess && (limitStr != "" || offsetStr != "" || search != "" || scope != "" || provider != "") {
		// Paginated path
		params := configstore.ModelConfigsQueryParams{
			Search:   search,
			Scope:    scope,
			Provider: provider,
		}
		if limitStr != "" {
			n, err := strconv.Atoi(limitStr)
			if err != nil {
				SendError(ctx, 400, "Invalid limit parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid limit parameter: must be non-negative")
				return
			}
			params.Limit = n
		}
		if offsetStr != "" {
			n, err := strconv.Atoi(offsetStr)
			if err != nil {
				SendError(ctx, 400, "Invalid offset parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid offset parameter: must be non-negative")
				return
			}
			params.Offset = n
		}

		params.Limit, params.Offset = ClampPaginationParams(params.Limit, params.Offset)
		modelConfigs, totalCount, err := h.configStore.GetModelConfigsPaginated(ctx, params)
		if err != nil {
			logger.Error("failed to retrieve model configs: %v", err)
			SendError(ctx, 500, "Failed to retrieve model configs")
			return
		}
		h.overlayLiveModelConfigGovernance(ctx, modelConfigs)
		h.enrichModelConfigScopeNames(ctx, modelConfigs)
		SendJSON(ctx, map[string]any{
			"model_configs": modelConfigs,
			"count":         len(modelConfigs),
			"total_count":   totalCount,
			"limit":         params.Limit,
			"offset":        params.Offset,
		})
		return
	}

	// Non-paginated path (or non-admin scoped path): return visible model configs
	modelConfigs, err := h.configStore.GetModelConfigs(ctx)
	if err != nil {
		logger.Error("failed to retrieve model configs: %v", err)
		SendError(ctx, 500, "Failed to retrieve model configs")
		return
	}
	if !fullAccess || search != "" || scope != "" || provider != "" {
		filtered := make([]configstoreTables.TableModelConfig, 0, len(modelConfigs))
		for i := range modelConfigs {
			mc := &modelConfigs[i]
			if !fullAccess && !isModelConfigVisibleToCaller(mc, allowedVKs, callerUserID) {
				continue
			}
			if search != "" && !strings.Contains(strings.ToLower(mc.ModelName), strings.ToLower(search)) {
				continue
			}
			if scope != "" && mc.Scope != scope {
				continue
			}
			if provider != "" && (mc.Provider == nil || *mc.Provider != provider) {
				continue
			}
			filtered = append(filtered, *mc)
		}
		modelConfigs = filtered
	}
	totalCount := len(modelConfigs)
	offset := 0
	limit := totalCount
	if offsetStr != "" {
		n, err := strconv.Atoi(offsetStr)
		if err != nil || n < 0 {
			SendError(ctx, 400, "Invalid offset parameter")
			return
		}
		offset = n
	}
	if limitStr != "" {
		n, err := strconv.Atoi(limitStr)
		if err != nil || n < 0 {
			SendError(ctx, 400, "Invalid limit parameter")
			return
		}
		limit = n
	}
	if offsetStr != "" || limitStr != "" {
		if offset > totalCount {
			offset = totalCount
		}
		end := offset + limit
		if limit == 0 || end > totalCount {
			end = totalCount
		}
		modelConfigs = modelConfigs[offset:end]
	}
	h.overlayLiveModelConfigGovernance(ctx, modelConfigs)
	h.enrichModelConfigScopeNames(ctx, modelConfigs)
	SendJSON(ctx, map[string]any{
		"model_configs": modelConfigs,
		"count":         len(modelConfigs),
		"total_count":   totalCount,
		"limit":         limit,
		"offset":        offset,
	})
}

// overlayLiveModelConfigGovernance stamps live in-memory budget and rate-limit
// counters onto DB-loaded model configs so polled/fetched views reflect real-time usage.
func (h *GovernanceHandler) overlayLiveModelConfigGovernance(ctx context.Context, configs []configstoreTables.TableModelConfig) {
	if h.governanceManager == nil || len(configs) == 0 {
		return
	}
	data := h.governanceManager.GetGovernanceData(ctx)
	if data == nil {
		return
	}
	for i := range configs {
		applyLiveUsageToModelConfig(&configs[i], data)
	}
}

func (h *GovernanceHandler) overlaySingleModelConfigGovernance(ctx context.Context, mc *configstoreTables.TableModelConfig) {
	if h.governanceManager == nil || mc == nil {
		return
	}
	data := h.governanceManager.GetGovernanceData(ctx)
	if data == nil {
		return
	}
	applyLiveUsageToModelConfig(mc, data)
}

func applyLiveUsageToModelConfig(mc *configstoreTables.TableModelConfig, data *governance.GovernanceData) {
	if mc == nil || data == nil {
		return
	}
	mc.Budgets = cloneAndOverlayBudgets(mc.Budgets, data.Budgets)
	if mc.Budget != nil && len(data.Budgets) > 0 {
		if live, ok := data.Budgets[mc.Budget.ID]; ok && live != nil {
			bCopy := *mc.Budget
			bCopy.CurrentUsage = live.CurrentUsage
			bCopy.LastReset = live.LastReset
			mc.Budget = &bCopy
		}
	}
	mc.RateLimit = cloneAndOverlayRateLimit(mc.RateLimit, data.RateLimits)
}

// getModelConfig handles GET /api/governance/model-configs/{mc_id} - Get a specific model config
func (h *GovernanceHandler) getModelConfig(ctx *fasthttp.RequestCtx) {
	mcID := ctx.UserValue("mc_id").(string)
	mc, err := h.configStore.GetModelConfigByID(ctx, mcID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Model config not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve model config")
		return
	}
	if !h.callerHasFullModelConfigAccess(ctx) {
		allowedVKs, _ := h.allowedVKIDsForCaller(ctx)
		callerUserID := requestSessionUserID(ctx, h.configStore)
		if !isModelConfigVisibleToCaller(mc, allowedVKs, callerUserID) {
			SendError(ctx, 404, "Model config not found")
			return
		}
	}
	h.overlaySingleModelConfigGovernance(ctx, mc)
	h.resolveModelConfigScopeName(ctx, mc, map[string]string{})
	SendJSON(ctx, map[string]interface{}{
		"model_config": mc,
	})
}

// resolveModelConfigScopeName populates the transient ScopeName for a single non-global
// model config by dispatching to the resolver registered for mc.Scope. Unknown scopes
// (no resolver registered) and resolution failures are non-fatal â€” ScopeName stays empty
// and the UI falls back to rendering the scope_id. The cache lets callers dedupe lookups
// across many configs; it is keyed by (scope, scope_id) so distinct scopes never collide.
func (h *GovernanceHandler) resolveModelConfigScopeName(ctx context.Context, mc *configstoreTables.TableModelConfig, cache map[string]string) {
	if mc == nil || mc.Scope == "" || mc.ScopeID == nil {
		return
	}
	resolver, ok := lookupScopeNameResolver(mc.Scope)
	if !ok {
		return
	}
	id := *mc.ScopeID
	key := mc.Scope + "|" + id
	name, cached := cache[key]
	if !cached {
		if resolved, found := resolver(ctx, id); found {
			name = resolved
		}
		cache[key] = name
	}
	mc.ScopeName = name
}

// enrichModelConfigScopeNames populates ScopeName for each non-global config in the slice.
func (h *GovernanceHandler) enrichModelConfigScopeNames(ctx context.Context, configs []configstoreTables.TableModelConfig) {
	cache := map[string]string{}
	for i := range configs {
		h.resolveModelConfigScopeName(ctx, &configs[i], cache)
	}
}

// createModelConfig handles POST /api/governance/model-configs - Create a new model config
func (h *GovernanceHandler) createModelConfig(ctx *fasthttp.RequestCtx) {
	var req CreateModelConfigRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	// Validate required fields
	req.ModelName = strings.TrimSpace(req.ModelName)
	if req.ModelName == "" {
		SendError(ctx, 400, "Model name is required")
		return
	}
	hasRateLimit := req.RateLimit != nil && (req.RateLimit.TokenMaxLimit != nil || req.RateLimit.RequestMaxLimit != nil)
	if len(req.Budgets) == 0 && !hasRateLimit {
		SendError(ctx, 400, "At least one budget or rate limit is required")
		return
	}
	// Provider, when set, must name a configured provider (not a typo / orphan).
	if req.Provider != nil {
		pname := strings.TrimSpace(*req.Provider)
		if pname == "" {
			SendError(ctx, 400, "provider cannot be empty when set")
			return
		}
		*req.Provider = pname
		if _, perr := h.configStore.GetProviderConfig(ctx, schemas.ModelProvider(pname)); perr != nil {
			if errors.Is(perr, configstore.ErrNotFound) {
				SendError(ctx, 400, fmt.Sprintf("Provider %q does not exist", pname))
				return
			}
			logger.Error("failed to verify provider for model config: %v", perr)
			SendError(ctx, 500, "Failed to verify provider")
			return
		}
	}
	// Default and validate scope. Global is the implicit default (preserves
	// pre-scope behavior). Non-global scopes require a scope_id naming the target.
	// scopeCalendarAligned is inherited from the owning VK for virtual_key scope.
	scopeCalendarAligned := false
	if req.Scope == "" {
		req.Scope = configstoreTables.ModelConfigScopeGlobal
	}
	if !configstoreTables.IsValidModelConfigScope(req.Scope) {
		SendError(ctx, 400, fmt.Sprintf("Invalid scope %q", req.Scope))
		return
	}
	if req.Scope == configstoreTables.ModelConfigScopeGlobal {
		req.ScopeID = nil // normalize: global configs must not carry a scope_id
	} else {
		if req.ScopeID == nil || *req.ScopeID == "" {
			SendError(ctx, 400, "scope_id is required when scope is not global")
			return
		}
		// For the virtual_key scope, the scope_id must reference an existing VK.
		if req.Scope == configstoreTables.ModelConfigScopeVirtualKey {
			vk, vkErr := h.configStore.GetVirtualKey(ctx, *req.ScopeID)
			if vkErr != nil {
				if errors.Is(vkErr, configstore.ErrNotFound) {
					SendError(ctx, 400, fmt.Sprintf("Virtual key '%s' not found", *req.ScopeID))
				} else {
					logger.Error("failed to verify virtual key for model config scope: %v", vkErr)
					SendError(ctx, 500, "Failed to verify virtual key")
				}
				return
			}
			// Inherit calendar alignment from the owning VK so budgets reset consistently.
			scopeCalendarAligned = vk.CalendarAligned
		}
	}
	// Check if a model config with the same identity (scope, scope_id, model_name, provider) already exists
	existing, err := h.configStore.GetModelConfig(ctx, req.Scope, req.ScopeID, req.ModelName, req.Provider)
	if err != nil && err != configstore.ErrNotFound {
		logger.Error("failed to check existing model config: %v", err)
		SendError(ctx, 500, fmt.Sprintf("Failed to check existing model config: %v", err))
		return
	}
	if existing != nil {
		scopeDesc := "global"
		if req.Scope != configstoreTables.ModelConfigScopeGlobal {
			scopeDesc = fmt.Sprintf("%s '%s'", req.Scope, *req.ScopeID)
		}
		if req.Provider != nil {
			SendError(ctx, 409, fmt.Sprintf("Model config for model '%s' with provider '%s' (%s) already exists", req.ModelName, *req.Provider, scopeDesc))
		} else {
			SendError(ctx, 409, fmt.Sprintf("Model config for model '%s' (%s) already exists", req.ModelName, scopeDesc))
		}
		return
	}
	// Validate budgets if provided
	seenDurations := make(map[string]bool, len(req.Budgets))
	for i := range req.Budgets {
		if req.Budgets[i].MaxLimit < 0 {
			SendError(ctx, 400, fmt.Sprintf("Budget max_limit cannot be negative: %.2f", req.Budgets[i].MaxLimit))
			return
		}
		if _, err := configstoreTables.ParseDuration(req.Budgets[i].ResetDuration); err != nil {
			SendError(ctx, 400, fmt.Sprintf("Invalid reset duration format: %s", req.Budgets[i].ResetDuration))
			return
		}
		if seenDurations[req.Budgets[i].ResetDuration] {
			SendError(ctx, 400, fmt.Sprintf("Duplicate reset_duration in budgets: %s", req.Budgets[i].ResetDuration))
			return
		}
		seenDurations[req.Budgets[i].ResetDuration] = true
	}
	var mc configstoreTables.TableModelConfig
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		mc = configstoreTables.TableModelConfig{
			ID:              uuid.NewString(),
			ModelName:       req.ModelName,
			Provider:        req.Provider,
			Scope:           req.Scope,
			ScopeID:         req.ScopeID,
			CalendarAligned: scopeCalendarAligned,
			CreatedAt:       time.Now(),
			UpdatedAt:       time.Now(),
		}
		// Create rate limit if provided (mc references it via RateLimitID, so create first).
		if hasRateLimit {
			rateLimit := configstoreTables.TableRateLimit{
				ID:                   uuid.NewString(),
				TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
				TokenResetDuration:   req.RateLimit.TokenResetDuration,
				RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
				RequestResetDuration: req.RateLimit.RequestResetDuration,
				TokenLastReset:       time.Now(),
				RequestLastReset:     time.Now(),
			}
			if err := validateRateLimit(&rateLimit); err != nil {
				return err
			}
			if err := h.configStore.CreateRateLimit(ctx, &rateLimit, tx); err != nil {
				return err
			}
			mc.RateLimitID = &rateLimit.ID
			mc.RateLimit = &rateLimit
		}
		// Create the model config row first so its budgets can reference it via ModelConfigID.
		if err := h.configStore.CreateModelConfig(ctx, &mc, tx); err != nil {
			return err
		}
		// Create owned budgets (a model config may carry multiple).
		for _, b := range req.Budgets {
			budget := configstoreTables.TableBudget{
				ID:            uuid.NewString(),
				MaxLimit:      b.MaxLimit,
				ResetDuration: b.ResetDuration,
				LastReset:     budgetLastReset(mc.CalendarAligned, b.ResetDuration),
				CurrentUsage:  0,
				ModelConfigID: &mc.ID,
			}
			if err := validateBudget(&budget); err != nil {
				return err
			}
			if err := h.configStore.CreateBudget(ctx, &budget, tx); err != nil {
				return err
			}
			mc.Budgets = append(mc.Budgets, budget)
		}
		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, fmt.Sprintf("Failed to create model config: %v", err))
			return
		}
		logger.Error("failed to create model config: %v", err)
		SendError(ctx, 500, fmt.Sprintf("Failed to create model config: %v", err))
		return
	}
	// Reload model config in memory
	preloadedMC, err := h.governanceManager.ReloadModelConfig(ctx, mc.ID)
	if err != nil {
		logger.Error("failed to reload model config in memory: %v", err)
		preloadedMC = &mc
	}
	h.resolveModelConfigScopeName(ctx, preloadedMC, map[string]string{})
	SendJSON(ctx, map[string]interface{}{
		"message":      "Model config created successfully",
		"model_config": preloadedMC,
	})
}

// updateModelConfig handles PUT /api/governance/model-configs/{mc_id} - Update a model config
func (h *GovernanceHandler) updateModelConfig(ctx *fasthttp.RequestCtx) {
	mcID := ctx.UserValue("mc_id").(string)
	var req UpdateModelConfigRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	mc, err := h.configStore.GetModelConfigByID(ctx, mcID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Model config not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve model config")
		return
	}
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		// Track rate-limit ID to delete after updating the model config (to avoid FK constraint).
		var rateLimitIDToDelete string

		origModelName := mc.ModelName
		origProvider := mc.Provider

		// Update fields if provided
		if req.ModelName != nil {
			trimmedModel := strings.TrimSpace(*req.ModelName)
			if trimmedModel == "" {
				return &badRequestError{err: fmt.Errorf("Model name cannot be empty")}
			}
			mc.ModelName = trimmedModel
		}
		// Update provider if provided in request
		if req.Provider != nil {
			pname := strings.TrimSpace(*req.Provider)
			if pname == "" {
				return &badRequestError{err: fmt.Errorf("provider cannot be empty when set")}
			}
			if _, perr := h.configStore.GetProviderConfig(ctx, schemas.ModelProvider(pname)); perr != nil {
				if errors.Is(perr, configstore.ErrNotFound) {
					return &badRequestError{err: fmt.Errorf("Provider %q does not exist", pname)}
				}
				return perr
			}
			mc.Provider = &pname
		}
		providerChanged := (origProvider == nil) != (mc.Provider == nil) || (origProvider != nil && mc.Provider != nil && *origProvider != *mc.Provider)
		if mc.ModelName != origModelName || providerChanged {
			existing, dupErr := h.configStore.GetModelConfig(ctx, mc.Scope, mc.ScopeID, mc.ModelName, mc.Provider)
			if dupErr != nil && !errors.Is(dupErr, configstore.ErrNotFound) {
				return dupErr
			}
			if existing != nil && existing.ID != mc.ID {
				scopeDesc := "global"
				if mc.Scope != configstoreTables.ModelConfigScopeGlobal && mc.ScopeID != nil {
					scopeDesc = fmt.Sprintf("%s '%s'", mc.Scope, *mc.ScopeID)
				}
				if mc.Provider != nil {
					return &conflictError{err: fmt.Errorf("Model config for model '%s' with provider '%s' (%s) already exists", mc.ModelName, *mc.Provider, scopeDesc)}
				}
				return &conflictError{err: fmt.Errorf("Model config for model '%s' (%s) already exists", mc.ModelName, scopeDesc)}
			}
		}
		// Handle budget updates: req.Budgets is the full desired set. A non-nil empty
		// slice removes all budgets; omitting the field leaves them unchanged. Budgets
		// are owned via ModelConfigID, so no model-config FK juggling is needed.
		if req.Budgets != nil {
			if err := h.reconcileModelConfigBudgets(ctx, tx, mc, req.Budgets); err != nil {
				return err
			}
		}
		// Handle rate limit updates
		if req.RateLimit != nil {
			// Check if rate limit values are empty - means remove rate limit (reset durations don't matter)
			rateLimitIsEmpty := req.RateLimit.TokenMaxLimit == nil && req.RateLimit.RequestMaxLimit == nil
			if rateLimitIsEmpty {
				// Mark rate limit for deletion after FK is removed
				if mc.RateLimitID != nil {
					rateLimitIDToDelete = *mc.RateLimitID
					mc.RateLimitID = nil
					mc.RateLimit = nil
				}
			} else if mc.RateLimitID != nil {
				// Update existing rate limit - set ALL fields from request (nil means clear)
				rateLimit := configstoreTables.TableRateLimit{}
				if err := tx.First(&rateLimit, "id = ?", *mc.RateLimitID).Error; err != nil {
					return err
				}
				// Set all fields from request - nil values will clear the field
				rateLimit.TokenMaxLimit = req.RateLimit.TokenMaxLimit
				rateLimit.TokenResetDuration = req.RateLimit.TokenResetDuration
				rateLimit.RequestMaxLimit = req.RateLimit.RequestMaxLimit
				rateLimit.RequestResetDuration = req.RateLimit.RequestResetDuration
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.UpdateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				mc.RateLimit = &rateLimit
			} else {
				// Create new rate limit
				rateLimit := configstoreTables.TableRateLimit{
					ID:                   uuid.NewString(),
					TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
					TokenResetDuration:   req.RateLimit.TokenResetDuration,
					RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
					RequestResetDuration: req.RateLimit.RequestResetDuration,
					TokenLastReset:       time.Now(),
					RequestLastReset:     time.Now(),
				}
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.CreateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				mc.RateLimitID = &rateLimit.ID
				mc.RateLimit = &rateLimit
			}
		}
		if len(mc.Budgets) == 0 && mc.RateLimitID == nil {
			return &badRequestError{err: fmt.Errorf("at least one budget or rate limit is required")}
		}
		mc.UpdatedAt = time.Now()
		if err := h.configStore.UpdateModelConfig(ctx, mc, tx); err != nil {
			return err
		}

		// Now that the FK reference is removed, delete the orphaned rate limit.
		if rateLimitIDToDelete != "" {
			if err := tx.Delete(&configstoreTables.TableRateLimit{}, "id = ?", rateLimitIDToDelete).Error; err != nil {
				return err
			}
		}

		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, fmt.Sprintf("Failed to update model config: %v", err))
			return
		}
		var dupConflictErr *conflictError
		if errors.As(err, &dupConflictErr) {
			SendError(ctx, 409, dupConflictErr.Error())
			return
		}
		if IsUniqueConstraintError(err) {
			SendError(ctx, 409, "Model config with the same model, provider, and scope already exists")
			return
		}
		logger.Error("failed to update model config: %v", err)
		SendError(ctx, 500, fmt.Sprintf("Failed to update model config: %v", err))
		return
	}
	// Reload model config in memory (also reloads from DB to get full relationships)
	updatedMC, err := h.governanceManager.ReloadModelConfig(ctx, mc.ID)
	if err != nil {
		logger.Error("failed to reload model config in memory: %v", err)
		updatedMC = mc
	}
	h.resolveModelConfigScopeName(ctx, updatedMC, map[string]string{})
	SendJSON(ctx, map[string]interface{}{
		"message":      "Model config updated successfully",
		"model_config": updatedMC,
	})
}

// deleteModelConfig handles DELETE /api/governance/model-configs/{mc_id} - Delete a model config
func (h *GovernanceHandler) deleteModelConfig(ctx *fasthttp.RequestCtx) {
	mcID := ctx.UserValue("mc_id").(string)
	// Check if model config exists
	_, err := h.configStore.GetModelConfigByID(ctx, mcID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Model config not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve model config")
		return
	}
	// Delete the model config
	if err := h.configStore.DeleteModelConfig(ctx, mcID); err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Model config not found")
			return
		}
		logger.Error("failed to delete model config: %v", err)
		SendError(ctx, 500, "Failed to delete model config")
		return
	}
	// Remove model config from in-memory store
	if err := h.governanceManager.RemoveModelConfig(ctx, mcID); err != nil {
		logger.Error("failed to remove model config from memory: %v", err)
		// Continue anyway, the config is deleted from DB
	}
	SendJSON(ctx, map[string]interface{}{
		"message": "Model config deleted successfully",
	})
}

// Provider Governance Operations

// ProviderGovernanceResponse represents a provider with its governance settings
type ProviderGovernanceResponse struct {
	Provider        string                            `json:"provider"`
	Budget          *configstoreTables.TableBudget    `json:"budget,omitempty"` // deprecated: use budgets
	Budgets         []configstoreTables.TableBudget   `json:"budgets,omitempty"`
	RateLimit       *configstoreTables.TableRateLimit `json:"rate_limit,omitempty"`
	CalendarAligned bool                              `json:"calendar_aligned"`
}

// modelConfigToProviderGovernance converts a model config to a ProviderGovernanceResponse.
// Returns false if the config does not represent provider-level governance
// (i.e. not scope=global, model_name="*", with a provider set).
func modelConfigToProviderGovernance(mc *configstoreTables.TableModelConfig) (ProviderGovernanceResponse, bool) {
	if mc == nil || mc.Scope != configstoreTables.ModelConfigScopeGlobal ||
		mc.ModelName != configstoreTables.ModelConfigAllModels || mc.Provider == nil {
		return ProviderGovernanceResponse{}, false
	}
	var budget *configstoreTables.TableBudget
	if len(mc.Budgets) > 0 {
		budget = &mc.Budgets[0]
	}
	budgets := make([]configstoreTables.TableBudget, len(mc.Budgets))
	copy(budgets, mc.Budgets)
	return ProviderGovernanceResponse{
		Provider:        *mc.Provider,
		Budget:          budget,
		Budgets:         budgets,
		RateLimit:       mc.RateLimit,
		CalendarAligned: mc.CalendarAligned,
	}, true
}

// getProviderGovernance handles GET /api/governance/providers - returns provider-level governance,
// now backed by all-models model configs scoped per provider.
func (h *GovernanceHandler) getProviderGovernance(ctx *fasthttp.RequestCtx) {
	fromMemory := string(ctx.QueryArgs().Peek("from_memory")) == "true"
	var result []ProviderGovernanceResponse
	if fromMemory {
		data := h.governanceManager.GetGovernanceData(ctx)
		if data == nil {
			SendError(ctx, 500, "Governance data is not available")
			return
		}
		for _, mc := range data.ModelConfigs {
			if r, ok := modelConfigToProviderGovernance(mc); ok {
				result = append(result, r)
			}
		}
	} else {
		configs, err := h.configStore.GetProviderGovernanceModelConfigs(ctx)
		if err != nil {
			logger.Error("failed to retrieve model configs: %v", err)
			SendError(ctx, 500, "Failed to retrieve providers")
			return
		}
		h.overlayLiveModelConfigGovernance(ctx, configs)
		for i := range configs {
			if r, ok := modelConfigToProviderGovernance(&configs[i]); ok {
				result = append(result, r)
			}
		}
	}
	SendJSON(ctx, map[string]interface{}{
		"providers": result,
		"count":     len(result),
	})
}

// updateProviderGovernance handles PUT /api/governance/providers/{provider_name} - Update provider governance
func (h *GovernanceHandler) updateProviderGovernance(ctx *fasthttp.RequestCtx) {
	providerName, err := url.PathUnescape(ctx.UserValue("provider_name").(string))
	if err != nil {
		SendError(ctx, 400, "Invalid provider name encoding")
		return
	}
	var req UpdateProviderGovernanceRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}
	if req.Budget != nil && req.Budgets != nil {
		SendError(ctx, 400, "only one of 'budget' or 'budgets' may be set")
		return
	}
	// Validate the provider exists.
	providers, err := h.configStore.GetProviders(ctx)
	if err != nil {
		SendError(ctx, 500, "Failed to retrieve providers")
		return
	}
	providerExists := false
	for i := range providers {
		if providers[i].Name == providerName {
			providerExists = true
			break
		}
	}
	if !providerExists {
		SendError(ctx, 404, "Provider not found")
		return
	}

	existing, err := h.configStore.GetModelConfig(ctx, configstoreTables.ModelConfigScopeGlobal, nil, configstoreTables.ModelConfigAllModels, &providerName)
	if err != nil && err != configstore.ErrNotFound {
		logger.Error("failed to load provider governance: %v", err)
		SendError(ctx, 500, fmt.Sprintf("Failed to load provider governance: %v", err))
		return
	}
	isNew := existing == nil
	mc := configstoreTables.TableModelConfig{
		ID:        uuid.NewString(),
		ModelName: configstoreTables.ModelConfigAllModels,
		Provider:  &providerName,
		Scope:     configstoreTables.ModelConfigScopeGlobal,
		CreatedAt: time.Now(),
		UpdatedAt: time.Now(),
	}
	if existing != nil {
		mc = *existing
	}

	// Existing single owned budget, if any (provider governance is single-budget by API).
	var existingBudget *configstoreTables.TableBudget
	if len(mc.Budgets) > 0 {
		existingBudget = &mc.Budgets[0]
	}

	deleted := false
	var snappedBudgetIDs, snappedRateLimitIDs []string
	if err := h.configStore.ExecuteTransaction(ctx, func(tx *gorm.DB) error {
		var rateLimitIDToDelete string

		// Apply CalendarAligned if provided.
		wasCalendarAligned := mc.CalendarAligned
		if req.CalendarAligned != nil {
			mc.CalendarAligned = *req.CalendarAligned
		}
		calendarAlignmentJustEnabled := !wasCalendarAligned && mc.CalendarAligned

		// Rate limit lifecycle (mc references it via RateLimitID, so resolve it before
		// persisting the model config below).
		if req.RateLimit != nil {
			if isRateLimitRemovalRequest(req.RateLimit) {
				if mc.RateLimitID != nil {
					rateLimitIDToDelete = *mc.RateLimitID
					mc.RateLimitID = nil
					mc.RateLimit = nil
				}
			} else if mc.RateLimitID != nil {
				rateLimit := configstoreTables.TableRateLimit{}
				if err := tx.First(&rateLimit, "id = ?", *mc.RateLimitID).Error; err != nil {
					return err
				}
				rateLimit.TokenMaxLimit = req.RateLimit.TokenMaxLimit
				rateLimit.TokenResetDuration = req.RateLimit.TokenResetDuration
				rateLimit.RequestMaxLimit = req.RateLimit.RequestMaxLimit
				rateLimit.RequestResetDuration = req.RateLimit.RequestResetDuration
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.UpdateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				mc.RateLimit = &rateLimit
			} else {
				rateLimit := configstoreTables.TableRateLimit{
					ID:                   uuid.NewString(),
					TokenMaxLimit:        req.RateLimit.TokenMaxLimit,
					TokenResetDuration:   req.RateLimit.TokenResetDuration,
					RequestMaxLimit:      req.RateLimit.RequestMaxLimit,
					RequestResetDuration: req.RateLimit.RequestResetDuration,
					TokenLastReset:       time.Now(),
					RequestLastReset:     time.Now(),
				}
				if err := validateRateLimit(&rateLimit); err != nil {
					return err
				}
				if err := h.configStore.CreateRateLimit(ctx, &rateLimit, tx); err != nil {
					return err
				}
				mc.RateLimitID = &rateLimit.ID
				mc.RateLimit = &rateLimit
			}
		}

		// Determine effective budgets: budgets field takes priority; budget field is coerced
		// into a single-element slice for backward compatibility.
		effectiveBudgets := req.Budgets
		if effectiveBudgets == nil && req.Budget != nil {
			if len(mc.Budgets) > 1 {
				return &badRequestError{err: fmt.Errorf("deprecated 'budget' field cannot be used when multiple budgets already exist; use 'budgets'")}
			}
			effectiveBudgets = coerceLegacyBudget(req.Budget, existingBudget)
			if effectiveBudgets == nil && !isBudgetRemovalRequest(req.Budget) {
				return &badRequestError{err: fmt.Errorf("both max_limit and reset_duration are required when creating a new budget")}
			}
		}

		willHaveBudget := len(mc.Budgets) > 0
		if effectiveBudgets != nil {
			willHaveBudget = len(*effectiveBudgets) > 0
		}

		hasGovernance := mc.RateLimitID != nil || willHaveBudget
		switch {
		case !hasGovernance && isNew:
			// Nothing to persist (removal request on a provider with no governance).
			return nil
		case !hasGovernance && !isNew:
			// All governance removed â†’ delete the model config and its owned budgets.
			for _, b := range mc.Budgets {
				if err := tx.Delete(&configstoreTables.TableBudget{}, "id = ?", b.ID).Error; err != nil {
					return err
				}
			}
			if err := tx.Delete(&configstoreTables.TableModelConfig{}, "id = ?", mc.ID).Error; err != nil {
				return err
			}
			deleted = true
		case isNew:
			// Create the model config first so its budgets can reference it.
			if err := h.configStore.CreateModelConfig(ctx, &mc, tx); err != nil {
				return err
			}
		default:
			if err := h.configStore.UpdateModelConfig(ctx, &mc, tx); err != nil {
				return err
			}
		}

		// Budget reconciliation (mc row exists at this point for create cases).
		if !deleted && effectiveBudgets != nil {
			if err := h.reconcileModelConfigBudgets(ctx, tx, &mc, *effectiveBudgets); err != nil {
				return err
			}
		}

		// Snap budgets and rate limit to the current calendar period when calendar
		// alignment transitions false â†’ true. Runs after reconciliation so combined
		// "toggle + budgets" requests see the final reconciled state.
		if !deleted && calendarAlignmentJustEnabled {
			now := time.Now()
			for i := range mc.Budgets {
				b := &mc.Budgets[i]
				if !configstoreTables.IsCalendarAlignableDuration(b.ResetDuration) {
					continue
				}
				b.LastReset = configstoreTables.GetCalendarPeriodStart(b.ResetDuration, now)
				b.CurrentUsage = 0
				if err := h.configStore.UpdateBudget(ctx, b, tx); err != nil {
					return fmt.Errorf("failed to snap provider budget %s on calendar-align enable: %w", b.ID, err)
				}
				snappedBudgetIDs = append(snappedBudgetIDs, b.ID)
			}
			if mc.RateLimit != nil {
				rl := mc.RateLimit
				snapped := false
				if rl.TokenResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.TokenResetDuration) {
					rl.TokenLastReset = configstoreTables.GetCalendarPeriodStart(*rl.TokenResetDuration, now)
					rl.TokenCurrentUsage = 0
					snapped = true
				}
				if rl.RequestResetDuration != nil && configstoreTables.IsCalendarAlignableDuration(*rl.RequestResetDuration) {
					rl.RequestLastReset = configstoreTables.GetCalendarPeriodStart(*rl.RequestResetDuration, now)
					rl.RequestCurrentUsage = 0
					snapped = true
				}
				if snapped {
					if err := h.configStore.UpdateRateLimit(ctx, rl, tx); err != nil {
						return fmt.Errorf("failed to snap provider rate limit on calendar-align enable: %w", err)
					}
					snappedRateLimitIDs = append(snappedRateLimitIDs, rl.ID)
				}
			}
		}

		// Delete orphaned rate-limit row if it was unlinked.
		if rateLimitIDToDelete != "" {
			if err := tx.Delete(&configstoreTables.TableRateLimit{}, "id = ?", rateLimitIDToDelete).Error; err != nil {
				return err
			}
		}
		return nil
	}); err != nil {
		var badReqErr *badRequestError
		if errors.As(err, &badReqErr) {
			SendError(ctx, 400, err.Error())
			return
		}
		logger.Error("failed to update provider governance: %v", err)
		SendError(ctx, 500, fmt.Sprintf("Failed to update provider governance: %v", err))
		return
	}

	// Sync the in-memory governance store with the change.
	resp := ProviderGovernanceResponse{Provider: providerName}
	if deleted {
		if err := h.governanceManager.RemoveModelConfig(ctx, mc.ID); err != nil {
			logger.Error("failed to remove provider governance from memory: %v", err)
		}
	} else if len(mc.Budgets) > 0 || mc.RateLimitID != nil {
		h.snapLiveUsageToCalendar(ctx, snappedBudgetIDs, snappedRateLimitIDs)
		if reloaded, err := h.governanceManager.ReloadModelConfig(ctx, mc.ID); err != nil {
			logger.Error("failed to reload provider governance in memory: %v", err)
			if r, ok := modelConfigToProviderGovernance(&mc); ok {
				resp = r
			}
		} else if r, ok := modelConfigToProviderGovernance(reloaded); ok {
			resp = r
		}
	}
	SendJSON(ctx, map[string]interface{}{
		"message":  "Provider governance updated successfully",
		"provider": resp,
	})
}

// deleteProviderGovernance handles DELETE /api/governance/providers/{provider_name} - removes
// provider-level governance by deleting the all-models model config for that provider.
func (h *GovernanceHandler) deleteProviderGovernance(ctx *fasthttp.RequestCtx) {
	providerName, err := url.PathUnescape(ctx.UserValue("provider_name").(string))
	if err != nil {
		SendError(ctx, 400, "Invalid provider name encoding")
		return
	}
	mc, err := h.configStore.GetModelConfig(ctx, configstoreTables.ModelConfigScopeGlobal, nil, configstoreTables.ModelConfigAllModels, &providerName)
	if err != nil {
		if err == configstore.ErrNotFound {
			// No provider-level governance to remove â€” treat as success (idempotent).
			SendJSON(ctx, map[string]interface{}{"message": "Provider governance deleted successfully"})
			return
		}
		logger.Error("failed to load provider governance: %v", err)
		SendError(ctx, 500, "Failed to delete provider governance")
		return
	}
	// DeleteModelConfig cascades to the owned budget/rate-limit rows.
	if err := h.configStore.DeleteModelConfig(ctx, mc.ID); err != nil {
		logger.Error("failed to delete provider governance: %v", err)
		SendError(ctx, 500, "Failed to delete provider governance")
		return
	}
	if err := h.governanceManager.RemoveModelConfig(ctx, mc.ID); err != nil {
		logger.Error("failed to remove provider governance from memory: %v", err)
	}
	SendJSON(ctx, map[string]interface{}{
		"message": "Provider governance deleted successfully",
	})
}

// Routing Rules CRUD Operations

// getRoutingRules retrieves all routing rules with optional filtering from database
func (h *GovernanceHandler) getRoutingRules(ctx *fasthttp.RequestCtx) {
	// Get query parameters for filtering
	scope := string(ctx.QueryArgs().Peek("scope"))
	scopeID := string(ctx.QueryArgs().Peek("scope_id"))

	// If scope/scopeID filters are specified, use the existing non-paginated path
	if scope != "" || scopeID != "" {
		rules, err := h.configStore.GetRoutingRulesByScope(ctx, scope, scopeID)
		if err != nil {
			SendError(ctx, 500, "Failed to get routing rules")
			return
		}
		response := make([]configstoreTables.TableRoutingRule, 0, len(rules))
		for _, rule := range rules {
			response = append(response, rule)
		}
		SendJSON(ctx, map[string]interface{}{
			"rules":       response,
			"count":       len(response),
			"total_count": len(response),
			"limit":       len(response),
			"offset":      0,
		})
		return
	}

	// Check for pagination parameters
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))
	search := string(ctx.QueryArgs().Peek("search"))

	if limitStr != "" || offsetStr != "" || search != "" {
		// Paginated path
		params := configstore.RoutingRulesQueryParams{
			Search: search,
		}
		if limitStr != "" {
			n, err := strconv.Atoi(limitStr)
			if err != nil {
				SendError(ctx, 400, "Invalid limit parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid limit parameter: must be non-negative")
				return
			}
			params.Limit = n
		}
		if offsetStr != "" {
			n, err := strconv.Atoi(offsetStr)
			if err != nil {
				SendError(ctx, 400, "Invalid offset parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid offset parameter: must be non-negative")
				return
			}
			params.Offset = n
		}

		params.Limit, params.Offset = ClampPaginationParams(params.Limit, params.Offset)
		rules, totalCount, err := h.configStore.GetRoutingRulesPaginated(ctx, params)
		if err != nil {
			logger.Error("failed to retrieve routing rules: %v", err)
			SendError(ctx, 500, "Failed to retrieve routing rules")
			return
		}
		if rules == nil {
			rules = []configstoreTables.TableRoutingRule{}
		}
		SendJSON(ctx, map[string]interface{}{
			"rules":       rules,
			"count":       len(rules),
			"total_count": totalCount,
			"limit":       params.Limit,
			"offset":      params.Offset,
		})
		return
	}

	// Non-paginated path: return all routing rules
	rules, err := h.configStore.GetRoutingRules(ctx)
	if err != nil {
		logger.Error("failed to retrieve routing rules: %v", err)
		SendError(ctx, 500, "Failed to retrieve routing rules")
		return
	}
	if rules == nil {
		rules = []configstoreTables.TableRoutingRule{}
	}
	SendJSON(ctx, map[string]interface{}{
		"rules":       rules,
		"count":       len(rules),
		"total_count": len(rules),
		"limit":       len(rules),
		"offset":      0,
	})
}

// getRoutingRule retrieves a single routing rule by ID from database
func (h *GovernanceHandler) getRoutingRule(ctx *fasthttp.RequestCtx) {
	ruleID := ctx.UserValue("rule_id").(string)

	rule, err := h.configStore.GetRoutingRule(ctx, ruleID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Routing rule not found")
			return
		}
		logger.Error("failed to get routing rule: %v", err)
		SendError(ctx, 500, "Failed to retrieve routing rule")
		return
	}

	SendJSON(ctx, map[string]interface{}{
		"rule": rule,
	})
}

// createRoutingRule creates a new routing rule
func (h *GovernanceHandler) createRoutingRule(ctx *fasthttp.RequestCtx) {
	// Parse request body
	var req CreateRoutingRuleRequest
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}

	// Validate required fields
	if req.Name == "" {
		SendError(ctx, 400, "name field is required")
		return
	}

	if err := governance.ValidateRoutingCELExpression(req.CelExpression); err != nil {
		SendError(ctx, 400, err.Error())
		return
	}

	// Validate targets
	if len(req.Targets) == 0 {
		SendError(ctx, 400, "at least one target is required")
		return
	}
	if err := validateRoutingTargets(req.Targets); err != nil {
		SendError(ctx, 400, err.Error())
		return
	}
	if err := validateRoutingFallbacks(req.Fallbacks); err != nil {
		SendError(ctx, 400, err.Error())
		return
	}

	// Set defaults and normalize scope/scope_id
	scope := req.Scope
	if scope == "" {
		scope = "global"
	}

	// Validate scope value before normalization
	if err := validateRoutingScope(scope); err != nil {
		SendError(ctx, 400, err.Error())
		return
	}

	// Validate: scope_id required for non-global scopes; must be nil/empty for global
	if scope == "global" {
		req.ScopeID = nil // normalize: global rules must not have scope_id
	} else if req.ScopeID == nil || *req.ScopeID == "" {
		SendError(ctx, 400, "scope_id field is required when scope is not global")
		return
	}

	// Build targets
	ruleID := uuid.NewString()
	targets := make([]configstoreTables.TableRoutingTarget, 0, len(req.Targets))
	for _, t := range req.Targets {
		targets = append(targets, configstoreTables.TableRoutingTarget{
			Provider: t.Provider,
			Model:    t.Model,
			KeyID:    t.KeyID,
			Weight:   t.Weight,
		})
	}

	// Create routing rule
	// Handle Enabled/ChainRule: nil means use DB default (true/false), otherwise use provided value
	enabled := req.Enabled
	if enabled == nil {
		enabled = gateway.Ptr(true)
	}
	chainRule := false // DB default
	if req.ChainRule != nil {
		chainRule = *req.ChainRule
	}
	rule := &configstoreTables.TableRoutingRule{
		ID:              ruleID,
		Name:            req.Name,
		Description:     req.Description,
		Enabled:         enabled,
		ChainRule:       chainRule,
		CelExpression:   req.CelExpression,
		Targets:         targets,
		Scope:           scope,
		ScopeID:         req.ScopeID,
		Priority:        req.Priority,
		ParsedFallbacks: req.Fallbacks,
		ParsedQuery:     req.Query,
	}

	// Create in database
	if err := h.configStore.CreateRoutingRule(ctx, rule); err != nil {
		if isRoutingPriorityConflict(err) {
			SendError(ctx, 409, fmt.Sprintf("Failed to create routing rule: %v", err))
			return
		}
		SendError(ctx, 500, fmt.Sprintf("Failed to create routing rule: %v", err))
		return
	}

	// Update in-memory store via manager callback
	if err := h.governanceManager.ReloadRoutingRule(ctx, rule.ID); err != nil {
		SendError(ctx, 500, fmt.Sprintf("Failed to reload routing rule in memory: %v, please restart gateway to sync with the database", err))
		return
	}

	SendJSON(ctx, map[string]interface{}{
		"message": "Routing rule created successfully",
		"rule":    rule,
	})
}

// isRoutingPriorityConflict reports whether err is the store's "priority already used in
// this scope" rejection. That is a client conflict (HTTP 409), not a server fault.
func isRoutingPriorityConflict(err error) bool {
	return err != nil && strings.Contains(err.Error(), "routing rule with priority") && strings.Contains(err.Error(), "already exists")
}

// updateRoutingRule updates an existing routing rule
func (h *GovernanceHandler) updateRoutingRule(ctx *fasthttp.RequestCtx) {
	ruleID := ctx.UserValue("rule_id").(string)

	// Parse request body
	var req UpdateRoutingRuleRequest
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, 400, "Invalid JSON")
		return
	}

	rule, err := h.configStore.GetRoutingRule(ctx, ruleID)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Routing rule not found")
			return
		}
		logger.Error("failed to get routing rule: %v", err)
		SendError(ctx, 500, "Failed to retrieve routing rule")
		return
	}

	// Update fields if provided
	if req.Name != nil && *req.Name != "" {
		rule.Name = *req.Name
	}
	if req.Description != nil {
		rule.Description = *req.Description
	}
	if req.Enabled != nil {
		rule.Enabled = req.Enabled
	}
	if req.ChainRule != nil {
		rule.ChainRule = *req.ChainRule
	}
	if req.CelExpression != nil {
		if err := governance.ValidateRoutingCELExpression(*req.CelExpression); err != nil {
			SendError(ctx, 400, err.Error())
			return
		}
		rule.CelExpression = *req.CelExpression
	}
	if req.Targets != nil {
		if len(req.Targets) == 0 {
			SendError(ctx, 400, "at least one routing target is required")
			return
		}
		if err := validateRoutingTargets(req.Targets); err != nil {
			SendError(ctx, 400, err.Error())
			return
		}
		newTargets := make([]configstoreTables.TableRoutingTarget, 0, len(req.Targets))
		for _, t := range req.Targets {
			newTargets = append(newTargets, configstoreTables.TableRoutingTarget{
				Provider: t.Provider,
				Model:    t.Model,
				KeyID:    t.KeyID,
				Weight:   t.Weight,
			})
		}
		rule.Targets = newTargets
	}
	if req.Priority != nil {
		rule.Priority = *req.Priority
	}
	if req.Query != nil {
		rule.ParsedQuery = req.Query
	}
	if req.Fallbacks != nil {
		if err := validateRoutingFallbacks(req.Fallbacks); err != nil {
			SendError(ctx, 400, err.Error())
			return
		}
		rule.ParsedFallbacks = req.Fallbacks
	}
	if req.Scope != nil && *req.Scope != "" {
		// Validate scope value before updating
		if err := validateRoutingScope(*req.Scope); err != nil {
			SendError(ctx, 400, err.Error())
			return
		}
		rule.Scope = *req.Scope
	}
	if req.ScopeID != nil {
		rule.ScopeID = req.ScopeID
	}

	// If scope is global, ensure scope_id is nil
	if rule.Scope == "global" {
		rule.ScopeID = nil
	} else if rule.ScopeID == nil || *rule.ScopeID == "" {
		SendError(ctx, 400, "scope_id field is required when scope is not global")
		return
	}

	// Update in database
	if err := h.configStore.UpdateRoutingRule(ctx, rule); err != nil {
		if isRoutingPriorityConflict(err) {
			SendError(ctx, 409, fmt.Sprintf("Failed to update routing rule in database: %v", err))
			return
		}
		SendError(ctx, 500, fmt.Sprintf("Failed to update routing rule in database: %v", err))
		return
	}

	// Update in-memory store via manager callback
	if err := h.governanceManager.ReloadRoutingRule(ctx, rule.ID); err != nil {
		SendError(ctx, 500, fmt.Sprintf("Failed to reload routing rule in memory: %v, please restart gateway to sync with the database", err))
		return
	}

	SendJSON(ctx, map[string]interface{}{
		"message": "Routing rule updated successfully",
		"rule":    rule,
	})
}

// deleteRoutingRule deletes a routing rule
func (h *GovernanceHandler) deleteRoutingRule(ctx *fasthttp.RequestCtx) {
	ruleID := ctx.UserValue("rule_id").(string)

	// Delete from database
	if err := h.configStore.DeleteRoutingRule(ctx, ruleID); err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 404, "Routing rule not found")
			return
		}
		SendError(ctx, 500, fmt.Sprintf("Failed to delete routing rule from database: %v", err))
		return
	}

	// Remove from in-memory store via manager callback (non-fatal: DB already updated)
	if err := h.governanceManager.RemoveRoutingRule(ctx, ruleID); err != nil {
		logger.Error("failed to remove routing rule from memory: %v", err)
	}

	SendJSON(ctx, map[string]interface{}{
		"message": "Routing rule deleted successfully",
	})
}

// ---------------------------------------------------------------------------
// Pricing Override Operations
// ---------------------------------------------------------------------------

// CreatePricingOverrideRequest is the request payload for creating a governance
// pricing override.
type CreatePricingOverrideRequest struct {
	Name          string                      `json:"name"`
	ScopeKind     modelcatalog.ScopeKind      `json:"scope_kind"`
	VirtualKeyID  *string                     `json:"virtual_key_id,omitempty"`
	ProviderID    *string                     `json:"provider_id,omitempty"`
	ProviderKeyID *string                     `json:"provider_key_id,omitempty"`
	MatchType     modelcatalog.MatchType      `json:"match_type"`
	Pattern       string                      `json:"pattern"`
	RequestTypes  []schemas.RequestType       `json:"request_types,omitempty"`
	Patch         modelcatalog.PricingOptions `json:"patch,omitempty"`
}

// nullableString tracks whether a JSON string field was explicitly present in
// the request body (even as null), so the merge logic can distinguish "omitted"
// (leave existing value) from "set to null" (clear the value).
type nullableString struct {
	Value *string
	Set   bool
}

func (n *nullableString) UnmarshalJSON(b []byte) error {
	n.Set = true
	if string(b) == "null" {
		n.Value = nil
		return nil
	}
	var s string
	if err := json.Unmarshal(b, &s); err != nil {
		return err
	}
	n.Value = &s
	return nil
}

// UpdatePricingOverrideRequest is the request payload for updating a governance
// pricing override. All fields except Patch are optional â€” omitted fields are
// merged from the existing record. Patch is always replaced in full.
type UpdatePricingOverrideRequest struct {
	Name          *string                      `json:"name,omitempty"`
	ScopeKind     *modelcatalog.ScopeKind      `json:"scope_kind,omitempty"`
	VirtualKeyID  nullableString               `json:"virtual_key_id"`
	ProviderID    nullableString               `json:"provider_id"`
	ProviderKeyID nullableString               `json:"provider_key_id"`
	MatchType     *modelcatalog.MatchType      `json:"match_type,omitempty"`
	Pattern       *string                      `json:"pattern,omitempty"`
	RequestTypes  []schemas.RequestType        `json:"request_types,omitempty"`
	Patch         *modelcatalog.PricingOptions `json:"patch,omitempty"`
}

func (h *GovernanceHandler) getPricingOverrides(ctx *fasthttp.RequestCtx) {
	// Parse filter parameters
	var scopeKind, virtualKeyID, providerID, providerKeyID *string
	if v := strings.TrimSpace(string(ctx.QueryArgs().Peek("scope_kind"))); v != "" {
		scopeKind = &v
	}
	if v := strings.TrimSpace(string(ctx.QueryArgs().Peek("virtual_key_id"))); v != "" {
		virtualKeyID = &v
	}
	if v := strings.TrimSpace(string(ctx.QueryArgs().Peek("provider_id"))); v != "" {
		providerID = &v
	}
	if v := strings.TrimSpace(string(ctx.QueryArgs().Peek("provider_key_id"))); v != "" {
		providerKeyID = &v
	}

	// Check for pagination parameters
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))
	search := string(ctx.QueryArgs().Peek("search"))

	if limitStr != "" || offsetStr != "" || search != "" {
		params := configstore.PricingOverridesQueryParams{
			Search:        search,
			ScopeKind:     scopeKind,
			VirtualKeyID:  virtualKeyID,
			ProviderID:    providerID,
			ProviderKeyID: providerKeyID,
		}
		if limitStr != "" {
			n, err := strconv.Atoi(limitStr)
			if err != nil {
				SendError(ctx, 400, "Invalid limit parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid limit parameter: must be non-negative")
				return
			}
			params.Limit = n
		}
		if offsetStr != "" {
			n, err := strconv.Atoi(offsetStr)
			if err != nil {
				SendError(ctx, 400, "Invalid offset parameter: must be a number")
				return
			}
			if n < 0 {
				SendError(ctx, 400, "Invalid offset parameter: must be non-negative")
				return
			}
			params.Offset = n
		}

		params.Limit, params.Offset = ClampPaginationParams(params.Limit, params.Offset)
		overrides, totalCount, err := h.configStore.GetPricingOverridesPaginated(ctx, params)
		if err != nil {
			logger.Error("failed to retrieve pricing overrides: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to retrieve pricing overrides")
			return
		}
		SendJSON(ctx, map[string]interface{}{
			"pricing_overrides": overrides,
			"count":             len(overrides),
			"total_count":       totalCount,
			"limit":             params.Limit,
			"offset":            params.Offset,
		})
		return
	}

	// Non-paginated path: return all matching overrides (backward compatible)
	filters := configstore.PricingOverrideFilters{
		ScopeKind:     scopeKind,
		VirtualKeyID:  virtualKeyID,
		ProviderID:    providerID,
		ProviderKeyID: providerKeyID,
	}
	overrides, err := h.configStore.GetPricingOverrides(ctx, filters)
	if err != nil {
		logger.Error("failed to retrieve pricing overrides: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to retrieve pricing overrides")
		return
	}

	SendJSON(ctx, map[string]interface{}{
		"pricing_overrides": overrides,
		"count":             len(overrides),
		"total_count":       len(overrides),
		"limit":             len(overrides),
		"offset":            0,
	})
}

func (h *GovernanceHandler) createPricingOverride(ctx *fasthttp.RequestCtx) {
	var req CreatePricingOverrideRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON")
		return
	}

	name, err := normalizeAndValidatePricingOverrideName(req.Name)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}

	// Blank IDs are stored as NULL, so validate the normalized form or a scope that needs an
	// ID would pass with "" and then never apply.
	req.VirtualKeyID = normalizeOptionalString(req.VirtualKeyID)
	req.ProviderID = normalizeOptionalString(req.ProviderID)
	req.ProviderKeyID = normalizeOptionalString(req.ProviderKeyID)
	shape := modelcatalog.PricingOverride{
		ScopeKind:     req.ScopeKind,
		VirtualKeyID:  req.VirtualKeyID,
		ProviderID:    req.ProviderID,
		ProviderKeyID: req.ProviderKeyID,
		MatchType:     req.MatchType,
		Pattern:       req.Pattern,
		RequestTypes:  req.RequestTypes,
	}
	if err := shape.IsValid(); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}

	patchJSON, err := sonic.Marshal(req.Patch)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid patch")
		return
	}
	if string(patchJSON) == "{}" || string(patchJSON) == "null" {
		SendError(ctx, fasthttp.StatusBadRequest, "patch must include at least one pricing field")
		return
	}

	now := time.Now()
	override := configstoreTables.TablePricingOverride{
		ID:               uuid.NewString(),
		Name:             name,
		ScopeKind:        string(req.ScopeKind),
		VirtualKeyID:     normalizeOptionalString(req.VirtualKeyID),
		ProviderID:       normalizeOptionalString(req.ProviderID),
		ProviderKeyID:    normalizeOptionalString(req.ProviderKeyID),
		MatchType:        string(req.MatchType),
		Pattern:          strings.TrimSpace(req.Pattern),
		RequestTypes:     req.RequestTypes,
		PricingPatchJSON: string(patchJSON),
		ConfigHash:       "",
		CreatedAt:        now,
		UpdatedAt:        now,
	}

	if err := h.configStore.CreatePricingOverride(ctx, &override); err != nil {
		logger.Error("failed to create pricing override: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to create pricing override")
		return
	}

	if err := h.governanceManager.UpsertPricingOverride(ctx, &override); err != nil {
		logger.Error("failed to upsert pricing override: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to upsert pricing override")
		return
	}
	SendJSONWithStatus(ctx, map[string]interface{}{
		"message":          "Pricing override created successfully",
		"pricing_override": override,
	}, fasthttp.StatusCreated)
}

func (h *GovernanceHandler) updatePricingOverride(ctx *fasthttp.RequestCtx) {
	id := ctx.UserValue("id").(string)

	var req UpdatePricingOverrideRequest
	if err := json.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON")
		return
	}

	existing, err := h.configStore.GetPricingOverrideByID(ctx, id)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, fasthttp.StatusNotFound, "Pricing override not found")
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to retrieve pricing override: %v", err))
		return
	}

	// Merge request fields onto the existing record; omitted fields keep their current values.
	merged := modelcatalog.PricingOverride{
		ScopeKind:     modelcatalog.ScopeKind(existing.ScopeKind),
		VirtualKeyID:  existing.VirtualKeyID,
		ProviderID:    existing.ProviderID,
		ProviderKeyID: existing.ProviderKeyID,
		MatchType:     modelcatalog.MatchType(existing.MatchType),
		Pattern:       existing.Pattern,
		RequestTypes:  existing.RequestTypes,
	}
	if req.ScopeKind != nil {
		merged.ScopeKind = *req.ScopeKind
		// Changing scope_kind resets all scope IDs; only what the request
		// explicitly provides will be kept.
		merged.VirtualKeyID = nil
		merged.ProviderID = nil
		merged.ProviderKeyID = nil
	}
	if req.VirtualKeyID.Set {
		merged.VirtualKeyID = req.VirtualKeyID.Value
	}
	if req.ProviderID.Set {
		merged.ProviderID = req.ProviderID.Value
	}
	if req.ProviderKeyID.Set {
		merged.ProviderKeyID = req.ProviderKeyID.Value
	}
	if req.MatchType != nil {
		merged.MatchType = *req.MatchType
	}
	if req.Pattern != nil {
		merged.Pattern = *req.Pattern
	}
	if req.RequestTypes != nil {
		merged.RequestTypes = req.RequestTypes
	}
	merged.VirtualKeyID = normalizeOptionalString(merged.VirtualKeyID)
	merged.ProviderID = normalizeOptionalString(merged.ProviderID)
	merged.ProviderKeyID = normalizeOptionalString(merged.ProviderKeyID)

	if err := merged.IsValid(); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}

	// Resolve name: use provided value or fall back to existing.
	nameStr := existing.Name
	if req.Name != nil {
		nameStr, err = normalizeAndValidatePricingOverrideName(*req.Name)
		if err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, err.Error())
			return
		}
	}

	// Patch JSON: always replace in full with whatever is provided (or keep existing if omitted).
	pricingPatchJSON := existing.PricingPatchJSON
	if req.Patch != nil {
		b, err := sonic.Marshal(req.Patch)
		if err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, "Invalid patch")
			return
		}
		if string(b) == "{}" || string(b) == "null" {
			SendError(ctx, fasthttp.StatusBadRequest, "patch must include at least one pricing field")
			return
		}
		pricingPatchJSON = string(b)
	}

	override := configstoreTables.TablePricingOverride{
		ID:               id,
		Name:             nameStr,
		ScopeKind:        string(merged.ScopeKind),
		VirtualKeyID:     normalizeOptionalString(merged.VirtualKeyID),
		ProviderID:       normalizeOptionalString(merged.ProviderID),
		ProviderKeyID:    normalizeOptionalString(merged.ProviderKeyID),
		MatchType:        string(merged.MatchType),
		Pattern:          strings.TrimSpace(merged.Pattern),
		RequestTypes:     merged.RequestTypes,
		PricingPatchJSON: pricingPatchJSON,
		ConfigHash:       existing.ConfigHash,
		CreatedAt:        existing.CreatedAt,
		UpdatedAt:        time.Now(),
	}

	if err := h.configStore.UpdatePricingOverride(ctx, &override); err != nil {
		logger.Error("failed to update pricing override: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to update pricing override")
		return
	}

	if err := h.governanceManager.UpsertPricingOverride(ctx, &override); err != nil {
		logger.Error("failed to upsert pricing override: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to upsert pricing override")
		return
	}
	SendJSON(ctx, map[string]interface{}{
		"message":          "Pricing override updated successfully",
		"pricing_override": override,
	})
}

func (h *GovernanceHandler) deletePricingOverride(ctx *fasthttp.RequestCtx) {
	id := ctx.UserValue("id").(string)
	if err := h.configStore.DeletePricingOverride(ctx, id); err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, fasthttp.StatusNotFound, "Pricing override not found")
			return
		}
		logger.Error("failed to delete pricing override: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to delete pricing override")
		return
	}

	if err := h.governanceManager.DeletePricingOverride(ctx, id); err != nil {
		logger.Warn("failed to delete pricing override from memory: %v", err)
	}
	SendJSON(ctx, map[string]interface{}{
		"message": "Pricing override deleted successfully",
	})
}

func normalizeAndValidatePricingOverrideName(name string) (string, error) {
	trimmed := strings.TrimSpace(name)
	if trimmed == "" {
		return "", errors.New("name is required")
	}
	return trimmed, nil
}

func normalizeOptionalString(value *string) *string {
	if value == nil {
		return nil
	}
	trimmed := strings.TrimSpace(*value)
	if trimmed == "" {
		return nil
	}
	return &trimmed
}

// validRoutingScopes contains the allowed scope values for routing rules
var validRoutingScopes = map[string]bool{
	"global":        true,
	"business_unit": true,
	"team":          true,
	"customer":      true,
	"virtual_key":   true,
	"user":          true,
}

// validateRoutingScope validates that the scope value is one of the allowed values
func validateRoutingScope(scope string) error {
	if scope == "" {
		return nil // Empty scope will default to "global" later
	}
	if !validRoutingScopes[scope] {
		return fmt.Errorf("invalid scope %q: must be one of: global, business_unit, team, customer, virtual_key, user", scope)
	}
	return nil
}

// validateRoutingTargets checks that all weights are positive, that no two
// targets share the same (provider, model, key_id) identity, and that all
// weights sum to 1.
func validateRoutingTargets(targets []RoutingTarget) error {
	seen := make(map[string]struct{}, len(targets))
	total := 0.0
	for _, t := range targets {
		if t.Weight < 0 {
			return fmt.Errorf("each target weight must be positive")
		}
		if t.KeyID != nil && *t.KeyID != "" && (t.Provider == nil || *t.Provider == "") {
			return fmt.Errorf("key_id requires provider to be set")
		}

		// Canonicalise identity: lowercase provider/model, treat nil == "".
		provider := ""
		if t.Provider != nil {
			provider = strings.ToLower(*t.Provider)
		}
		model := ""
		if t.Model != nil {
			model = strings.ToLower(*t.Model)
		}
		keyID := ""
		if t.KeyID != nil {
			keyID = *t.KeyID
		}
		key := provider + "|" + model + "|" + keyID
		if _, exists := seen[key]; exists {
			return fmt.Errorf("duplicate target entry: provider=%q model=%q key_id=%q", provider, model, keyID)
		}
		seen[key] = struct{}{}

		total += t.Weight
	}
	if math.Abs(total-1.0) > 0.001 {
		return fmt.Errorf("target weights must sum to 1, got %.4f", total)
	}
	return nil
}

// validateRoutingFallbacks ensures each fallback parses to a non-empty known provider via
// schemas.ParseModelString (e.g. "openai/gpt-4o", or "azure/" to use the incoming model).
func validateRoutingFallbacks(fallbacks []string) error {
	for i, fb := range fallbacks {
		if strings.TrimSpace(fb) == "" {
			return fmt.Errorf("fallbacks[%d] must not be empty", i)
		}
		provider, _ := schemas.ParseModelString(fb, "")
		if provider == "" {
			return fmt.Errorf("fallbacks[%d] %q is invalid: must use a known provider prefix (e.g. \"openai/gpt-4o\" or \"azure/\" for the incoming model)", i, fb)
		}
	}
	return nil
}

// quotaModelUsage is one entry in the quota endpoint's per-model breakdown: the budgets
// and rate limit (with their current usage) for a specific model governed under this VK.
// Mirrors how provider_configs surface per-provider governance.
type quotaModelUsage struct {
	ModelName string                            `json:"model_name"`
	Provider  *string                           `json:"provider,omitempty"` // nil means all providers
	Budgets   []configstoreTables.TableBudget   `json:"budgets,omitempty"`
	RateLimit *configstoreTables.TableRateLimit `json:"rate_limit,omitempty"`
}

// collectVKModelUsage loads the VK-scoped model configs for vk in a single query, then
// (1) reverse-maps the wildcard ("*") configs onto the VK and its provider configs â€” the
// same hydration hydrateVKGovernance performs â€” and (2) returns a per-model usage list
// built from the specific-model configs. Surfacing only VK-scoped governance keeps this
// self-service endpoint reporting the key's own usage (global/shared per-model limits are
// intentionally not exposed here). Returns an error on load failure so the endpoint fails
// closed (500) rather than silently returning empty governance â€” an empty result here is
// indistinguishable from a key that legitimately has no model configs.
func (h *GovernanceHandler) collectVKModelUsage(ctx context.Context, vk *configstoreTables.TableVirtualKey) ([]quotaModelUsage, error) {
	mcs, err := h.configStore.GetModelConfigsByScopeAndScopeIDs(ctx, configstoreTables.ModelConfigScopeVirtualKey, []string{vk.ID})
	if err != nil {
		logger.Error("failed to load model configs for VK quota: %v", err)
		return nil, err
	}

	ptrs := make([]*configstoreTables.TableModelConfig, len(mcs))
	for i := range mcs {
		ptrs[i] = &mcs[i]
	}
	applyVKGovernanceFromModelConfigs(vk, buildVKModelConfigIndex(ptrs))

	models := make([]quotaModelUsage, 0)
	for i := range mcs {
		mc := &mcs[i]
		if mc.ModelName == configstoreTables.ModelConfigAllModels {
			continue // wildcard configs are the VK-/provider-level governance handled above
		}
		models = append(models, quotaModelUsage{
			ModelName: mc.ModelName,
			Provider:  mc.Provider,
			Budgets:   mc.Budgets,
			RateLimit: mc.RateLimit,
		})
	}
	return models, nil
}

// quotaModelSpend is one model's actual usage drawn from request logs (independent of
// whether any governance config exists for that model) within a budget's current cycle.
type quotaModelSpend struct {
	Model         string  `json:"model"`
	Provider      string  `json:"provider,omitempty"`
	TotalRequests int64   `json:"total_requests"`
	TotalTokens   int64   `json:"total_tokens"`
	TotalCost     float64 `json:"total_cost"`
}

// quotaBudget is a VK budget plus the actual per-model spend (from request logs) accumulated
// in its current cycle [last_reset, now]. The TableBudget is embedded so the budget's own
// fields (id, max_limit, reset_duration, last_reset, current_usage, â€¦) render flat alongside
// the breakdown â€” no field is duplicated. The per-model totals reconcile with current_usage
// (both measured since last_reset). models is empty when logging is disabled.
type quotaBudget struct {
	configstoreTables.TableBudget
	Models []quotaModelSpend `json:"per_model_usage"`
}

// buildVKBudgetsWithUsage wraps each hydrated VK budget with its per-model actual usage,
// queried from request logs over that budget's current cycle [last_reset, now]. Per-budget
// because a VK's budgets can have independent reset cycles (e.g. daily + monthly). When
// logging is disabled (logManager == nil) the budgets are returned with an empty models list
// â€” that is the only case where per_model_usage is empty. A log-store query failure instead
// returns an error so the endpoint fails closed (500) rather than reporting empty usage that
// callers cannot distinguish from "logging disabled". Callers must hydrate vk.Budgets (via
// collectVKModelUsage) before calling this.
func (h *GovernanceHandler) buildVKBudgetsWithUsage(ctx context.Context, vk *configstoreTables.TableVirtualKey, now time.Time) ([]quotaBudget, error) {
	out := make([]quotaBudget, 0, len(vk.Budgets))
	for i := range vk.Budgets {
		b := &vk.Budgets[i]
		entry := quotaBudget{TableBudget: *b, Models: []quotaModelSpend{}}
		if h.logManager != nil {
			start := b.LastReset
			if b.CreatedAt.After(start) {
				start = b.CreatedAt
			}
			ranking, err := h.logManager.GetModelRankings(ctx, &logstore.SearchFilters{
				VirtualKeyIDs: []string{vk.ID},
				StartTime:     &start,
				EndTime:       &now,
			})
			if err != nil {
				logger.Error("failed to load per-model usage for VK quota (budget %s): %v", b.ID, err)
				return nil, err
			}
			if ranking != nil {
				for _, r := range ranking.Rankings {
					entry.Models = append(entry.Models, quotaModelSpend{
						Model:         r.Model,
						Provider:      r.Provider,
						TotalRequests: r.TotalRequests,
						TotalTokens:   r.TotalTokens,
						TotalCost:     r.TotalCost,
					})
				}
			}
		}
		out = append(out, entry)
	}
	return out, nil
}

// getVirtualKeyQuota handles GET /api/governance/virtual-keys/quota
// This is a self-service endpoint â€” no admin auth required. The VK value in the header is the credential.
func (h *GovernanceHandler) getVirtualKeyQuota(ctx *fasthttp.RequestCtx) {
	// Extract virtual key using the same logic as the inference path (lib/ctx.go):
	// x-uf-vk accepts any value; other headers require the sk-uf- prefix.
	var vkValue string
	if v := string(ctx.Request.Header.Peek("x-uf-vk")); v != "" {
		vkValue = v
	} else if v := governance.ParseVirtualKeyFromFastHTTPRequest(ctx); v != nil {
		vkValue = *v
	}
	if vkValue == "" {
		SendError(ctx, 401, "Missing virtual key. Provide it via x-uf-vk header, Authorization Bearer, x-api-key, or x-goog-api-key header.")
		return
	}

	vk, err := h.configStore.GetVirtualKeyQuotaByValue(ctx, vkValue)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, 401, "Virtual key not found")
			return
		}
		SendError(ctx, 500, "Failed to retrieve virtual key")
		return
	}

	// collectVKModelUsage hydrates the wildcard VK/provider governance (in place) and
	// returns the configured per-model limits â€” both from a single VK-scoped model-config load.
	// Fail closed: a load error must not degrade to empty governance (it would leave vk.Budgets
	// un-hydrated and report "budgets": [], silently hiding configured limits).
	models, err := h.collectVKModelUsage(ctx, vk)
	if err != nil {
		SendError(ctx, 500, "Failed to load model configurations")
		return
	}

	// Each budget carries its actual per-model spend (from request logs) for the current
	// cycle. Must run after collectVKModelUsage, which hydrates vk.Budgets.
	budgets, err := h.buildVKBudgetsWithUsage(ctx, vk, time.Now())
	if err != nil {
		SendError(ctx, 500, "Failed to load per-model usage")
		return
	}

	SendJSON(ctx, map[string]interface{}{
		"virtual_key_name": vk.Name,
		"is_active":        vk.IsActiveValue(),
		"budgets":          budgets,
		"rate_limit":       vk.RateLimit,
		"provider_configs": vk.ProviderConfigs,
		"model_configs":    models,
	})
}
