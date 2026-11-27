package logstore

import (
	"fmt"
	"regexp"
	"strings"
)

var scopeEmailRe = regexp.MustCompile(`(?i)[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}`)

// Governance scope kinds for Target Domain / Guard Rules / Browser Settings.
const (
	ScopeCommon       = "common"
	ScopeCustomer     = "customer"
	ScopeBusinessUnit = "business_unit"
	ScopeTeam         = "team"
	ScopeUser         = "user"
)

// NormalizeGovernanceScope returns a clean scope_type + scope_id.
// Empty / unknown → common with empty id (applies to everyone).
func NormalizeGovernanceScope(scopeType, scopeID string) (string, string) {
	raw := strings.ToLower(strings.TrimSpace(scopeType))
	sid := strings.TrimSpace(scopeID)
	var st string
	switch raw {
	case ScopeCustomer, "customers":
		st = ScopeCustomer
	case ScopeBusinessUnit, "bu", "business_units", "business-unit", "business-units":
		st = ScopeBusinessUnit
	case ScopeTeam, "teams":
		st = ScopeTeam
	case ScopeUser, "users":
		st = ScopeUser
	case ScopeCommon, "", "all", "global", "default":
		return ScopeCommon, ""
	default:
		// Unknown type with empty id → Common. Non-empty id is kept as Common only
		// for backward-compat reads; writers should call ValidateGovernanceScope.
		return ScopeCommon, ""
	}
	if sid == "" {
		return ScopeCommon, ""
	}
	return st, sid
}

// IsCommonScope reports whether this assignment is the shared default.
func IsCommonScope(scopeType, scopeID string) bool {
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	return st == ScopeCommon || sid == ""
}

// ValidateGovernanceScope rejects unknown scope kinds on create/update so
// assignments are not silently rewritten to Common.
func ValidateGovernanceScope(scopeType, scopeID string) error {
	raw := strings.ToLower(strings.TrimSpace(scopeType))
	sid := strings.TrimSpace(scopeID)
	switch raw {
	case ScopeCustomer, "customers",
		ScopeBusinessUnit, "bu", "business_units", "business-unit", "business-units",
		ScopeTeam, "teams",
		ScopeUser, "users":
		if sid == "" {
			return fmt.Errorf("scope_id is required for scope_type %q", raw)
		}
		return nil
	case ScopeCommon, "", "all", "global", "default":
		return nil
	default:
		return fmt.Errorf("unknown scope_type %q (use common, customer, business_unit, team, or user)", scopeType)
	}
}

// ControlsIDForScope maps a governance scope to a BrowserControlSettings primary key.
func ControlsIDForScope(scopeType, scopeID string) string {
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	if st == ScopeCommon {
		return BrowserControlSettingsID
	}
	safe := strings.Map(func(r rune) rune {
		switch {
		case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9', r == '-', r == '_':
			return r
		default:
			return '-'
		}
	}, sid)
	return fmt.Sprintf("browser-controls-%s-%s", st, safe)
}

// MatchGovernanceScopeFilter returns true when a row matches the admin sidebar selection.
// Common view: only unassigned/common rows.
// Entity view with IDs: those entities' assigned rows only (not Common).
// Entity view with empty IDs: all rows of that scope type.
func MatchGovernanceScopeFilter(rowType, rowID, filterType string, filterIDs []string) bool {
	st, sid := NormalizeGovernanceScope(rowType, rowID)
	ft, _ := NormalizeGovernanceScope(filterType, "x") // force non-empty path for known types
	if filterType == "" || strings.EqualFold(strings.TrimSpace(filterType), ScopeCommon) {
		return st == ScopeCommon
	}
	// Re-normalize filter type properly
	switch strings.ToLower(strings.TrimSpace(filterType)) {
	case ScopeCustomer, "customers":
		ft = ScopeCustomer
	case ScopeBusinessUnit, "bu", "business_units", "business-unit", "business-units":
		ft = ScopeBusinessUnit
	case ScopeTeam, "teams":
		ft = ScopeTeam
	case ScopeUser, "users":
		ft = ScopeUser
	default:
		ft = ScopeCommon
	}
	if ft == ScopeCommon {
		return st == ScopeCommon
	}
	if st != ft {
		return false
	}
	if len(filterIDs) == 0 {
		return true
	}
	sidLower := strings.ToLower(sid)
	for _, id := range filterIDs {
		id = strings.TrimSpace(id)
		if id == "" {
			continue
		}
		if id == sid || strings.EqualFold(id, sid) {
			return true
		}
		// User scope: sidebar uses governance UUID while legacy rows may store
		// email/username in scope_id — filterIDs may include those aliases.
		if ft == ScopeUser && strings.EqualFold(id, sidLower) {
			return true
		}
	}
	return false
}

// ExpandUserScopeFilterIDs adds email/username aliases for each governance user id
// so admin list filters match legacy email-scoped Browser AI rows.
func ExpandUserScopeFilterIDs(ids []string, resolve func(id string) (email, username string)) []string {
	if len(ids) == 0 || resolve == nil {
		return ids
	}
	out := make([]string, 0, len(ids)*3)
	seen := map[string]struct{}{}
	add := func(v string) {
		v = strings.TrimSpace(v)
		if v == "" {
			return
		}
		key := strings.ToLower(v)
		if _, ok := seen[key]; ok {
			return
		}
		seen[key] = struct{}{}
		out = append(out, v)
	}
	for _, id := range ids {
		id = strings.TrimSpace(id)
		add(id)
		email, username := resolve(id)
		add(email)
		add(username)
	}
	return out
}

func scopeIdentityTokens(raw string) []string {
	s := strings.ToLower(strings.TrimSpace(raw))
	if s == "" {
		return nil
	}
	out := []string{s}
	// DOMAIN\user → user
	if i := strings.LastIndex(s, `\`); i >= 0 && i+1 < len(s) {
		out = append(out, strings.TrimSpace(s[i+1:]))
	}
	// user@domain → local part + full
	if at := strings.IndexByte(s, '@'); at > 0 {
		out = append(out, s[:at])
	}
	// "Name · email" / "Name <email>" / "Name (email)"
	for _, part := range strings.FieldsFunc(s, func(r rune) bool {
		return r == '·' || r == '|' || r == ',' || r == ';' || r == '<' || r == '>' || r == '(' || r == ')'
	}) {
		p := strings.TrimSpace(part)
		if p != "" {
			out = append(out, p)
		}
	}
	for _, m := range scopeEmailRe.FindAllString(s, -1) {
		out = append(out, strings.ToLower(m))
	}
	// de-dupe
	seen := map[string]struct{}{}
	uniq := make([]string, 0, len(out))
	for _, t := range out {
		t = strings.TrimSpace(t)
		if t == "" {
			continue
		}
		if _, ok := seen[t]; ok {
			continue
		}
		seen[t] = struct{}{}
		uniq = append(uniq, t)
	}
	return uniq
}

// AgentOrgContext is the Guard laptop's resolved governance membership.
// Used so Customer / BU / Team assignments cascade to member users' agents.
type AgentOrgContext struct {
	UserIDs           []string
	TeamIDs           []string
	BusinessUnitIDs   []string
	CustomerIDs       []string
	TeamNames         []string // lowercased
	BusinessUnitNames []string
	CustomerNames     []string
}

func orgHasID(ids []string, want string) bool {
	want = strings.TrimSpace(want)
	if want == "" {
		return false
	}
	for _, id := range ids {
		if strings.EqualFold(strings.TrimSpace(id), want) {
			return true
		}
	}
	return false
}

func orgHasName(names []string, label string) bool {
	for _, tok := range scopeIdentityTokens(label) {
		for _, n := range names {
			if n != "" && strings.EqualFold(n, tok) {
				return true
			}
		}
	}
	return false
}

// AgentTargetScopeRank: higher wins when the same domain/rule appears at multiple scopes.
// Priority: User > Team > BU > Customer > Common.
func AgentTargetScopeRank(scopeType, scopeID string) int {
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	switch st {
	case ScopeUser:
		return 5
	case ScopeTeam:
		return 4
	case ScopeBusinessUnit:
		return 3
	case ScopeCustomer:
		return 2
	case ScopeCommon:
		return 1
	default:
		if sid != "" {
			return 1
		}
		return 0
	}
}

// MergeAgentTargets keeps one row per domain, preferring the most specific scope.
func MergeAgentTargets(rows []BrowserTargetWebsite) []BrowserTargetWebsite {
	if len(rows) <= 1 {
		return rows
	}
	best := make(map[string]BrowserTargetWebsite, len(rows))
	rank := make(map[string]int, len(rows))
	order := make([]string, 0, len(rows))
	for _, t := range rows {
		key := strings.ToLower(strings.TrimSpace(t.Domain))
		if key == "" {
			continue
		}
		r := AgentTargetScopeRank(t.ScopeType, t.ScopeID)
		prev, seen := rank[key]
		if !seen {
			order = append(order, key)
			best[key] = t
			rank[key] = r
			continue
		}
		if r >= prev {
			best[key] = t
			rank[key] = r
		}
	}
	out := make([]BrowserTargetWebsite, 0, len(order))
	for _, key := range order {
		out = append(out, best[key])
	}
	return out
}

// MergeAgentRules keeps one row per rule name, preferring the most specific scope.
func MergeAgentRules(rows []BrowserGuardRule) []BrowserGuardRule {
	if len(rows) <= 1 {
		return rows
	}
	best := make(map[string]BrowserGuardRule, len(rows))
	rank := make(map[string]int, len(rows))
	order := make([]string, 0, len(rows))
	for _, r := range rows {
		key := strings.ToLower(strings.TrimSpace(r.Name))
		if key == "" {
			key = strings.TrimSpace(r.ID)
		}
		if key == "" {
			continue
		}
		rk := AgentTargetScopeRank(r.ScopeType, r.ScopeID)
		prev, seen := rank[key]
		if !seen {
			order = append(order, key)
			best[key] = r
			rank[key] = rk
			continue
		}
		if rk >= prev {
			best[key] = r
			rank[key] = rk
		}
	}
	out := make([]BrowserGuardRule, 0, len(order))
	for _, key := range order {
		out = append(out, best[key])
	}
	return out
}

// ScopeAppliesToAgent: Common always; User by identity tokens; Team/BU/Customer via org membership.
// org may be nil — then only Common + User identity matching apply (no org cascade).
func ScopeAppliesToAgent(scopeType, scopeID, scopeLabel, agentEmail, agentUsername, agentUPN string, org *AgentOrgContext) bool {
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	if st == ScopeCommon {
		return true
	}
	switch st {
	case ScopeUser:
		if org != nil && orgHasID(org.UserIDs, sid) {
			return true
		}
		hay := map[string]struct{}{}
		for _, t := range scopeIdentityTokens(sid) {
			hay[t] = struct{}{}
		}
		for _, t := range scopeIdentityTokens(scopeLabel) {
			hay[t] = struct{}{}
		}
		if len(hay) == 0 {
			return false
		}
		for _, cand := range []string{agentEmail, agentUsername, agentUPN} {
			for _, t := range scopeIdentityTokens(cand) {
				if _, ok := hay[t]; ok {
					return true
				}
			}
		}
		return false
	case ScopeTeam:
		if org == nil {
			return false
		}
		return orgHasID(org.TeamIDs, sid) || orgHasName(org.TeamNames, scopeLabel) || orgHasName(org.TeamNames, sid)
	case ScopeBusinessUnit:
		if org == nil {
			return false
		}
		return orgHasID(org.BusinessUnitIDs, sid) || orgHasName(org.BusinessUnitNames, scopeLabel) || orgHasName(org.BusinessUnitNames, sid)
	case ScopeCustomer:
		if org == nil {
			return false
		}
		return orgHasID(org.CustomerIDs, sid) || orgHasName(org.CustomerNames, scopeLabel) || orgHasName(org.CustomerNames, sid)
	default:
		return false
	}
}
