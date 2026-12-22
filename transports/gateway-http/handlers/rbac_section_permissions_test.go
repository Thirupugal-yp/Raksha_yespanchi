package handlers

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/rbac"
	"github.com/valyala/fasthttp"
)

func TestIsSectionGrantedForPath_UserWorkspaceAccess(t *testing.T) {
	cases := []struct {
		granted string
		path    string
		want    bool
	}{
		{"prompt-repository", "/api/prompt-repo/folders", true},
		{"prompt-repository", "/api/logs", false},
		{"observability", "/api/logs", true},
		{"observability/dashboard", "/api/logs/stats", true},
		{"observability/llm-logs", "/api/logs", true},
		{"governance/users", "/api/session/users", true},
		{"governance/users", "/api/session/users/quota", true},
		{"governance/teams", "/api/governance/teams", true},
		{"governance/business-units", "/api/governance/business-units", true},
		{"guardrails/rules", "/api/guardrails/rules", true},
		{"guardrails/cluster-config", "/api/cluster", true},
		{"cluster-config", "/api/cluster", true},
		{"adaptive-routing", "/api/load-balancer", true},
		{"models/pricing-overrides", "/api/governance/pricing-overrides", true},
		{"models/model-providers", "/api/models/catalog", true},
		{"models/model-catalog", "/api/models/catalog", true},
		{"models/budgets-limits", "/api/governance/model-configs", true},
		{"models/budgets-limits", "/api/providers", true},
		{"models/budgets-limits", "/api/models/base", true},
		{"models/budgets-limits", "/api/governance/virtual-keys", true},
		{"plugins", "/api/plugins", true},
		{"mcp-gateway", "/api/mcp/clients", true},
		{"mcp-gateway/mcp-catalog", "/api/mcp/clients", true},
		{"mcp-gateway/mcp-library", "/api/mcp/clients", false},
		{"mcp-gateway/mcp-library", "/api/mcp/library", true},
		{"mcp-gateway/mcp-catalog", "/api/mcp/library", false},
		{"mcp-gateway/auth-sessions", "/api/mcp/sessions", true},
		{"mcp-gateway/oauth-grants", "/api/mcp/sessions", false},
		{"mcp-gateway/mcp-catalog", "/api/oauth/config/o1/status", true},
		{"mcp-gateway/oauth-grants", "/api/oauth/config/o1/status", false},
		{"settings/caching", "/api/vector-store-config", true},
		{"settings/caching", "/api/proxy-config", false},
		{"guardrails/rules", "/api/guardrails/config", true},
		{"guardrails/providers", "/api/guardrails/config", true},
		{"governance/teams", "/api/governance/budgets", false},
		{"skills-repository", "/api/skills", true},
		{"settings", "/api/feature-flags", true},
		{"browser-ai/rules", "/api/browser-ai/rules", true},
		{"browser-ai/rules", "/api/browser-ai/targets", false},
		{"", "/api/logs", false},
	}
	for _, c := range cases {
		if got := isSectionGrantedForPath(c.granted, c.path); got != c.want {
			t.Errorf("isSectionGrantedForPath(%q, %q) = %v, want %v", c.granted, c.path, got, c.want)
		}
	}
}

func TestApplySectionPermissions_GrantsViewForUserSections(t *testing.T) {
	perms := rbac.PermissionSet{}
	applySectionPermissions(perms, "observability,governance/users,guardrails,adaptive-routing,models")
	need := []struct{ resource, op string }{
		{"Logs", "View"},
		{"Dashboard", "View"},
		{"Users", "View"},
		{"GuardrailsConfig", "View"},
		{"AdaptiveRouter", "View"},
		{"ModelProvider", "View"},
	}
	for _, n := range need {
		if !rbac.HasPermission(perms, n.resource, n.op) {
			t.Errorf("missing %s/%s after applySectionPermissions", n.resource, n.op)
		}
	}
	if rbac.HasPermission(perms, "Logs", "Create") {
		t.Error("section grants must stay view/read only")
	}
}

func TestBrowserAIFeatureGrantStaysScoped(t *testing.T) {
	perms := rbac.PermissionSet{}
	applySectionFullPermissions(perms, "browser-ai/rules")
	if !rbac.HasPermission(perms, "BrowserAIRules", "Update") {
		t.Fatal("rules grant must include full rules access for sub-admins")
	}
	if rbac.HasPermission(perms, "BrowserAITargets", "Update") {
		t.Fatal("rules grant must not include target-management access")
	}
	if rbac.HasPermission(perms, "Logs", "Update") {
		t.Fatal("browser-ai feature grants must not escalate through the legacy Logs resource")
	}
}

func TestWorkspaceFeatureGrantsDoNotEscalateToParentResources(t *testing.T) {
	perms := rbac.PermissionSet{}
	applySectionFullPermissions(perms, "settings/caching,mcp-gateway/mcp-library,governance/teams,adaptive-routing/dashboard,browser-ai/rules")
	for _, resource := range []string{"Caching", "MCPLibrary", "Teams", "AdaptiveRoutingDashboard", "BrowserAIRules"} {
		if !rbac.HasPermission(perms, resource, "Update") {
			t.Errorf("selected feature must grant %s Update", resource)
		}
	}
	for _, resource := range []string{"Settings", "MCPGateway", "Governance", "AdaptiveRouter", "Logs", "BrowserAITargets"} {
		if rbac.HasPermission(perms, resource, "Update") {
			t.Errorf("selected child features must not grant parent/sibling resource %s Update", resource)
		}
	}
}

func TestEnsureUserRoleAllowedSections(t *testing.T) {
	if got := ensureUserRoleAllowedSections("user", ""); got != "prompt-repository" {
		t.Errorf("empty user sections = %q", got)
	}
	if got := ensureUserRoleAllowedSections("user", "observability"); !strings.Contains(got, "prompt-repository") {
		t.Errorf("user extras must keep prompt-repository, got %q", got)
	}
	if got := ensureUserRoleAllowedSections("admin", ""); got != "" {
		t.Errorf("admin must stay unrestricted empty, got %q", got)
	}
	if got := ensureUserRoleAllowedSections("sub_admin", "governance"); got != "governance" {
		t.Errorf("sub_admin must not force prompt-repository, got %q", got)
	}
}

func TestEnsureUserPromptRepositoryAccess(t *testing.T) {
	perms := rbac.PermissionSet{}
	ensureUserPromptRepositoryAccess(perms)
	for _, op := range []string{"View", "Read", "Create", "Update", "Delete", "Download"} {
		if !rbac.HasPermission(perms, "PromptRepository", op) {
			t.Errorf("built-in user must have PromptRepository/%s", op)
		}
	}
}

func TestApplyUserRolePermissions_ViewPlusRaise(t *testing.T) {
	perms := rbac.PermissionSet{}
	// Find Logs Update id from catalog.
	var updateID uint
	for _, p := range configstore.RBACPermissions() {
		if p.Resource == "Logs" && p.Operation == "Update" {
			updateID = p.ID
			break
		}
	}
	if updateID == 0 {
		t.Fatal("Logs/Update permission missing from catalog")
	}
	applyUserRolePermissions(perms, "observability", formatRbacPermissionIDs([]uint{updateID}))
	if !rbac.HasPermission(perms, "Logs", "View") {
		t.Error("section grant must still provide View")
	}
	if !rbac.HasPermission(perms, "Logs", "Update") {
		t.Error("per-user raise must grant Update")
	}
	if !rbac.HasPermission(perms, "PromptRepository", "Create") {
		t.Error("Prompt Repository must stay full for built-in user")
	}
	if rbac.HasPermission(perms, "Users", "Update") {
		t.Error("unselected sections must not gain Update")
	}
}

func TestApplySectionFullPermissions_SubAdminSelectedSections(t *testing.T) {
	perms := rbac.PermissionSet{}
	applySectionFullPermissions(perms, "observability,governance/users")
	for _, n := range []struct{ resource, op string }{
		{"Logs", "Create"},
		{"Logs", "Download"},
		{"Users", "Update"},
		{"Users", "Delete"},
	} {
		if !rbac.HasPermission(perms, n.resource, n.op) {
			t.Errorf("missing %s/%s after applySectionFullPermissions", n.resource, n.op)
		}
	}
	if rbac.HasPermission(perms, "PromptRepository", "View") {
		t.Error("unselected sections must not receive full access")
	}
}

func TestCallerHasAnyPermission_UserSectionScoped(t *testing.T) {
	store := newSCIMTestStore(t)
	ctx := context.Background()
	if err := store.EnsureRBACRoles(ctx); err != nil {
		t.Fatalf("EnsureRBACRoles: %v", err)
	}
	now := time.Now()
	plain := &tables.TableUser{ID: "u-plain", Username: "plain_user", Role: "user", AllowedSections: "", CreatedAt: now, UpdatedAt: now}
	granted := &tables.TableUser{ID: "u-granted", Username: "granted_user", Role: "user", AllowedSections: "mcp-gateway/mcp-catalog,skills-repository", CreatedAt: now, UpdatedAt: now}
	if err := store.CreateUser(ctx, plain); err != nil {
		t.Fatalf("CreateUser plain: %v", err)
	}
	if err := store.CreateUser(ctx, granted); err != nil {
		t.Fatalf("CreateUser granted: %v", err)
	}
	if err := store.CreateSession(ctx, &tables.SessionsTable{Token: "tok-plain", Username: "plain_user", Role: "user", ExpiresAt: now.Add(time.Hour)}); err != nil {
		t.Fatalf("CreateSession plain: %v", err)
	}
	if err := store.CreateSession(ctx, &tables.SessionsTable{Token: "tok-granted", Username: "granted_user", Role: "user", ExpiresAt: now.Add(time.Hour)}); err != nil {
		t.Fatalf("CreateSession granted: %v", err)
	}
	if err := store.CreateSession(ctx, &tables.SessionsTable{Token: "tok-admin", Username: "admin", Role: "admin", ExpiresAt: now.Add(time.Hour)}); err != nil {
		t.Fatalf("CreateSession admin: %v", err)
	}

	plainCtx := &fasthttp.RequestCtx{}
	plainCtx.Request.Header.Set("Authorization", "Bearer vk-some-virtual-key")
	plainCtx.SetUserValue(schemas.GatewayContextKeySessionToken, "tok-plain")

	if callerHasAnyPermission(plainCtx, store, [2]string{"MCPGateway", "View"}, [2]string{"MCPCatalog", "View"}) {
		t.Fatal("default prompt-repo user must not bypass MCP VK config filtering")
	}
	if callerHasAnyPermission(plainCtx, store, [2]string{"BudgetsLimits", "View"}, [2]string{"Governance", "View"}) {
		t.Fatal("default prompt-repo user must not bypass ModelConfig scope filtering")
	}
	if callerHasAnyPermission(plainCtx, store, [2]string{"SkillsRepository", "View"}) {
		t.Fatal("default prompt-repo user must not gain SkillsRepository/View without section or RBAC grant")
	}
	if !callerHasAnyPermission(plainCtx, store, [2]string{"PromptRepository", "View"}) {
		t.Fatal("default user must keep PromptRepository/View")
	}

	grantedCtx := &fasthttp.RequestCtx{}
	grantedCtx.SetUserValue(schemas.GatewayContextKeySessionToken, "tok-granted")
	if !callerHasAnyPermission(grantedCtx, store, [2]string{"MCPGateway", "View"}, [2]string{"MCPCatalog", "View"}) {
		t.Fatal("user granted mcp-gateway/mcp-catalog must see MCPCatalog/View")
	}
	if !callerHasAnyPermission(grantedCtx, store, [2]string{"SkillsRepository", "View"}) {
		t.Fatal("user granted skills-repository must see SkillsRepository/View")
	}
	if callerHasAnyPermission(grantedCtx, store, [2]string{"BudgetsLimits", "View"}, [2]string{"Governance", "View"}) {
		t.Fatal("user without budgets-limits/governance must stay scoped")
	}

	adminCtx := &fasthttp.RequestCtx{}
	adminCtx.SetUserValue(schemas.GatewayContextKeySessionToken, "tok-admin")
	if !callerHasAnyPermission(adminCtx, store, [2]string{"MCPGateway", "View"}, [2]string{"BudgetsLimits", "View"}) {
		t.Fatal("unrestricted admin must retain full permissions")
	}
}

