package handlers

import (
	"context"
	"slices"
	"sort"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
)

const (
	// promptExtraVirtualKeysParam holds VK IDs an ADMIN explicitly granted to a prompt on top
	// of the keys a user already inherits through team / business unit / customer / user.
	promptExtraVirtualKeysParam = "prompt_extra_virtual_keys"
	// VKReachPromptGrant marks keys that are reachable only because an admin granted them
	// to the prompt.
	VKReachPromptGrant = "prompt_grant"
)

// promptExtraVirtualKeysForVersion returns the admin-granted extra VK IDs stored on a version.
func promptExtraVirtualKeysForVersion(version *tables.TablePromptVersion) []string {
	if version == nil {
		return nil
	}
	values, configured := promptScopeStringList(version.ModelParams, promptExtraVirtualKeysParam)
	if !configured {
		return nil
	}
	return values
}

// virtualKeyMatchesPromptScope reports whether a key is selected by a prompt VK list. The list
// holds VK IDs; raw secret values are still accepted for rows that have not been migrated
// yet, but they are never produced or returned.
func virtualKeyMatchesPromptScope(scope []string, vk *tables.TableVirtualKey) bool {
	if vk == nil {
		return false
	}
	if promptAllowsValue(scope, vk.ID) {
		return true
	}
	if val := strings.TrimSpace(vk.Value.GetValue()); val != "" && promptAllowsValue(scope, val) {
		return true
	}
	return false
}

type assignableVKProvider struct {
	Provider          string   `json:"provider"`
	AllowedModels     []string `json:"allowed_models"`
	BlacklistedModels []string `json:"blacklisted_models,omitempty"`
}

type assignableVKMCP struct {
	ClientName string   `json:"client_name"`
	Tools      []string `json:"tools"`
}

type assignableVKBudget struct {
	MaxLimit      float64 `json:"max_limit"`
	CurrentUsage  float64 `json:"current_usage"`
	ResetDuration string  `json:"reset_duration"`
	Exhausted     bool    `json:"exhausted"`
}

// assignableVirtualKey is the Prompt Repository view of a key. It never carries the secret.
type assignableVirtualKey struct {
	ID          string                 `json:"id"`
	Name        string                 `json:"name"`
	Description string                 `json:"description,omitempty"`
	Source      string                 `json:"source"`
	ExpiresAt   *time.Time             `json:"expires_at,omitempty"`
	Providers   []assignableVKProvider `json:"providers"`
	MCP         []assignableVKMCP      `json:"mcp"`
	Budgets     []assignableVKBudget   `json:"budgets"`
}

func toAssignableVirtualKey(vk *tables.TableVirtualKey, source string) assignableVirtualKey {
	out := assignableVirtualKey{
		ID:          vk.ID,
		Name:        vk.Name,
		Description: vk.Description,
		Source:      source,
		ExpiresAt:   vk.ExpiresAt,
		Providers:   make([]assignableVKProvider, 0, len(vk.ProviderConfigs)),
		MCP:         make([]assignableVKMCP, 0, len(vk.MCPConfigs)),
		Budgets:     make([]assignableVKBudget, 0, len(vk.Budgets)),
	}
	for _, pc := range vk.ProviderConfigs {
		out.Providers = append(out.Providers, assignableVKProvider{
			Provider:          pc.Provider,
			AllowedModels:     append([]string{}, pc.AllowedModels...),
			BlacklistedModels: append([]string{}, pc.BlacklistedModels...),
		})
	}
	for _, mc := range vk.MCPConfigs {
		tools := append([]string{}, mc.ToolsToExecute...)
		if len(tools) == 0 {
			continue // empty tools_to_execute = no tools (deny by default)
		}
		out.MCP = append(out.MCP, assignableVKMCP{ClientName: mc.MCPClient.Name, Tools: tools})
	}
	for _, b := range vk.Budgets {
		out.Budgets = append(out.Budgets, assignableVKBudget{
			MaxLimit:      b.MaxLimit,
			CurrentUsage:  b.CurrentUsage,
			ResetDuration: b.ResetDuration,
			Exhausted:     b.MaxLimit > 0 && b.CurrentUsage >= b.MaxLimit,
		})
	}
	return out
}

// assignableVirtualKeysFor returns the keys the caller may use in Prompt Repository for a prompt.
//
//   - admins: every usable key.
//   - members: keys inherited through user / team / business unit / customer assignment, plus
//     keys an admin granted to this prompt; both narrowed by the prompt's own VK list.
//
// Only usable (active, not expired) keys are returned.
func assignableVirtualKeysFor(ctx context.Context, store configstore.ConfigStore, userID string, isAdmin bool, prompt *tables.TablePrompt) ([]assignableVirtualKey, error) {
	var version *tables.TablePromptVersion
	if prompt != nil {
		version = prompt.LatestVersion
	}
	restrict, restrictConfigured := promptVirtualKeyScopeForVersion(version)
	extra := promptExtraVirtualKeysForVersion(version)

	sources := map[string]string{}
	if isAdmin {
		all, err := store.GetVirtualKeys(ctx)
		if err != nil {
			return nil, err
		}
		for i := range all {
			sources[all[i].ID] = "admin"
		}
	} else {
		reach, err := ResolveAllowedVirtualKeySourcesForUser(ctx, store, userID)
		if err != nil {
			return nil, err
		}
		for id, src := range reach {
			sources[id] = src
		}
		for _, id := range extra {
			if _, ok := sources[id]; !ok {
				sources[id] = VKReachPromptGrant
			}
		}
	}

	now := time.Now().UTC()
	out := make([]assignableVirtualKey, 0, len(sources))
	for id, source := range sources {
		vk, err := store.GetVirtualKey(ctx, id)
		if err != nil || vk == nil {
			continue
		}
		if !vk.IsActiveValue() || vk.IsExpiredAt(now) {
			continue
		}
		// Admin-granted extras are exempt from the prompt's restrict list (same rule the gateway
		// applies at request time in memberVKAllowedForPrompt).
		if restrictConfigured && !slices.Contains(extra, vk.ID) && !virtualKeyMatchesPromptScope(restrict, vk) {
			continue
		}
		hydrateAssignableVKBudgets(ctx, store, vk)
		out = append(out, toAssignableVirtualKey(vk, source))
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Name != out[j].Name {
			return strings.ToLower(out[i].Name) < strings.ToLower(out[j].Name)
		}
		return out[i].ID < out[j].ID
	})
	return out, nil
}

// hydrateAssignableVKBudgets copies the VK dollar budget onto the key. Admin VK
// reads do the same: the live limit and usage live on the VK-scoped all-models
// config, not on the virtual-key row returned by GetVirtualKey.
func hydrateAssignableVKBudgets(ctx context.Context, store configstore.ConfigStore, vk *tables.TableVirtualKey) {
	if store == nil || vk == nil || vk.ID == "" {
		return
	}
	mc, err := store.GetModelConfig(ctx, tables.ModelConfigScopeVirtualKey, &vk.ID, tables.ModelConfigAllModels, nil)
	if err != nil || mc == nil {
		return
	}
	if len(mc.Budgets) > 0 || len(vk.Budgets) == 0 {
		vk.Budgets = mc.Budgets
	}
}

// getAssignableVirtualKeys handles GET /api/prompt-repo/assignable-virtual-keys?prompt_id=.
// The browser uses it instead of the VK list endpoints: it carries names, providers, models,
// MCP tools and budget state, never the VK secret.
func (h *PromptsHandler) getAssignableVirtualKeys(ctx *fasthttp.RequestCtx) {
	callerID, role := h.promptCallerIdentity(ctx)
	if callerID == "" && role == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "authentication required")
		return
	}
	isAdmin := isWorkspaceAdminRole(role)

	var prompt *tables.TablePrompt
	if promptID := strings.TrimSpace(string(ctx.QueryArgs().Peek("prompt_id"))); promptID != "" {
		// IDOR guard: the prompt must be one the caller can access (admins pass).
		if !h.checkPromptAccess(ctx, promptID) {
			SendError(ctx, fasthttp.StatusForbidden, "Forbidden")
			return
		}
		p, err := h.store.GetPromptByID(ctx, promptID)
		if err != nil || p == nil {
			SendError(ctx, fasthttp.StatusNotFound, "prompt not found")
			return
		}
		prompt = p
	}

	// Members are resolved by their own session user id only; a caller-supplied user id is ignored.
	keys, err := assignableVirtualKeysFor(ctx, h.store, callerID, isAdmin, prompt)
	if err != nil {
		logger.Error("failed to resolve assignable virtual keys: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "Failed to resolve virtual keys")
		return
	}
	SendJSON(ctx, map[string]any{
		"virtual_keys": keys,
		"count":        len(keys),
	})
}
