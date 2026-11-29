package logstore

import "testing"

func TestNormalizeGovernanceScope(t *testing.T) {
	st, sid := NormalizeGovernanceScope("", "")
	if st != ScopeCommon || sid != "" {
		t.Fatalf("empty → common, got %s/%s", st, sid)
	}
	st, sid = NormalizeGovernanceScope("user", "u-1")
	if st != ScopeUser || sid != "u-1" {
		t.Fatalf("user scope, got %s/%s", st, sid)
	}
	st, sid = NormalizeGovernanceScope("customer", "")
	if st != ScopeCommon || sid != "" {
		t.Fatalf("customer without id → common, got %s/%s", st, sid)
	}
}

func TestMatchGovernanceScopeFilter(t *testing.T) {
	if !MatchGovernanceScopeFilter("common", "", "common", nil) {
		t.Fatal("common row should match common filter")
	}
	if MatchGovernanceScopeFilter("user", "u1", "common", nil) {
		t.Fatal("user row must not appear under Common")
	}
	if !MatchGovernanceScopeFilter("user", "u1", "user", []string{"u1"}) {
		t.Fatal("selected user should match")
	}
	if MatchGovernanceScopeFilter("user", "u2", "user", []string{"u1"}) {
		t.Fatal("other user must not match")
	}
}

func TestScopeAppliesToAgent(t *testing.T) {
	if !ScopeAppliesToAgent("common", "", "", "a@b.com", "alice", "", nil) {
		t.Fatal("common always applies")
	}
	if !ScopeAppliesToAgent("user", "alice@corp.com", "Alice", "alice@corp.com", "alice", "", nil) {
		t.Fatal("user email match")
	}
	if !ScopeAppliesToAgent("user", "thru", "thru · thru@corp.com", "", "thru", "", nil) {
		t.Fatal("username must match scope id")
	}
	if !ScopeAppliesToAgent("user", "u-1", "Thiru · thiru@corp.com", "thiru@corp.com", "other", "", nil) {
		t.Fatal("email in label must match")
	}
	if !ScopeAppliesToAgent("user", "thru@corp.com", "thru", "", "CORP\\thru", "thru@corp.com", nil) {
		t.Fatal("DOMAIN\\user and upn must match")
	}
	if ScopeAppliesToAgent("user", "bob", "bob · bob@corp.com", "alice@corp.com", "alice", "", nil) {
		t.Fatal("other user must not match")
	}
	if ScopeAppliesToAgent("team", "t1", "Eng", "alice@corp.com", "alice", "", nil) {
		t.Fatal("team must not apply without org mapping")
	}
}

func TestScopeAppliesToAgentOrgCascade(t *testing.T) {
	org := &AgentOrgContext{
		UserIDs:           []string{"u-1"},
		TeamIDs:           []string{"t-eng"},
		BusinessUnitIDs:   []string{"bu-1"},
		CustomerIDs:       []string{"c-1"},
		TeamNames:         []string{"engineering"},
		BusinessUnitNames: []string{"retail"},
		CustomerNames:     []string{"acme"},
	}
	if !ScopeAppliesToAgent("team", "t-eng", "Engineering", "alice@corp.com", "alice", "", org) {
		t.Fatal("team id membership must apply")
	}
	if !ScopeAppliesToAgent("team", "other", "Engineering", "alice@corp.com", "alice", "", org) {
		t.Fatal("team name label must apply")
	}
	if !ScopeAppliesToAgent("business_unit", "bu-1", "Retail", "alice@corp.com", "alice", "", org) {
		t.Fatal("BU membership must apply")
	}
	if !ScopeAppliesToAgent("customer", "c-1", "Acme", "alice@corp.com", "alice", "", org) {
		t.Fatal("customer membership must apply")
	}
	if ScopeAppliesToAgent("team", "t-other", "Other", "alice@corp.com", "alice", "", org) {
		t.Fatal("unrelated team must not apply")
	}
	if !ScopeAppliesToAgent("user", "u-1", "Alice", "other@corp.com", "other", "", org) {
		t.Fatal("user id in org must apply")
	}
}

func TestAgentTargetScopeRankPriority(t *testing.T) {
	if AgentTargetScopeRank(ScopeUser, "u") <= AgentTargetScopeRank(ScopeTeam, "t") {
		t.Fatal("user must beat team")
	}
	if AgentTargetScopeRank(ScopeTeam, "t") <= AgentTargetScopeRank(ScopeBusinessUnit, "b") {
		t.Fatal("team must beat BU")
	}
	if AgentTargetScopeRank(ScopeBusinessUnit, "b") <= AgentTargetScopeRank(ScopeCustomer, "c") {
		t.Fatal("BU must beat customer")
	}
	if AgentTargetScopeRank(ScopeCustomer, "c") <= AgentTargetScopeRank(ScopeCommon, "") {
		t.Fatal("customer must beat common")
	}
}

func TestControlsIDForScope(t *testing.T) {
	if ControlsIDForScope("common", "") != BrowserControlSettingsID {
		t.Fatal("common id")
	}
	id := ControlsIDForScope("user", "abc 123")
	if id == BrowserControlSettingsID || id == "" {
		t.Fatalf("unexpected id %q", id)
	}
}

func TestMergeAgentTargetsPrefersUser(t *testing.T) {
	rows := []BrowserTargetWebsite{
		{Domain: "chatgpt.com", Monitored: true, BlockSite: true, ScopeType: ScopeCommon, ScopeID: ""},
		{Domain: "chatgpt.com", Monitored: true, BlockSite: false, ScopeType: ScopeUser, ScopeID: "thru"},
		{Domain: "claude.ai", Monitored: true, ScopeType: ScopeCommon},
	}
	merged := MergeAgentTargets(rows)
	if len(merged) != 2 {
		t.Fatalf("expected 2 domains, got %d", len(merged))
	}
	var chat *BrowserTargetWebsite
	for i := range merged {
		if merged[i].Domain == "chatgpt.com" {
			chat = &merged[i]
		}
	}
	if chat == nil || chat.ScopeType != ScopeUser || chat.BlockSite {
		t.Fatalf("user override should win: %+v", chat)
	}
}

func TestMergeAgentTargetsPrefersTeamOverCustomer(t *testing.T) {
	rows := []BrowserTargetWebsite{
		{Domain: "chatgpt.com", Monitored: true, BlockSite: true, ScopeType: ScopeCustomer, ScopeID: "c1"},
		{Domain: "chatgpt.com", Monitored: true, BlockSite: false, ScopeType: ScopeTeam, ScopeID: "t1"},
	}
	merged := MergeAgentTargets(rows)
	if len(merged) != 1 || merged[0].ScopeType != ScopeTeam || merged[0].BlockSite {
		t.Fatalf("team should win over customer: %+v", merged)
	}
}

func TestMergeAgentRulesKeepsSameNameRulesAndDropsDuplicateIDs(t *testing.T) {
	rows := []BrowserGuardRule{
		{ID: "1", Name: "SSN", Pattern: "old", ScopeType: ScopeCommon},
		{ID: "2", Name: "SSN", Pattern: "new", ScopeType: ScopeTeam, ScopeID: "t1"},
		{ID: "3", Name: "PAN", Pattern: "pan", ScopeType: ScopeCommon},
		{ID: "3", Name: "PAN", Pattern: "pan", ScopeType: ScopeCommon},
	}
	merged := MergeAgentRules(rows)
	if len(merged) != 3 {
		t.Fatalf("expected 3 rules (both SSN patterns + one PAN), got %d: %+v", len(merged), merged)
	}
	patterns := map[string]bool{}
	for _, r := range merged {
		patterns[r.Pattern] = true
	}
	if !patterns["old"] || !patterns["new"] || !patterns["pan"] {
		t.Fatalf("every distinct rule must stay active: %+v", merged)
	}
}
