package handlers

import (
	"context"
	"fmt"
	"maps"
	"strings"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
)

// Reach sources describe WHY a user can use a virtual key. They are shown in the Prompt
// Repository so a member sees "inherited from team" and an admin can reason about budgets.
const (
	VKReachUser         = "user"
	VKReachTeam         = "team"
	VKReachBusinessUnit = "business_unit"
	VKReachCustomer     = "customer"
	VKReachLegacy       = "legacy"
)

// vkReachRank orders sources from most specific to least specific; the most specific
// source wins when the same key is reachable in several ways.
var vkReachRank = map[string]int{
	VKReachUser:         0,
	VKReachTeam:         1,
	VKReachBusinessUnit: 2,
	VKReachCustomer:     3,
	VKReachLegacy:       4,
}

func recordVKReach(out map[string]string, vkID, source string) {
	vkID = strings.TrimSpace(vkID)
	if vkID == "" {
		return
	}
	if prev, ok := out[vkID]; ok && vkReachRank[prev] <= vkReachRank[source] {
		return
	}
	out[vkID] = source
}

// ResolveAllowedVirtualKeyIDsForUser resolves all Virtual Key IDs accessible to a user.
// Access is inherited across these levels:
//  1. Direct user assignment (governance_virtual_key_users)
//  2. Team assignment for any team the user belongs to (governance_virtual_key_teams or vk.team_id)
//  3. Business unit that contains one of the user's teams (bu.team_ids OR team.business_unit_id)
//  4. Customer owning those teams or those business units (governance_virtual_key_customers or vk.customer_id)
func ResolveAllowedVirtualKeyIDsForUser(ctx context.Context, store configstore.ConfigStore, userID string) (map[string]bool, error) {
	sources, err := ResolveAllowedVirtualKeySourcesForUser(ctx, store, userID)
	if err != nil {
		return nil, err
	}
	allowed := make(map[string]bool, len(sources))
	for id := range sources {
		allowed[id] = true
	}
	return allowed, nil
}

// ResolveAllowedVirtualKeySourcesForUser is ResolveAllowedVirtualKeyIDsForUser plus the
// most specific reason (see VKReach*) each key is reachable.
func ResolveAllowedVirtualKeySourcesForUser(ctx context.Context, store configstore.ConfigStore, userID string) (map[string]string, error) {
	sources := make(map[string]string)
	if store == nil || strings.TrimSpace(userID) == "" {
		return sources, nil
	}

	ws, ok := configstore.AsWorkspaceStore(store)
	if !ok || ws == nil {
		return sources, nil
	}

	// 1. Direct user assignment
	if userLinks, err := ws.ListVirtualKeysForUser(ctx, userID); err == nil {
		for _, l := range userLinks {
			recordVKReach(sources, l.VirtualKeyID, VKReachUser)
		}
	}

	// 2. Teams the user belongs to
	teamMemberships, err := ws.ListTeamsForUser(ctx, userID)
	if err != nil {
		return nil, fmt.Errorf("failed to list teams for user: %w", err)
	}
	var teamIDs []string
	var custIDs []string
	seenTeams := make(map[string]bool)
	seenCustomers := make(map[string]bool)
	seenUnits := make(map[string]bool) // business units reached through team.business_unit_id

	addCustomer := func(custID, source string) {
		custID = strings.TrimSpace(custID)
		if custID == "" {
			return
		}
		if !seenCustomers[custID] {
			seenCustomers[custID] = true
			custIDs = append(custIDs, custID)
		}
		if custLinks, err := ws.ListVirtualKeysForCustomer(ctx, custID); err == nil {
			for _, cl := range custLinks {
				recordVKReach(sources, cl.VirtualKeyID, source)
			}
		}
	}

	for _, tm := range teamMemberships {
		teamID := strings.TrimSpace(tm.TeamID)
		if teamID == "" || seenTeams[teamID] {
			continue
		}
		seenTeams[teamID] = true
		teamIDs = append(teamIDs, teamID)

		// VKs assigned to this team
		if teamLinks, err := ws.ListVirtualKeysForTeam(ctx, teamID); err == nil {
			for _, tl := range teamLinks {
				recordVKReach(sources, tl.VirtualKeyID, VKReachTeam)
			}
		}

		team, err := store.GetTeam(ctx, teamID)
		if err != nil || team == nil {
			continue
		}
		if team.BusinessUnitID != nil {
			if buID := strings.TrimSpace(*team.BusinessUnitID); buID != "" {
				seenUnits[buID] = true
			}
		}
		// Customer owning this team
		if team.CustomerID != nil {
			addCustomer(*team.CustomerID, VKReachCustomer)
		}
	}

	// 3. Business units that contain one of the user's teams. A team belongs to a unit
	// either through the unit's team list or through team.business_unit_id; both sources
	// are honoured so billing and resolution agree (R11).
	if len(seenTeams) > 0 || len(seenUnits) > 0 {
		if units, err := ws.ListBusinessUnits(ctx); err == nil {
			for _, unit := range units {
				member := seenUnits[unit.ID]
				if !member {
					for _, teamID := range unit.ParsedTeamIDs {
						if seenTeams[strings.TrimSpace(teamID)] {
							member = true
							break
						}
					}
				}
				if !member {
					continue
				}
				// A business unit owned by a customer also inherits the customer's VKs.
				if unit.CustomerID != nil {
					addCustomer(*unit.CustomerID, VKReachCustomer)
				}
				links, err := ws.ListVirtualKeysForBusinessUnit(ctx, unit.ID)
				if err != nil {
					continue
				}
				for _, link := range links {
					recordVKReach(sources, link.VirtualKeyID, VKReachBusinessUnit)
				}
			}
		}
	}

	// 4. Legacy single-column fields (vk.team_id, vk.customer_id).
	if store.DB() != nil {
		db := store.DB().WithContext(ctx)
		if len(teamIDs) > 0 {
			var legacyTeamVKs []string
			_ = db.Model(&tables.TableVirtualKey{}).Where("team_id IN ?", teamIDs).Pluck("id", &legacyTeamVKs).Error
			for _, id := range legacyTeamVKs {
				recordVKReach(sources, id, VKReachLegacy)
			}
		}
		if len(custIDs) > 0 {
			var legacyCustVKs []string
			_ = db.Model(&tables.TableVirtualKey{}).Where("customer_id IN ?", custIDs).Pluck("id", &legacyCustVKs).Error
			for _, id := range legacyCustVKs {
				recordVKReach(sources, id, VKReachLegacy)
			}
		}
	}

	return sources, nil
}

const vkReachRequestKeyPrefix = "vk_reach:"

// resolveVKReachForRequest is ResolveAllowedVirtualKeySourcesForUser memoised for the lifetime of
// ONE HTTP request (the binder and the committed-prompt check both need it on the same call).
// Nothing outlives the request, so a membership or key change is visible on the very next request.
func resolveVKReachForRequest(rctx *fasthttp.RequestCtx, store configstore.ConfigStore, userID string) (map[string]string, error) {
	key := vkReachRequestKeyPrefix + userID
	if rctx != nil {
		if cached, ok := rctx.UserValue(key).(map[string]string); ok {
			return maps.Clone(cached), nil
		}
	}
	sources, err := ResolveAllowedVirtualKeySourcesForUser(context.Background(), store, userID)
	if err != nil {
		return nil, err
	}
	if rctx != nil {
		rctx.SetUserValue(key, maps.Clone(sources))
	}
	return sources, nil
}
