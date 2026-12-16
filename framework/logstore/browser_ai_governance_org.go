package logstore

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
)

func appendUniqueFold(dst []string, val string) []string {
	val = strings.TrimSpace(val)
	if val == "" {
		return dst
	}
	for _, existing := range dst {
		if strings.EqualFold(existing, val) {
			return dst
		}
	}
	return append(dst, val)
}

func appendUniqueLower(dst []string, val string) []string {
	val = strings.ToLower(strings.TrimSpace(val))
	if val == "" {
		return dst
	}
	for _, existing := range dst {
		if existing == val {
			return dst
		}
	}
	return append(dst, val)
}

func agentIdentityNeedleSet(email, username, upn string) map[string]struct{} {
	out := map[string]struct{}{}
	for _, cand := range []string{email, username, upn} {
		for _, t := range scopeIdentityTokens(cand) {
			out[t] = struct{}{}
		}
	}
	return out
}

func userMatchesAgentNeedles(u tables.TableUser, needles map[string]struct{}) bool {
	if len(needles) == 0 {
		return false
	}
	for _, cand := range []string{u.ID, u.Email, u.Username} {
		for _, t := range scopeIdentityTokens(cand) {
			if _, ok := needles[t]; ok {
				return true
			}
		}
	}
	return false
}

// ResolveAgentOrgContext maps Guard identity → governance user → team → BU → customer.
// Missing membership is OK: returns empty slices (Common + direct user-assign still work).
func (m *BrowserAIManager) ResolveAgentOrgContext(ctx context.Context, agentEmail, agentUsername, agentUPN string) *AgentOrgContext {
	key := strings.ToLower(strings.TrimSpace(agentEmail) + "\x1f" + strings.TrimSpace(agentUsername) + "\x1f" + strings.TrimSpace(agentUPN))
	m.mu.RLock()
	if hit, ok := m.orgCache[key]; ok && hit.org != nil && time.Since(hit.at) < 10*time.Second {
		cp := *hit.org
		m.mu.RUnlock()
		return &cp
	}
	m.mu.RUnlock()
	org := m.resolveAgentOrgContextUncached(ctx, agentEmail, agentUsername, agentUPN)
	m.mu.Lock()
	if m.orgCache == nil {
		m.orgCache = map[string]orgCacheEntry{}
	}
	if len(m.orgCache) > 128 {
		m.orgCache = map[string]orgCacheEntry{}
	}
	m.orgCache[key] = orgCacheEntry{org: org, at: time.Now()}
	m.mu.Unlock()
	return org
}

func (m *BrowserAIManager) resolveAgentOrgContextUncached(ctx context.Context, agentEmail, agentUsername, agentUPN string) *AgentOrgContext {
	org := &AgentOrgContext{}
	db := m.GetDB()
	if db == nil {
		return org
	}
	needles := agentIdentityNeedleSet(agentEmail, agentUsername, agentUPN)
	if len(needles) == 0 {
		return org
	}
	needleList := make([]string, 0, len(needles))
	for n := range needles {
		needleList = append(needleList, n)
	}

	var users []tables.TableUser
	// Match governance users by id / email / username against agent identity tokens.
	if err := db.WithContext(ctx).
		Where("LOWER(id) IN ? OR LOWER(email) IN ? OR LOWER(username) IN ?", needleList, needleList, needleList).
		Find(&users).Error; err != nil || len(users) == 0 {
		return org
	}
	matchedUserIDs := make([]string, 0, 2)
	for _, u := range users {
		if !userMatchesAgentNeedles(u, needles) {
			continue
		}
		matchedUserIDs = appendUniqueFold(matchedUserIDs, u.ID)
		org.UserIDs = appendUniqueFold(org.UserIDs, u.ID)
	}
	if len(matchedUserIDs) == 0 {
		return org
	}

	var members []tables.TableTeamMember
	if err := db.WithContext(ctx).Where("user_id IN ?", matchedUserIDs).Find(&members).Error; err != nil || len(members) == 0 {
		return org
	}
	teamIDs := make([]string, 0, len(members))
	for _, mem := range members {
		teamIDs = appendUniqueFold(teamIDs, mem.TeamID)
		org.TeamIDs = appendUniqueFold(org.TeamIDs, mem.TeamID)
	}
	if len(teamIDs) == 0 {
		return org
	}

	var teams []tables.TableTeam
	if err := db.WithContext(ctx).Where("id IN ?", teamIDs).Find(&teams).Error; err != nil {
		return org
	}
	buIDs := make([]string, 0, len(teams))
	custIDs := make([]string, 0, len(teams))
	for _, team := range teams {
		org.TeamNames = appendUniqueLower(org.TeamNames, team.Name)
		if team.BusinessUnitID != nil && strings.TrimSpace(*team.BusinessUnitID) != "" {
			buIDs = appendUniqueFold(buIDs, *team.BusinessUnitID)
			org.BusinessUnitIDs = appendUniqueFold(org.BusinessUnitIDs, *team.BusinessUnitID)
		}
		if team.CustomerID != nil && strings.TrimSpace(*team.CustomerID) != "" {
			custIDs = appendUniqueFold(custIDs, *team.CustomerID)
			org.CustomerIDs = appendUniqueFold(org.CustomerIDs, *team.CustomerID)
		}
	}

	// A BU can also own teams through its team_ids list (not only team.business_unit_id).
	{
		var allBUs []tables.TableBusinessUnit
		if err := db.WithContext(ctx).Find(&allBUs).Error; err == nil {
			for _, bu := range allBUs {
				ids := bu.ParsedTeamIDs
				if len(ids) == 0 && bu.TeamIDsJSON != nil && strings.TrimSpace(*bu.TeamIDsJSON) != "" {
					_ = json.Unmarshal([]byte(*bu.TeamIDsJSON), &ids)
				}
				for _, tid := range ids {
					if orgHasID(teamIDs, tid) {
						buIDs = appendUniqueFold(buIDs, bu.ID)
						org.BusinessUnitIDs = appendUniqueFold(org.BusinessUnitIDs, bu.ID)
						break
					}
				}
			}
		}
	}

	if len(buIDs) > 0 {
		var bus []tables.TableBusinessUnit
		if err := db.WithContext(ctx).Where("id IN ?", buIDs).Find(&bus).Error; err == nil {
			for _, bu := range bus {
				org.BusinessUnitNames = appendUniqueLower(org.BusinessUnitNames, bu.Name)
				if bu.CustomerID != nil && strings.TrimSpace(*bu.CustomerID) != "" {
					custIDs = appendUniqueFold(custIDs, *bu.CustomerID)
					org.CustomerIDs = appendUniqueFold(org.CustomerIDs, *bu.CustomerID)
				}
			}
		}
	}
	if len(custIDs) > 0 {
		var customers []tables.TableCustomer
		if err := db.WithContext(ctx).Where("id IN ?", custIDs).Find(&customers).Error; err == nil {
			for _, c := range customers {
				org.CustomerNames = appendUniqueLower(org.CustomerNames, c.Name)
			}
		}
	}
	return org
}
