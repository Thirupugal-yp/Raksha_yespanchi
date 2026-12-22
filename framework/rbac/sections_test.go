package rbac

import "testing"

func TestSectionsAllowParentChildAndWildcard(t *testing.T) {
	cases := []struct {
		grants string
		req    []string
		want   bool
	}{
		{"observability", []string{"observability/llm-logs"}, true},
		{"observability/llm-logs", []string{"observability/llm-logs"}, true},
		{"observability/dashboard", []string{"observability/llm-logs"}, false},
		{"observability/dashboard", []string{"observability/llm-logs", "observability/dashboard"}, true},
		{"browser-ai/targets", []string{"browser-ai/*"}, true},
		{"observability/browser-ai", []string{"browser-ai/*"}, true},
		{"governance/teams", []string{"browser-ai/*"}, false},
		{"", []string{"governance/audit-logs"}, false},
		{"", nil, true},
	}
	for _, c := range cases {
		if got := SectionsAllow(c.grants, c.req); got != c.want {
			t.Errorf("SectionsAllow(%q, %v) = %v, want %v", c.grants, c.req, got, c.want)
		}
	}
}

func TestSectionRequirementFor(t *testing.T) {
	dashboardOnly := "observability/dashboard"
	llmLogsOnly := "observability/llm-logs"
	cases := []struct {
		name, method, path, grants string
		want                       bool
	}{
		{"dashboard reads charts", "GET", "/api/logs/stats", dashboardOnly, true},
		{"dashboard cannot read raw rows", "GET", "/api/logs", dashboardOnly, false},
		{"dashboard cannot open a log", "GET", "/api/logs/abc", dashboardOnly, false},
		{"llm logs reads raw rows", "GET", "/api/logs", llmLogsOnly, true},
		{"llm logs cannot read mcp rows", "GET", "/api/mcp-logs", llmLogsOnly, false},
		{"teams section cannot edit VKs", "PUT", "/api/governance/virtual-keys/vk1", "governance/teams", false},
		{"teams list stays readable as a dropdown", "GET", "/api/governance/teams", "governance/virtual-keys", true},
		{"users page assigns team members", "POST", "/api/governance/teams/t1/members", "governance/users", true},
		{"users page assigns VK users", "PUT", "/api/governance/virtual-keys/vk1/users", "governance/users", true},
		{"audit logs need their section", "GET", "/api/audit-logs", "governance/teams", false},
		{"governance parent covers audit logs", "GET", "/api/audit-logs", "governance", true},
		{"rule providers section saves providers", "PUT", "/api/guardrails/providers", "guardrails/providers", true},
		{"rule providers section cannot save rules", "PUT", "/api/guardrails/rules", "guardrails/providers", false},
		{"unmapped route is not section-gated", "GET", "/api/providers", "", true},
		{"connectors need connectors section", "GET", "/api/connectors", "observability/llm-logs", false},
		{"connectors section can list connectors", "GET", "/api/connectors", "observability/connectors", true},
		{"observability parent covers connectors", "PUT", "/api/connectors/datadog", "observability", true},
		{"metrics needs dashboard or connectors section", "GET", "/metrics", "observability/llm-logs", false},
		{"metrics allowed for dashboard section", "GET", "/metrics", "observability/dashboard", true},
		{"alert channels need alert-channels section", "GET", "/api/alert-channels", "observability/llm-logs", false},
		{"alert channels section can manage channels", "POST", "/api/alert-channels", "observability/alert-channels", true},
		{"compatibility can save shared core config", "PUT", "/api/config", "settings/compatibility", true},
		{"caching cannot save unrelated core config", "PUT", "/api/config", "settings/caching", false},
		{"client settings can save metadata", "POST", "/api/config/metadata", "settings/client-settings", true},
		{"proxy section can save proxy config", "PUT", "/api/proxy-config", "settings/proxy", true},
		{"pricing section can force sync", "POST", "/api/pricing/force-sync", "models/pricing-overrides", true},
		{"caching section can clear cache", "DELETE", "/api/cache/clear/cache-1", "settings/caching", true},
		{"cluster section can update cluster config", "PUT", "/api/cluster", "guardrails/cluster-config", true},
		{"API keys section can create a virtual key", "POST", "/api/governance/virtual-keys", "settings/api-keys", true},
		{"Browser AI rules section can create a rule", "POST", "/api/browser-ai/rules", "browser-ai/rules", true},
		{"Browser AI rules cannot create a target", "POST", "/api/browser-ai/targets", "browser-ai/rules", false},
		{"adaptive dashboard grant can read routes", "GET", "/api/load-balancer/routes", "adaptive-routing/dashboard", true},
		{"adaptive dashboard cannot read settings", "GET", "/api/load-balancer", "adaptive-routing/dashboard", false},
		{"adaptive settings grant can update config", "PUT", "/api/load-balancer", "adaptive-routing/settings", true},
		{"guardrails rules can read combined config", "GET", "/api/guardrails/config", "guardrails/rules", true},
		{"MCP catalog section can read clients", "GET", "/api/mcp/clients", "mcp-gateway/mcp-catalog", true},
		{"MCP library section cannot read clients", "GET", "/api/mcp/clients", "mcp-gateway/mcp-library", false},
		{"MCP library section can sync catalog", "POST", "/api/mcp/library/force-sync", "mcp-gateway/mcp-library", true},
		{"MCP catalog section cannot sync library", "POST", "/api/mcp/library/force-sync", "mcp-gateway/mcp-catalog", false},
		{"MCP auth sessions section can revoke session", "DELETE", "/api/mcp/sessions/s1", "mcp-gateway/auth-sessions", true},
		{"MCP auth sessions section cannot revoke client OAuth config", "DELETE", "/api/oauth/config/o1", "mcp-gateway/auth-sessions", false},
		{"MCP catalog section can check OAuth config", "GET", "/api/oauth/config/o1/status", "mcp-gateway/mcp-catalog", true},
		{"OAuth grants section can list grants", "GET", "/api/oauth2/sessions", "mcp-gateway/oauth-grants", true},
		{"model providers section can save catalog attributes", "PUT", "/api/models/catalog", "models/model-providers", true},
		{"model catalog section can save catalog attributes", "PUT", "/api/models/catalog", "models/model-catalog", true},
	}
	for _, c := range cases {
		if got := SectionsAllow(c.grants, SectionRequirementFor(c.method, c.path)); got != c.want {
			t.Errorf("%s: allowed = %v, want %v", c.name, got, c.want)
		}
	}
}
