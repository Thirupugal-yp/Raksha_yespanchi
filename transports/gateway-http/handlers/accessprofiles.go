package handlers

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
)

type accessProfilePayload struct {
	ID               uint             `json:"id"`
	Name             string           `json:"name"`
	Description      string           `json:"description,omitempty"`
	IsActive         bool             `json:"is_active"`
	Version          int              `json:"version"`
	Tags             []string         `json:"tags,omitempty"`
	ProviderConfigs  []map[string]any `json:"provider_configs,omitempty"`
	Budgets          []map[string]any `json:"budgets,omitempty"`
	RateLimit        map[string]any   `json:"rate_limit,omitempty"`
	CalendarAligned  bool             `json:"calendar_aligned"`
	MCPToolGroups    []map[string]any `json:"mcp_tool_groups,omitempty"`
	MCPServers       []map[string]any `json:"mcp_servers,omitempty"`
	MCPToolOverrides []map[string]any `json:"mcp_tool_overrides,omitempty"`
	VirtualKeyIDs    []string         `json:"virtual_key_ids,omitempty"`
	RoleIDs          []uint           `json:"role_ids,omitempty"`
	CreatedAt        time.Time        `json:"created_at"`
	UpdatedAt        time.Time        `json:"updated_at"`
}

func accessProfileFromRow(row tables.TableAccessProfile) accessProfilePayload {
	spec := row.Spec()
	return accessProfilePayload{
		ID: row.ID, Name: row.Name, Description: row.Description, IsActive: row.IsActive,
		Version: row.Version, Tags: row.ParsedTags, CalendarAligned: row.CalendarAligned,
		ProviderConfigs:  specMapSlice(spec, "provider_configs"),
		Budgets:          specMapSlice(spec, "budgets"),
		RateLimit:        specMap(spec, "rate_limit"),
		MCPToolGroups:    specMapSlice(spec, "mcp_tool_groups"),
		MCPServers:       specMapSlice(spec, "mcp_servers"),
		MCPToolOverrides: specMapSlice(spec, "mcp_tool_overrides"),
		VirtualKeyIDs:    specStringSlice(spec, "virtual_key_ids"),
		RoleIDs:          specUintSlice(spec, "role_ids"),
		CreatedAt:        row.CreatedAt, UpdatedAt: row.UpdatedAt,
	}
}

func (p accessProfilePayload) toRow() tables.TableAccessProfile {
	return tables.TableAccessProfile{
		ID: p.ID, Name: p.Name, Description: p.Description, IsActive: p.IsActive,
		Version: p.Version, CalendarAligned: p.CalendarAligned, ParsedTags: p.Tags,
		ParsedSpec: map[string]any{
			"provider_configs":   p.ProviderConfigs,
			"budgets":            p.Budgets,
			"rate_limit":         p.RateLimit,
			"mcp_tool_groups":    p.MCPToolGroups,
			"mcp_servers":        p.MCPServers,
			"mcp_tool_overrides": p.MCPToolOverrides,
			"virtual_key_ids":    p.VirtualKeyIDs,
			"role_ids":           p.RoleIDs,
		},
		CreatedAt: p.CreatedAt, UpdatedAt: p.UpdatedAt,
	}
}

// applyAccessProfile writes profile grants onto VKs in DB, then reloads those
// VKs into governance memory so inference/MCP see the change immediately.
func (h *WorkspaceHandler) applyAccessProfile(ctx context.Context, row tables.TableAccessProfile) error {
	if err := propagateAccessProfile(ctx, h.store.ConfigStore, row); err != nil {
		return err
	}
	if h.governanceManager == nil {
		return nil
	}
	for _, vkID := range specStringSlice(row.Spec(), "virtual_key_ids") {
		if _, err := h.governanceManager.ReloadVirtualKey(ctx, vkID); err != nil {
			return fmt.Errorf("reload virtual key %s: %w", vkID, err)
		}
	}
	return nil
}

func (h *WorkspaceHandler) listAccessProfiles(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	rows, err := store.ListAccessProfiles(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to list access profiles")
		return
	}
	search := strings.ToLower(string(ctx.QueryArgs().Peek("search")))
	tagFilter := string(ctx.QueryArgs().Peek("tags"))
	activeFilter := string(ctx.QueryArgs().Peek("is_active"))
	items := make([]accessProfilePayload, 0, len(rows))
	for _, row := range rows {
		item := accessProfileFromRow(row)
		if search != "" && !strings.Contains(strings.ToLower(item.Name), search) && !strings.Contains(strings.ToLower(item.Description), search) {
			continue
		}
		if tagFilter != "" {
			wanted := map[string]bool{}
			for _, tag := range strings.Split(tagFilter, ",") {
				wanted[strings.TrimSpace(tag)] = true
			}
			matched := false
			for _, tag := range item.Tags {
				if wanted[tag] {
					matched = true
					break
				}
			}
			if !matched {
				continue
			}
		}
		if activeFilter == "true" && !item.IsActive {
			continue
		}
		if activeFilter == "false" && item.IsActive {
			continue
		}
		items = append(items, item)
	}
	limit := queryInt(ctx, "limit", 0)
	offset := queryInt(ctx, "offset", 0)
	total := len(items)
	if offset > total {
		offset = total
	}
	end := total
	if limit > 0 && offset+limit < end {
		end = offset + limit
	}
	if limit > 0 {
		items = items[offset:end]
	}
	SendJSON(ctx, map[string]any{"access_profiles": items, "count": len(items), "total_count": total})
}

func validateAccessProfilePayload(p accessProfilePayload) error {
	seenDur := make(map[string]bool, len(p.Budgets))
	for _, b := range p.Budgets {
		maxLimit, ok := apNumber(b["max_limit"])
		if !ok || maxLimit <= 0 {
			return fmt.Errorf("budget max_limit must be greater than 0")
		}
		dur, _ := b["reset_duration"].(string)
		dur = strings.TrimSpace(dur)
		if dur == "" {
			return fmt.Errorf("budget reset_duration is required")
		}
		if _, err := tables.ParseDuration(dur); err != nil {
			return fmt.Errorf("invalid budget reset_duration: %s", dur)
		}
		if seenDur[dur] {
			return fmt.Errorf("duplicate reset_duration in budgets: %s", dur)
		}
		seenDur[dur] = true
	}
	if len(p.RateLimit) > 0 {
		hasLimit := false
		if reqRaw, ok := p.RateLimit["request_max_limit"]; ok && reqRaw != nil {
			v, ok := apNumber(reqRaw)
			if !ok || v <= 0 {
				return fmt.Errorf("request_max_limit must be greater than 0")
			}
			hasLimit = true
			if dur, _ := p.RateLimit["request_reset_duration"].(string); strings.TrimSpace(dur) != "" {
				if _, err := tables.ParseDuration(strings.TrimSpace(dur)); err != nil {
					return fmt.Errorf("invalid request_reset_duration: %s", dur)
				}
			}
		}
		if tokRaw, ok := p.RateLimit["token_max_limit"]; ok && tokRaw != nil {
			v, ok := apNumber(tokRaw)
			if !ok || v <= 0 {
				return fmt.Errorf("token_max_limit must be greater than 0")
			}
			hasLimit = true
			if dur, _ := p.RateLimit["token_reset_duration"].(string); strings.TrimSpace(dur) != "" {
				if _, err := tables.ParseDuration(strings.TrimSpace(dur)); err != nil {
					return fmt.Errorf("invalid token_reset_duration: %s", dur)
				}
			}
		}
		if !hasLimit {
			return fmt.Errorf("rate_limit must specify request_max_limit or token_max_limit")
		}
	}
	return nil
}

func apNumber(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, true
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	default:
		return 0, false
	}
}

func (h *WorkspaceHandler) createAccessProfile(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	var payload accessProfilePayload
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid request payload")
		return
	}
	payload.Name = strings.TrimSpace(payload.Name)
	if payload.Name == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "name is required")
		return
	}
	if err := validateAccessProfilePayload(payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	existing, err := store.ListAccessProfiles(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to list access profiles")
		return
	}
	for _, row := range existing {
		if strings.EqualFold(row.Name, payload.Name) {
			SendError(ctx, fasthttp.StatusConflict, "a profile with this name already exists")
			return
		}
	}
	now := time.Now().UTC()
	row := payload.toRow()
	row.ID = 0
	row.Version = 1
	row.CreatedAt = now
	row.UpdatedAt = now
	if err := store.CreateAccessProfile(ctx, &row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to save access profile")
		return
	}
	if err := h.applyAccessProfile(ctx, row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("profile saved but failed to apply to virtual keys: %v", err))
		return
	}
	SendJSONWithStatus(ctx, map[string]any{"access_profile": accessProfileFromRow(row)}, fasthttp.StatusCreated)
}

func (h *WorkspaceHandler) getAccessProfile(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id, ok := pathUint(ctx, "id")
	if !ok {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid profile id")
		return
	}
	row, err := store.GetAccessProfile(ctx, id)
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "profile not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load access profile")
		return
	}
	SendJSON(ctx, map[string]any{
		"access_profile":   accessProfileFromRow(*row),
		"role_attachments": h.buildAccessProfileRoleAttachments(ctx, store, specUintSlice(row.Spec(), "role_ids")),
		"user_copy_count":  countAccessProfileCopies(rowsForCopyCount(store, ctx), row.ID),
	})
}

func (h *WorkspaceHandler) buildAccessProfileRoleAttachments(ctx *fasthttp.RequestCtx, store configstore.WorkspaceStore, roleIDs []uint) []map[string]any {
	if len(roleIDs) == 0 {
		return []map[string]any{}
	}
	roles, err := store.ListRBACRoles(ctx)
	if err != nil {
		return []map[string]any{}
	}
	wanted := map[uint]bool{}
	for _, id := range roleIDs {
		wanted[id] = true
	}
	out := make([]map[string]any, 0)
	for _, role := range roles {
		if wanted[role.ID] {
			out = append(out, map[string]any{"role_id": role.ID, "role_name": role.Name})
		}
	}
	return out
}

func rowsForCopyCount(store configstore.WorkspaceStore, ctx *fasthttp.RequestCtx) []tables.TableAccessProfile {
	rows, err := store.ListAccessProfiles(ctx)
	if err != nil {
		return nil
	}
	return rows
}

func countAccessProfileCopies(rows []tables.TableAccessProfile, profileID uint) int {
	count := 0
	for _, row := range rows {
		spec := row.Spec()
		if parent, ok := spec["parent_profile_id"].(float64); ok && uint(parent) == profileID {
			count++
		}
	}
	return count
}

func (h *WorkspaceHandler) updateAccessProfile(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id, ok := pathUint(ctx, "id")
	if !ok {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid profile id")
		return
	}
	existing, err := store.GetAccessProfile(ctx, id)
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "profile not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load access profile")
		return
	}
	current := accessProfileFromRow(*existing)
	var patch map[string]any
	if err := json.Unmarshal(ctx.PostBody(), &patch); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid request payload")
		return
	}
	raw, _ := json.Marshal(current)
	merged := map[string]any{}
	_ = json.Unmarshal(raw, &merged)
	for key, value := range patch {
		merged[key] = value
	}
	updatedRaw, _ := json.Marshal(merged)
	var updated accessProfilePayload
	if err := json.Unmarshal(updatedRaw, &updated); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid request payload")
		return
	}
	updated.Name = strings.TrimSpace(updated.Name)
	if updated.Name == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "name is required")
		return
	}
	if err := validateAccessProfilePayload(updated); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	if !strings.EqualFold(updated.Name, existing.Name) {
		others, err := store.ListAccessProfiles(ctx)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to list access profiles")
			return
		}
		for _, other := range others {
			if other.ID != existing.ID && strings.EqualFold(other.Name, updated.Name) {
				SendError(ctx, fasthttp.StatusConflict, "a profile with this name already exists")
				return
			}
		}
	}
	row := updated.toRow()
	// Keep spec keys the payload does not model (user_id, parent_profile_id, ...).
	for key, value := range existing.Spec() {
		if _, ok := row.ParsedSpec[key]; !ok {
			row.ParsedSpec[key] = value
		}
	}
	row.ID = existing.ID
	row.CreatedAt = existing.CreatedAt
	row.UpdatedAt = time.Now().UTC()
	row.Version = existing.Version + 1
	if err := store.UpdateAccessProfile(ctx, &row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to update access profile")
		return
	}
	if err := h.rollbackRemovedVirtualKeys(ctx, *existing, row); err != nil {
		_ = store.UpdateAccessProfile(ctx, existing)
		SendError(ctx, fasthttp.StatusBadGateway, "profile updated rollback failed: "+err.Error())
		return
	}
	if err := h.applyAccessProfile(ctx, row); err != nil {
		_ = store.UpdateAccessProfile(ctx, existing)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to apply profile to virtual keys: %v", err))
		return
	}
	SendJSON(ctx, map[string]any{"access_profile": accessProfileFromRow(row)})
}

// rollbackRemovedVirtualKeys revokes limits, provider and MCP grants the previous version of
// the profile applied and the new version no longer gives: on virtual keys detached from the
// profile, providers/servers removed from it, or everything when it is no longer active.
func (h *WorkspaceHandler) rollbackRemovedVirtualKeys(ctx context.Context, before, after tables.TableAccessProfile) error {
	if h.store == nil || h.store.ConfigStore == nil || !before.IsActive {
		return nil
	}
	cs := h.store.ConfigStore
	limitVKs, err := rollbackAccessProfileLimits(ctx, cs, before, &after)
	if h.governanceManager != nil {
		for _, vkID := range limitVKs {
			_, _ = h.governanceManager.ReloadVirtualKey(ctx, vkID)
		}
	}
	if err != nil {
		return err
	}
	if profileHasGrantSnapshots(ctx, cs, before.ID) {
		grantVKs, err := rollbackAccessProfileGrants(ctx, cs, before, &after)
		if h.governanceManager != nil {
			for _, vkID := range grantVKs {
				_, _ = h.governanceManager.ReloadVirtualKey(ctx, vkID)
			}
		}
		return err
	}
	beforeServers := specMapSlice(before.Spec(), "mcp_servers")
	if len(beforeServers) == 0 {
		return nil
	}
	kept := map[string]bool{}
	afterClients := map[uint]bool{}
	if after.IsActive {
		for _, id := range specStringSlice(after.Spec(), "virtual_key_ids") {
			kept[id] = true
		}
		for _, item := range specMapSlice(after.Spec(), "mcp_servers") {
			if id, err := resolveMCPClientID(ctx, cs, item); err == nil && id > 0 {
				afterClients[id] = true
			}
		}
	}
	droppedServers := make([]map[string]any, 0, len(beforeServers))
	for _, item := range beforeServers {
		if id, err := resolveMCPClientID(ctx, cs, item); err == nil && id > 0 && !afterClients[id] {
			droppedServers = append(droppedServers, item)
		}
	}

	touched := make([]string, 0)
	for _, vkID := range specStringSlice(before.Spec(), "virtual_key_ids") {
		servers := beforeServers
		if kept[vkID] {
			servers = droppedServers
		}
		if len(servers) == 0 {
			continue
		}
		scoped := before
		scoped.ParsedSpec = map[string]any{"virtual_key_ids": []string{vkID}, "mcp_servers": servers}
		if err := rollbackAccessProfileMCP(ctx, cs, scoped); err != nil {
			return err
		}
		touched = append(touched, vkID)
	}
	if h.governanceManager != nil {
		for _, vkID := range touched {
			_, _ = h.governanceManager.ReloadVirtualKey(ctx, vkID)
		}
	}
	return nil
}

func (h *WorkspaceHandler) deleteAccessProfile(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id, ok := pathUint(ctx, "id")
	if !ok {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid profile id")
		return
	}
	row, err := store.GetAccessProfile(ctx, id)
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "profile not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load access profile")
		return
	}
	if err := store.DeleteAccessProfile(ctx, id); isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "profile not found")
		return
	} else if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to delete access profile")
		return
	}
	// Deactivation already rolled this profile back; rolling back again would strip
	// budgets and MCP grants the keys had before the profile existed.
	if row.IsActive && h.store != nil && h.store.ConfigStore != nil {
		if _, err := rollbackAccessProfileLimits(ctx, h.store.ConfigStore, *row, nil); err != nil {
			SendError(ctx, fasthttp.StatusBadGateway, "profile deleted but failed to roll back budgets/rate limits: "+err.Error())
			return
		}
		if profileHasGrantSnapshots(ctx, h.store.ConfigStore, row.ID) {
			if _, err := rollbackAccessProfileGrants(ctx, h.store.ConfigStore, *row, nil); err != nil {
				SendError(ctx, fasthttp.StatusBadGateway, "profile deleted but failed to roll back provider/MCP grants: "+err.Error())
				return
			}
		} else if err := rollbackAccessProfileMCP(ctx, h.store.ConfigStore, *row); err != nil {
			SendError(ctx, fasthttp.StatusBadGateway, "profile deleted but failed to roll back MCP grants: "+err.Error())
			return
		}
		if h.governanceManager != nil {
			for _, vkID := range specStringSlice(row.Spec(), "virtual_key_ids") {
				_, _ = h.governanceManager.ReloadVirtualKey(ctx, vkID)
			}
		}
	}
	SendJSON(ctx, map[string]string{"message": "deleted"})
}

func (h *WorkspaceHandler) setAccessProfileActive(ctx *fasthttp.RequestCtx, active bool) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id, ok := pathUint(ctx, "id")
	if !ok {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid profile id")
		return
	}
	row, err := store.GetAccessProfile(ctx, id)
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "profile not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load access profile")
		return
	}
	before := *row
	row.IsActive = active
	row.UpdatedAt = time.Now().UTC()
	if err := store.UpdateAccessProfile(ctx, row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to update access profile")
		return
	}
	if !active {
		if err := h.rollbackRemovedVirtualKeys(ctx, before, *row); err != nil {
			SendError(ctx, fasthttp.StatusBadGateway, "profile deactivated but failed to roll back its grants: "+err.Error())
			return
		}
	}
	if active && h.store != nil && h.store.ConfigStore != nil {
		if err := h.applyAccessProfile(ctx, *row); err != nil {
			SendError(ctx, fasthttp.StatusBadGateway, "profile activated but failed to propagate to virtual keys: "+err.Error())
			return
		}
	}
	SendJSON(ctx, map[string]any{"access_profile": accessProfileFromRow(*row)})
}

func (h *WorkspaceHandler) activateAccessProfile(ctx *fasthttp.RequestCtx) {
	h.setAccessProfileActive(ctx, true)
}

func (h *WorkspaceHandler) deactivateAccessProfile(ctx *fasthttp.RequestCtx) {
	h.setAccessProfileActive(ctx, false)
}

func (h *WorkspaceHandler) cloneAccessProfile(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id, ok := pathUint(ctx, "id")
	if !ok {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid profile id")
		return
	}
	existing, err := store.GetAccessProfile(ctx, id)
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "profile not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load access profile")
		return
	}
	var body struct {
		Name string `json:"name"`
	}
	_ = json.Unmarshal(ctx.PostBody(), &body)
	clone := *existing
	clone.ID = 0
	now := time.Now().UTC()
	if name := strings.TrimSpace(body.Name); name != "" {
		profiles, _ := store.ListAccessProfiles(ctx)
		for _, p := range profiles {
			if strings.EqualFold(p.Name, name) {
				SendError(ctx, fasthttp.StatusConflict, "a profile with this name already exists")
				return
			}
		}
		clone.Name = name
	} else {
		targetName := existing.Name + " copy"
		profiles, _ := store.ListAccessProfiles(ctx)
		nameExists := false
		for _, p := range profiles {
			if strings.EqualFold(p.Name, targetName) {
				nameExists = true
				break
			}
		}
		if nameExists {
			clone.Name = fmt.Sprintf("%s (%s)", targetName, now.Format("15:04:05"))
		} else {
			clone.Name = targetName
		}
	}
	clone.IsActive = false
	clone.Version = 1
	clone.CreatedAt = now
	clone.UpdatedAt = now
	if err := store.CreateAccessProfile(ctx, &clone); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to clone access profile: "+err.Error())
		return
	}
	SendJSONWithStatus(ctx, map[string]any{"access_profile": accessProfileFromRow(clone)}, fasthttp.StatusCreated)
}

func (h *WorkspaceHandler) listUserAccessProfiles(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	targetUserID := pathID(ctx, "target_user_id")
	userLinks, _ := store.ListVirtualKeysForUser(ctx, targetUserID)
	userVKs := map[string]bool{}
	for _, link := range userLinks {
		userVKs[link.VirtualKeyID] = true
	}
	rows, err := store.ListAccessProfiles(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to list access profiles")
		return
	}
	items := make([]map[string]any, 0)
	var liveData map[string]any
	_ = liveData
	var govBudgets map[string]*tables.TableBudget
	var govRLs map[string]*tables.TableRateLimit
	if h.governanceManager != nil {
		if gd := h.governanceManager.GetGovernanceData(ctx); gd != nil {
			govBudgets = gd.Budgets
			govRLs = gd.RateLimits
		}
	}
	for _, row := range rows {
		if !row.IsActive {
			continue
		}
		spec := row.Spec()
		if specUserID, _ := spec["user_id"].(string); specUserID != "" && specUserID != targetUserID {
			continue
		}
		vkIDs := specStringSlice(spec, "virtual_key_ids")
		matched := specUserIDMatches(spec, targetUserID)
		if !matched {
			for _, vkID := range vkIDs {
				if userVKs[vkID] {
					matched = true
					break
				}
			}
		}
		if !matched && len(vkIDs) > 0 {
			continue
		}
		parentID := row.ID
		if p, ok := spec["parent_profile_id"].(float64); ok {
			parentID = uint(p)
		}
		budgets := specMapSlice(spec, "budgets")
		rateLimit := specMap(spec, "rate_limit")
		// Overlay live counters from the managed virtual key so UI displays live usage instead of 0.
		if len(vkIDs) > 0 && h.store != nil && h.store.ConfigStore != nil {
			var liveVK *tables.TableVirtualKey
			for _, id := range vkIDs {
				if v, err := h.store.ConfigStore.GetVirtualKey(ctx, id); err == nil && v != nil {
					liveVK = v
					break
				}
			}
			if liveVK != nil {
				if len(budgets) > 0 {
					vkByDur := make(map[string]tables.TableBudget, len(liveVK.Budgets))
					for _, b := range liveVK.Budgets {
						vkByDur[b.ResetDuration] = b
					}
					enriched := make([]map[string]any, len(budgets))
					for i, b := range budgets {
						cp := make(map[string]any, len(b)+3)
						for k, v := range b {
							cp[k] = v
						}
						dur, _ := b["reset_duration"].(string)
						if vb, ok := vkByDur[dur]; ok {
							cp["id"] = vb.ID
							cur := vb.CurrentUsage
							lr := vb.LastReset
							if liveB, ok := govBudgets[vb.ID]; ok && liveB != nil {
								cur = liveB.CurrentUsage
								lr = liveB.LastReset
							}
							cp["current_usage"] = cur
							if !lr.IsZero() {
								cp["last_reset"] = lr.UTC().Format(time.RFC3339Nano)
							}
						}
						enriched[i] = cp
					}
					budgets = enriched
				}
				if rateLimit != nil && liveVK.RateLimitID != nil && *liveVK.RateLimitID != "" {
					rl := liveVK.RateLimit
					if liveRL, ok := govRLs[*liveVK.RateLimitID]; ok && liveRL != nil {
						rl = liveRL
					}
					if rl != nil {
						cp := make(map[string]any, len(rateLimit)+4)
						for k, v := range rateLimit {
							cp[k] = v
						}
						cp["token_current_usage"] = rl.TokenCurrentUsage
						cp["request_current_usage"] = rl.RequestCurrentUsage
						if !rl.TokenLastReset.IsZero() {
							cp["token_last_reset"] = rl.TokenLastReset.UTC().Format(time.RFC3339Nano)
						}
						if !rl.RequestLastReset.IsZero() {
							cp["request_last_reset"] = rl.RequestLastReset.UTC().Format(time.RFC3339Nano)
						}
						rateLimit = cp
					}
				}
			}
		}
		item := map[string]any{
			"id": row.ID, "name": row.Name, "is_active": row.IsActive,
			"user_id": targetUserID, "parent_profile_id": parentID,
			"calendar_aligned": row.CalendarAligned,
			"provider_configs": specMapSlice(spec, "provider_configs"),
			"budgets":          budgets,
			"rate_limit":       rateLimit,
			"virtual_key_ids":  vkIDs,
			"created_at":       row.CreatedAt, "updated_at": row.UpdatedAt,
		}
		items = append(items, item)
	}
	SendJSON(ctx, map[string]any{"access_profiles": items})
}

func specUserIDMatches(spec map[string]any, userID string) bool {
	if spec == nil || userID == "" {
		return false
	}
	if v, ok := spec["user_id"].(string); ok && v == userID {
		return true
	}
	return false
}
