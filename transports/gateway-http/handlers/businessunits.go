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
	"gorm.io/gorm"
)

type businessUnitPayload struct {
	ID         string         `json:"id"`
	Name       string         `json:"name"`
	CustomerID *string        `json:"customer_id,omitempty"`
	TeamIDs    []string       `json:"team_ids,omitempty"`
	Budget     map[string]any `json:"budget,omitempty"`
	RateLimit  map[string]any `json:"rate_limit,omitempty"`
	CreatedAt  time.Time      `json:"created_at"`
	UpdatedAt  time.Time      `json:"updated_at"`
}

func businessUnitFromRow(row tables.TableBusinessUnit) businessUnitPayload {
	return businessUnitPayload{
		ID: row.ID, Name: row.Name, CustomerID: row.CustomerID, TeamIDs: row.ParsedTeamIDs,
		Budget: row.ParsedBudget, RateLimit: row.ParsedRateLimit,
		CreatedAt: row.CreatedAt, UpdatedAt: row.UpdatedAt,
	}
}

func (h *WorkspaceHandler) configStoreOrNil() configstore.ConfigStore {
	if h == nil || h.store == nil {
		return nil
	}
	return h.store.ConfigStore
}

func cloneStringAnyMap(src map[string]any) map[string]any {
	if src == nil {
		return nil
	}
	dst := make(map[string]any, len(src))
	for k, v := range src {
		dst[k] = v
	}
	return dst
}

func (h *WorkspaceHandler) overlayLiveBusinessUnits(ctx *fasthttp.RequestCtx, rows []tables.TableBusinessUnit) {
	if h == nil || h.governanceManager == nil || len(rows) == 0 {
		return
	}
	data := h.governanceManager.GetGovernanceData(ctx)
	if data == nil {
		return
	}
	for i := range rows {
		if rows[i].ParsedBudget != nil && len(data.Budgets) > 0 {
			if live, ok := data.Budgets["bu_"+rows[i].ID]; ok && live != nil {
				cloned := cloneStringAnyMap(rows[i].ParsedBudget)
				cloned["current_usage"] = live.CurrentUsage
				if !live.LastReset.IsZero() {
					cloned["last_reset"] = live.LastReset.UTC().Format(time.RFC3339)
				}
				rows[i].ParsedBudget = cloned
			}
		}
		if rows[i].ParsedRateLimit != nil && len(data.RateLimits) > 0 {
			if live, ok := data.RateLimits["bu_rl_"+rows[i].ID]; ok && live != nil {
				cloned := cloneStringAnyMap(rows[i].ParsedRateLimit)
				if live.TokenMaxLimit != nil {
					cloned["token_current_usage"] = live.TokenCurrentUsage
					if !live.TokenLastReset.IsZero() {
						cloned["token_last_reset"] = live.TokenLastReset.UTC().Format(time.RFC3339)
					}
				}
				if live.RequestMaxLimit != nil {
					cloned["request_current_usage"] = live.RequestCurrentUsage
					if !live.RequestLastReset.IsZero() {
						cloned["request_last_reset"] = live.RequestLastReset.UTC().Format(time.RFC3339)
					}
				}
				rows[i].ParsedRateLimit = cloned
			}
		}
	}
}

func (h *WorkspaceHandler) reloadBusinessUnitIndex(ctx *fasthttp.RequestCtx) {
	if h == nil || h.governanceManager == nil {
		return
	}
	if reloader, ok := h.governanceManager.(interface {
		ReloadBusinessUnitTeamIndex(ctx context.Context)
	}); ok {
		reloader.ReloadBusinessUnitTeamIndex(ctx)
	}
}

func (h *WorkspaceHandler) deleteBusinessUnitMemory(ctx *fasthttp.RequestCtx, id string) {
	if h == nil || h.governanceManager == nil || id == "" {
		return
	}
	if evicter, ok := h.governanceManager.(interface {
		DeleteBusinessUnitInMemory(ctx context.Context, buID string)
	}); ok {
		evicter.DeleteBusinessUnitInMemory(ctx, id)
	}
}

func (h *WorkspaceHandler) listBusinessUnits(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	rows, err := store.ListBusinessUnits(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to list business units")
		return
	}
	h.overlayLiveBusinessUnits(ctx, rows)
	search := strings.ToLower(string(ctx.QueryArgs().Peek("search")))
	items := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		if search != "" && !strings.Contains(strings.ToLower(row.Name), search) {
			continue
		}
		items = append(items, map[string]any{
			"id": row.ID, "name": row.Name, "customer_id": row.CustomerID, "team_count": len(row.ParsedTeamIDs),
			"team_ids":   row.ParsedTeamIDs,
			"budget":     row.ParsedBudget,
			"rate_limit": row.ParsedRateLimit,
			"created_at": row.CreatedAt, "updated_at": row.UpdatedAt,
		})
	}
	total := len(items)
	// all=true returns every unit (pickers and the BU page filter on the client). Otherwise
	// page through with page/limit or, like the other governance lists, limit/offset.
	if strings.EqualFold(string(ctx.QueryArgs().Peek("all")), "true") {
		SendJSON(ctx, map[string]any{
			"business_units": items,
			"total":          total,
			"total_count":    total,
			"page":           1,
			"limit":          total,
			"offset":         0,
		})
		return
	}
	page := queryInt(ctx, "page", 1)
	limit := queryInt(ctx, "limit", 20)
	if page < 1 {
		page = 1
	}
	if limit < 1 {
		limit = 20
	}
	start := (page - 1) * limit
	if raw := string(ctx.QueryArgs().Peek("offset")); raw != "" {
		start = queryInt(ctx, "offset", 0)
		if start < 0 {
			start = 0
		}
		page = start/limit + 1
	}
	if start > total {
		start = total
	}
	end := start + limit
	if end > total {
		end = total
	}
	SendJSON(ctx, map[string]any{
		"business_units": items[start:end],
		"total":          total,
		"total_count":    total,
		"page":           page,
		"limit":          limit,
		"offset":         start,
	})
}

// validateBusinessUnitCustomer returns an error message when customerID names no customer.
func (h *WorkspaceHandler) validateBusinessUnitCustomer(ctx *fasthttp.RequestCtx, customerID *string) (int, string) {
	id := strPtrValue(customerID)
	if id == "" || h.store == nil || h.store.ConfigStore == nil {
		return 0, ""
	}
	cust, err := h.store.ConfigStore.GetCustomer(ctx, id)
	if isStoreNotFound(err) || (err == nil && cust == nil) {
		return fasthttp.StatusBadRequest, "customer not found"
	}
	if err != nil {
		return fasthttp.StatusInternalServerError, "failed to load customer"
	}
	return 0, ""
}

func (h *WorkspaceHandler) createBusinessUnit(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	var body struct {
		Name       string         `json:"name"`
		CustomerID *string        `json:"customer_id"`
		Budget     map[string]any `json:"budget"`
		RateLimit  map[string]any `json:"rate_limit"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &body); err != nil || strings.TrimSpace(body.Name) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "name is required")
		return
	}
	if status, msg := h.validateBusinessUnitCustomer(ctx, body.CustomerID); status != 0 {
		SendError(ctx, status, msg)
		return
	}
	businessUnitWriteMu.Lock()
	defer businessUnitWriteMu.Unlock()
	existing, err := store.ListBusinessUnits(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to list business units")
		return
	}
	for _, row := range existing {
		if strings.EqualFold(row.Name, body.Name) {
			SendError(ctx, fasthttp.StatusConflict, "a business unit with this name already exists")
			return
		}
	}
	now := time.Now().UTC()
	var custID *string
	if body.CustomerID != nil && strings.TrimSpace(*body.CustomerID) != "" {
		trimmed := strings.TrimSpace(*body.CustomerID)
		custID = &trimmed
	}
	row := tables.TableBusinessUnit{
		ID: newEntityID(), Name: strings.TrimSpace(body.Name), CustomerID: custID,
		ParsedTeamIDs: []string{}, CreatedAt: now, UpdatedAt: now,
	}
	if err := applyBusinessUnitBudget(&row, body.Budget); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	if err := applyBusinessUnitRateLimit(&row, body.RateLimit); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	if custID != nil && *custID != "" && h.store != nil && h.store.ConfigStore != nil {
		if err := checkCustomerBUBudgetAllocation(ctx, h.store.ConfigStore, nil, *custID, "", buLimitsFromBU(&row), nil); err != nil {
			sendBudgetAllocationError(ctx, err)
			return
		}
	}
	if err := store.CreateBusinessUnit(ctx, &row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to save business unit")
		return
	}
	h.reloadBusinessUnitIndex(ctx)
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnBusinessUnitCreated(ctx, &row)
	}
	SendJSON(ctx, map[string]any{"business_unit": businessUnitFromRow(row)})
}

func (h *WorkspaceHandler) updateBusinessUnit(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id := pathID(ctx, "id")
	var body struct {
		Name       string          `json:"name"`
		CustomerID *string         `json:"customer_id"`
		Budget     *map[string]any `json:"budget"`
		RateLimit  *map[string]any `json:"rate_limit"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &body); err != nil || strings.TrimSpace(body.Name) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "name is required")
		return
	}
	if status, msg := h.validateBusinessUnitCustomer(ctx, body.CustomerID); status != 0 {
		SendError(ctx, status, msg)
		return
	}
	businessUnitWriteMu.Lock()
	defer businessUnitWriteMu.Unlock()
	row, err := store.GetBusinessUnit(ctx, id)
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "business unit not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load business unit")
		return
	}
	// Changing the BU's customer must not leave a team of another customer inside it.
	if body.CustomerID != nil && strPtrValue(body.CustomerID) != strPtrValue(row.CustomerID) && strPtrValue(body.CustomerID) != "" && h.store != nil && h.store.ConfigStore != nil {
		probe := *row
		newCustomer := strPtrValue(body.CustomerID)
		probe.CustomerID = &newCustomer
		for _, teamID := range row.ParsedTeamIDs {
			team, tErr := h.store.ConfigStore.GetTeam(ctx, teamID)
			if tErr != nil || team == nil {
				continue
			}
			if msg := teamBusinessUnitCustomerConflict(team.Name, strPtrValue(team.CustomerID), &probe); msg != "" {
				SendError(ctx, fasthttp.StatusConflict, msg+" Remove the team from this business unit first.")
				return
			}
		}
	}
	name := strings.TrimSpace(body.Name)
	existing, err := store.ListBusinessUnits(ctx)
	if err == nil {
		for _, r := range existing {
			if r.ID != id && strings.EqualFold(r.Name, name) {
				SendError(ctx, fasthttp.StatusConflict, "a business unit with this name already exists")
				return
			}
		}
	}
	oldName := row.Name
	oldCustomerID := row.CustomerID
	row.Name = name
	if body.CustomerID != nil {
		if strings.TrimSpace(*body.CustomerID) != "" {
			trimmed := strings.TrimSpace(*body.CustomerID)
			row.CustomerID = &trimmed
		} else {
			row.CustomerID = nil
		}
	}
	if body.Budget != nil {
		if err := applyBusinessUnitBudget(row, *body.Budget); err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, err.Error())
			return
		}
	}
	if body.RateLimit != nil {
		if err := applyBusinessUnitRateLimit(row, *body.RateLimit); err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, err.Error())
			return
		}
	}
	if h.store != nil && h.store.ConfigStore != nil {
		buLimits := buLimitsFromBU(row)
		targetCustomer := strPtrValue(row.CustomerID)
		if targetCustomer != "" && (body.Budget != nil || body.CustomerID != nil) {
			if err := checkCustomerBUBudgetAllocation(ctx, h.store.ConfigStore, nil, targetCustomer, row.ID, buLimits, nil); err != nil {
				sendBudgetAllocationError(ctx, err)
				return
			}
		}
		if body.Budget != nil {
			if err := checkTeamsUnderBUBudget(ctx, h.store.ConfigStore, nil, row.ID, "", nil, buLimits); err != nil {
				sendBudgetAllocationError(ctx, err)
				return
			}
		}
	}
	row.UpdatedAt = time.Now().UTC()
	if err := store.UpdateBusinessUnit(ctx, row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to update business unit")
		return
	}
	h.reloadBusinessUnitIndex(ctx)
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnBusinessUnitUpdated(ctx, row, oldName, oldCustomerID)
	}
	updatedRows := []tables.TableBusinessUnit{*row}
	h.overlayLiveBusinessUnits(ctx, updatedRows)
	SendJSON(ctx, map[string]any{"business_unit": businessUnitFromRow(updatedRows[0])})
}

func (h *WorkspaceHandler) getBusinessUnit(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	row, err := store.GetBusinessUnit(ctx, pathID(ctx, "id"))
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "business unit not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load business unit")
		return
	}
	rows := []tables.TableBusinessUnit{*row}
	h.overlayLiveBusinessUnits(ctx, rows)
	live := rows[0]
	SendJSON(ctx, map[string]any{
		"id": live.ID, "name": live.Name, "customer_id": live.CustomerID, "team_count": len(live.ParsedTeamIDs),
		"team_ids": live.ParsedTeamIDs,
		"budget":   live.ParsedBudget, "rate_limit": live.ParsedRateLimit,
		"created_at": live.CreatedAt, "updated_at": live.UpdatedAt,
	})
}

func (h *WorkspaceHandler) deleteBusinessUnit(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id := pathID(ctx, "id")
	row, _ := store.GetBusinessUnit(ctx, id)
	if err := store.DeleteBusinessUnit(ctx, id); isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "business unit not found")
		return
	} else if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to delete business unit")
		return
	}
	// Drop Browser AI Target Domains / Guard Rules / Browser Settings scoped to this BU.
	if h.store != nil && h.store.ConfigStore != nil {
		purgeBrowserAIGovernanceScope(ctx, h.store.ConfigStore.DB(), "business_unit", id)
	}
	h.deleteBusinessUnitMemory(ctx, id)
	h.reloadBusinessUnitIndex(ctx)
	if h.promptLifecycle != nil && row != nil {
		_ = h.promptLifecycle.OnBusinessUnitDeleted(ctx, row)
	}
	SendJSON(ctx, map[string]string{"message": "deleted"})
}

func (h *WorkspaceHandler) listBusinessUnitTeams(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	row, err := store.GetBusinessUnit(ctx, pathID(ctx, "id"))
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "business unit not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load business unit")
		return
	}
	teams := []map[string]any{}
	if h.store != nil && h.store.ConfigStore != nil {
		allTeams, err := h.store.ConfigStore.GetTeams(ctx, "")
		if err == nil {
			wanted := map[string]bool{}
			for _, id := range row.ParsedTeamIDs {
				wanted[id] = true
			}
			for _, team := range allTeams {
				if wanted[team.ID] {
					teams = append(teams, map[string]any{"id": team.ID, "name": team.Name})
				}
			}
		}
	}
	SendJSON(ctx, map[string]any{"teams": teams, "total": len(teams)})
}

func (h *WorkspaceHandler) assignBusinessUnitTeam(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	id := pathID(ctx, "id")
	var body struct {
		TeamID string `json:"team_id"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &body); err != nil || strings.TrimSpace(body.TeamID) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "team_id is required")
		return
	}
	body.TeamID = strings.TrimSpace(body.TeamID)
	businessUnitWriteMu.Lock()
	defer businessUnitWriteMu.Unlock()
	row, err := store.GetBusinessUnit(ctx, id)
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "business unit not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load business unit")
		return
	}
	var team *tables.TableTeam
	if h.store != nil && h.store.ConfigStore != nil {
		team, err = h.store.ConfigStore.GetTeam(ctx, body.TeamID)
		if err != nil || team == nil {
			if err == nil || isStoreNotFound(err) {
				SendError(ctx, fasthttp.StatusNotFound, "team not found")
				return
			}
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to load team")
			return
		}
		if msg := teamBusinessUnitCustomerConflict(team.Name, strPtrValue(team.CustomerID), row); msg != "" {
			SendError(ctx, fasthttp.StatusConflict, msg)
			return
		}
	}
	if businessUnitHasTeam(row, body.TeamID) {
		_ = setTeamBusinessUnitColumn(ctx, h.configStoreOrNil(), body.TeamID, row.ID)
		SendJSON(ctx, map[string]string{"message": "team assigned"})
		return
	}
	// A team belongs to one business unit (governance_teams.business_unit_id holds one).
	others, err := businessUnitsOfTeam(ctx, store, body.TeamID)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to check the team's business unit")
		return
	}
	for _, other := range others {
		if other.ID != row.ID {
			SendError(ctx, fasthttp.StatusConflict, "This team is already in business unit \""+other.Name+"\". A team can belong to only one business unit — remove it there first.")
			return
		}
	}
	row.ParsedTeamIDs = append(row.ParsedTeamIDs, body.TeamID)
	row.UpdatedAt = time.Now().UTC()
	if err := store.UpdateBusinessUnit(ctx, row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to assign team")
		return
	}
	if err := setTeamBusinessUnitColumn(ctx, h.configStoreOrNil(), body.TeamID, row.ID); err != nil {
		logger.Error("failed to set business_unit_id on team %s: %v", body.TeamID, err)
	}
	h.reloadBusinessUnitIndex(ctx)
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnTeamAssignedToBusinessUnit(ctx, body.TeamID, row.ID)
	}
	SendJSON(ctx, map[string]string{"message": "team assigned"})
}

func (h *WorkspaceHandler) removeBusinessUnitTeam(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	businessUnitWriteMu.Lock()
	defer businessUnitWriteMu.Unlock()
	row, err := store.GetBusinessUnit(ctx, pathID(ctx, "id"))
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "business unit not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load business unit")
		return
	}
	teamID := pathID(ctx, "team_id")
	if !businessUnitHasTeam(row, teamID) {
		SendError(ctx, fasthttp.StatusNotFound, "team is not in this business unit")
		return
	}
	row.ParsedTeamIDs = removeTeamID(row.ParsedTeamIDs, teamID)
	row.UpdatedAt = time.Now().UTC()
	if err := store.UpdateBusinessUnit(ctx, row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to remove team")
		return
	}
	if cs := h.configStoreOrNil(); cs != nil && cs.DB() != nil {
		// Clear the team's column only when it points at this BU.
		if err := cs.DB().WithContext(ctx).Model(&tables.TableTeam{}).
			Where("id = ? AND business_unit_id = ?", teamID, row.ID).
			Update("business_unit_id", gorm.Expr("NULL")).Error; err != nil {
			logger.Error("failed to clear business_unit_id on team %s: %v", teamID, err)
		}
	}
	h.reloadBusinessUnitIndex(ctx)
	if h.promptLifecycle != nil {
		_ = h.promptLifecycle.OnTeamRemovedFromBusinessUnit(ctx, teamID, row.ID)
	}
	SendJSON(ctx, map[string]string{"message": "team removed"})
}

func (h *WorkspaceHandler) updateBusinessUnitGovernance(ctx *fasthttp.RequestCtx) {
	store := h.requireStore(ctx)
	if store == nil {
		return
	}
	businessUnitWriteMu.Lock()
	defer businessUnitWriteMu.Unlock()
	row, err := store.GetBusinessUnit(ctx, pathID(ctx, "id"))
	if isStoreNotFound(err) {
		SendError(ctx, fasthttp.StatusNotFound, "business unit not found")
		return
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to load business unit")
		return
	}
	var body struct {
		Budget    map[string]any `json:"budget"`
		RateLimit map[string]any `json:"rate_limit"`
	}
	if err := json.Unmarshal(ctx.PostBody(), &body); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid request payload")
		return
	}
	if len(body.Budget) > 0 {
		if err := applyBusinessUnitBudget(row, body.Budget); err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, err.Error())
			return
		}
	} else {
		row.ParsedBudget = nil
	}
	if err := applyBusinessUnitRateLimit(row, body.RateLimit); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	if h.store != nil && h.store.ConfigStore != nil {
		buLimits := buLimitsFromBU(row)
		if cust := strPtrValue(row.CustomerID); cust != "" {
			if err := checkCustomerBUBudgetAllocation(ctx, h.store.ConfigStore, nil, cust, row.ID, buLimits, nil); err != nil {
				sendBudgetAllocationError(ctx, err)
				return
			}
		}
		if err := checkTeamsUnderBUBudget(ctx, h.store.ConfigStore, nil, row.ID, "", nil, buLimits); err != nil {
			sendBudgetAllocationError(ctx, err)
			return
		}
	}
	row.UpdatedAt = time.Now().UTC()
	if err := store.UpdateBusinessUnit(ctx, row); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to update governance")
		return
	}
	h.reloadBusinessUnitIndex(ctx)
	updatedRows := []tables.TableBusinessUnit{*row}
	h.overlayLiveBusinessUnits(ctx, updatedRows)
	SendJSON(ctx, map[string]any{"business_unit": businessUnitFromRow(updatedRows[0])})
}

func applyBusinessUnitBudget(row *tables.TableBusinessUnit, budget map[string]any) error {
	if row == nil {
		return nil
	}
	if len(budget) == 0 {
		row.ParsedBudget = nil
		return nil
	}
	rawMax, hasMax := budget["max_limit"]
	if !hasMax || rawMax == nil {
		row.ParsedBudget = nil
		return nil
	}
	maxLimit, ok := businessUnitNumber(rawMax)
	if !ok {
		return fmt.Errorf("invalid budget max_limit")
	}
	if maxLimit < 0 {
		return fmt.Errorf("budget max_limit cannot be negative")
	}
	if maxLimit == 0 {
		row.ParsedBudget = nil
		return nil
	}
	reset := strings.TrimSpace(fmt.Sprint(budget["reset_duration"]))
	if _, hasDur := budget["reset_duration"]; !hasDur || reset == "" || reset == "<nil>" {
		reset = "1M"
	}
	switch reset {
	case "1h", "1d", "1w", "1M":
	default:
		return fmt.Errorf("invalid budget reset_duration %q (must be 1h, 1d, 1w, or 1M)", reset)
	}
	current := 0.0
	lastReset := ""
	if row.ParsedBudget != nil {
		if used, ok := businessUnitNumber(row.ParsedBudget["current_usage"]); ok {
			current = used
		}
		// Keep the saved period start while the period stays the same.
		if prevReset, _ := row.ParsedBudget["reset_duration"].(string); prevReset == reset {
			lastReset, _ = row.ParsedBudget["last_reset"].(string)
		}
	}
	row.ParsedBudget = map[string]any{
		"max_limit":      maxLimit,
		"current_usage":  current,
		"reset_duration": reset,
	}
	if lastReset != "" {
		row.ParsedBudget["last_reset"] = lastReset
	}
	return nil
}

func applyBusinessUnitRateLimit(row *tables.TableBusinessUnit, rate map[string]any) error {
	if row == nil {
		return nil
	}
	if len(rate) == 0 {
		row.ParsedRateLimit = nil
		return nil
	}
	var tokenMax, requestMax float64
	var tokenOK, requestOK bool
	if raw, has := rate["token_max_limit"]; has && raw != nil {
		tokenMax, tokenOK = businessUnitNumber(raw)
		if !tokenOK {
			return fmt.Errorf("invalid token_max_limit")
		}
		if tokenMax < 0 {
			return fmt.Errorf("token_max_limit cannot be negative")
		}
	}
	if raw, has := rate["request_max_limit"]; has && raw != nil {
		requestMax, requestOK = businessUnitNumber(raw)
		if !requestOK {
			return fmt.Errorf("invalid request_max_limit")
		}
		if requestMax < 0 {
			return fmt.Errorf("request_max_limit cannot be negative")
		}
	}
	if (!tokenOK || tokenMax <= 0) && (!requestOK || requestMax <= 0) {
		row.ParsedRateLimit = nil
		return nil
	}
	out := map[string]any{}
	prev := row.ParsedRateLimit
	if prev != nil {
		if used, ok := businessUnitNumber(prev["token_current_usage"]); ok {
			out["token_current_usage"] = used
		}
		if used, ok := businessUnitNumber(prev["request_current_usage"]); ok {
			out["request_current_usage"] = used
		}
	}
	// Keep a saved window start while that window's period stays the same.
	defer func() {
		if prev == nil || row.ParsedRateLimit == nil {
			return
		}
		for _, kind := range []string{"token", "request"} {
			oldReset, _ := prev[kind+"_reset_duration"].(string)
			newReset, _ := row.ParsedRateLimit[kind+"_reset_duration"].(string)
			if saved, ok := prev[kind+"_last_reset"].(string); ok && saved != "" && oldReset != "" && oldReset == newReset {
				row.ParsedRateLimit[kind+"_last_reset"] = saved
			}
		}
	}()
	if tokenOK && tokenMax > 0 {
		reset := "1h"
		if rawDur, has := rate["token_reset_duration"]; has && rawDur != nil {
			if s, ok := rawDur.(string); ok && strings.TrimSpace(s) != "" {
				reset = strings.TrimSpace(s)
			} else if !ok {
				return fmt.Errorf("invalid token_reset_duration")
			}
		}
		if _, err := tables.ParseDuration(reset); err != nil {
			return fmt.Errorf("invalid token_reset_duration %q", reset)
		}
		out["token_max_limit"] = tokenMax
		out["token_reset_duration"] = reset
		if _, ok := out["token_current_usage"]; !ok {
			out["token_current_usage"] = 0.0
		}
	}
	if requestOK && requestMax > 0 {
		reset := "1h"
		if rawDur, has := rate["request_reset_duration"]; has && rawDur != nil {
			if s, ok := rawDur.(string); ok && strings.TrimSpace(s) != "" {
				reset = strings.TrimSpace(s)
			} else if !ok {
				return fmt.Errorf("invalid request_reset_duration")
			}
		}
		if _, err := tables.ParseDuration(reset); err != nil {
			return fmt.Errorf("invalid request_reset_duration %q", reset)
		}
		out["request_max_limit"] = requestMax
		out["request_reset_duration"] = reset
		if _, ok := out["request_current_usage"]; !ok {
			out["request_current_usage"] = 0.0
		}
	}
	row.ParsedRateLimit = out
	return nil
}

func businessUnitNumber(value any) (float64, bool) {
	switch n := value.(type) {
	case float64:
		return n, true
	case float32:
		return float64(n), true
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	default:
		return 0, false
	}
}
