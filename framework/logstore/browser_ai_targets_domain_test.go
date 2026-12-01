package logstore

import (
	"context"
	"os"
	"strings"
	"testing"

	"gorm.io/driver/postgres"
	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestNormalizeDomain_AdminInputForms(t *testing.T) {
	cases := map[string]string{
		"chatgpt.com":                       "chatgpt.com",
		"  ChatGPT.COM  ":                   "chatgpt.com",
		"https://www.chatgpt.com/c/abc?x=1": "chatgpt.com",
		"http://gemini.google.com:443/app":  "gemini.google.com",
		"*.deepseek.com":                    "deepseek.com",
		".claude.ai":                        "claude.ai",
		"copilot.microsoft.com.":            "copilot.microsoft.com",
		"*.www.grok.com/":                   "grok.com",
		"chat.deepseek.com":                 "chat.deepseek.com",
		"ai.acme-internal.io":               "ai.acme-internal.io",
		"10.0.0.5":                          "10.0.0.5",
		"bücher.example":                    "xn--bcher-kva.example",
		"":                                  "",
		"chat gpt.com":                      "",
		"my_host.local":                     "",
		"a..b.com":                          "",
		"https://":                          "",
	}
	for in, want := range cases {
		if got := NormalizeDomain(in); got != want {
			t.Errorf("NormalizeDomain(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestNormalizePolicyTargetWebsites(t *testing.T) {
	cases := map[string]string{
		"":     "none",
		"none": "none",
		"ALL":  "all",
		"*":    "*",
		"https://www.chatgpt.com/app, *.claude.ai": "chatgpt.com, claude.ai",
		"chatgpt.com, chatgpt.com, bad host":       "chatgpt.com",
	}
	for in, want := range cases {
		if got := normalizePolicyTargetWebsites(in); got != want {
			t.Errorf("normalizePolicyTargetWebsites(%q) = %q, want %q", in, got, want)
		}
	}
}

// Uses GATEWAY_TEST_PG_DSN (throwaway database, tables are dropped) when set; sqlite otherwise.
func newTargetsDomainManager(t *testing.T) *BrowserAIManager {
	t.Helper()
	var db *gorm.DB
	var err error
	if dsn := os.Getenv("GATEWAY_TEST_PG_DSN"); dsn != "" {
		db, err = gorm.Open(postgres.Open(dsn), &gorm.Config{})
		if err == nil {
			_ = db.Migrator().DropTable(&BrowserTargetWebsite{})
		}
	} else {
		// Named memory DB per test: every "file::memory:?cache=shared" DSN is the same database.
		name := strings.NewReplacer("/", "_", " ", "_").Replace(t.Name())
		db, err = gorm.Open(sqlite.Open("file:targets_domain_"+name+"?mode=memory&cache=shared"), &gorm.Config{})
	}
	if err != nil {
		t.Skipf("database unavailable: %v", err)
	}
	m := NewBrowserAIManager(db)
	if err := m.AutoMigrate(context.Background()); err != nil {
		t.Fatalf("migrate: %v", err)
	}
	return m
}

func TestTargets_AnyDomainAndSubdomainReachPAC(t *testing.T) {
	ctx := context.Background()
	m := newTargetsDomainManager(t)
	t.Setenv("GATEWAY_PAC_ROUTE_MODE", "")
	t.Setenv("PAC_ROUTE_MODE", "")
	if got := pacRouteModeFromEnv(); got != "all" {
		t.Fatalf("unset PAC route mode = %q, want all for extension-off click attribution", got)
	}

	parents := map[string]string{
		"ChatGPT":  "https://chatgpt.com/",
		"Claude":   "claude.ai",
		"Gemini":   "gemini.google.com",
		"DeepSeek": "*.deepseek.com",
		"Copilot":  "copilot.microsoft.com.",
		"Grok":     "grok.com",
		"Acme AI":  "https://ai.acme-internal.io:8443/chat",
	}
	ids := map[string]string{}
	for name, domain := range parents {
		tg := &BrowserTargetWebsite{Domain: domain, PlatformName: name}
		if err := m.CreateTarget(ctx, tg); err != nil {
			t.Fatalf("create %s (%q): %v", name, domain, err)
		}
		ids[name] = tg.ID
	}
	children := []struct{ parent, domain, role string }{
		{"ChatGPT", "files.oaiusercontent.com", "file"},
		{"ChatGPT", "ab.chatgpt.com", "chat"},
		{"Claude", "*.claudeusercontent.com", "file"},
		{"Gemini", "content-push.googleapis.com", "file"},
		{"DeepSeek", "cdn.deepseek.com", ""},
		{"Copilot", "substrate.office.com", "chat"},
	}
	for _, c := range children {
		tg := &BrowserTargetWebsite{Domain: c.domain, PlatformName: c.parent, ParentID: ids[c.parent], HostRole: c.role}
		if err := m.CreateTarget(ctx, tg); err != nil {
			t.Fatalf("create child %q: %v", c.domain, err)
		}
		if !tg.Monitored || tg.ParentID != ids[c.parent] {
			t.Fatalf("child %q must inherit Monitor from %s: monitored=%v parent=%q", c.domain, c.parent, tg.Monitored, tg.ParentID)
		}
	}
	if err := m.CreateTarget(ctx, &BrowserTargetWebsite{Domain: "chat gpt.com"}); err == nil {
		t.Fatalf("a domain with a space must be rejected, not saved and silently left out of proxy.pac")
	}

	t.Setenv("GATEWAY_PAC_ROUTE_MODE", "targets")
	pac, _ := m.BuildProxyPAC(ctx, "127.0.0.1:18103")
	for _, host := range []string{
		"chatgpt.com", "claude.ai", "gemini.google.com", "deepseek.com", "copilot.microsoft.com",
		"grok.com", "ai.acme-internal.io", "files.oaiusercontent.com", "claudeusercontent.com",
		"content-push.googleapis.com", "substrate.office.com",
		// Claude Code API sibling of claude.ai (PAC-related expand)
		"anthropic.com",
	} {
		if !strings.Contains(pac, `"`+host+`"`) {
			t.Errorf("proxy.pac is missing %q", host)
		}
	}
	// api.anthropic.com may be collapsed under anthropic.com by minimizePACHosts —
	// either the leaf or the parent must be present so Claude Code is PAC-routed.
	if !strings.Contains(pac, `"api.anthropic.com"`) && !strings.Contains(pac, `"anthropic.com"`) {
		t.Errorf("proxy.pac must route Claude Code API (api.anthropic.com / anthropic.com)")
	}
	for _, covered := range []string{`"ab.chatgpt.com"`, `"cdn.deepseek.com"`} {
		if strings.Contains(pac, covered) {
			t.Errorf("%s is covered by its parent and should be collapsed", covered)
		}
	}
	if strings.Contains(pac, "        \"*") {
		t.Errorf("wildcard entries must not reach proxy.pac:\n%s", pac)
	}
	for _, notAdded := range []string{`"msn.com"`, `"google.com",`, `"bing.com",`} {
		if strings.Contains(pac, notAdded) {
			t.Errorf("target host list must not invent domains; found %s", notAdded)
		}
	}
	if strings.Contains(pac, "google.*") {
		t.Errorf("targets mode must not hardcode search engines:\n%s", pac)
	}
	t.Setenv("GATEWAY_PAC_ROUTE_MODE", "all")
	pacAll, _ := m.BuildProxyPAC(ctx, "127.0.0.1:18103")
	if !strings.Contains(pacAll, `return "PROXY 127.0.0.1:18103; DIRECT"`) {
		t.Errorf("all mode must route every host via EXE:\n%s", pacAll)
	}
	empty := emptyPAC("127.0.0.1:18103")
	if !strings.Contains(empty, `return "PROXY 127.0.0.1:18103; DIRECT"`) {
		t.Errorf("empty PAC in all mode must still route via EXE:\n%s", empty)
	}

	// Pausing the parent stops routing (and monitoring) for it in targets mode.
	t.Setenv("GATEWAY_PAC_ROUTE_MODE", "targets")
	if err := m.UpdateTarget(ctx, ids["Grok"], map[string]any{"monitored": false}); err != nil {
		t.Fatalf("pause grok: %v", err)
	}
	pac, _ = m.BuildProxyPAC(ctx, "127.0.0.1:18103")
	if strings.Contains(pac, `"grok.com"`) {
		t.Errorf("paused target must leave proxy.pac")
	}
}

func TestCorporateTargetFilterUsesHostnameBoundaries(t *testing.T) {
	filter := "https://chatgpt.com/app, claude.ai"
	cases := []struct {
		name, provider, pageURL string
		want                    bool
	}{
		{name: "target root", provider: "chatgpt", pageURL: "https://chatgpt.com/", want: true},
		{name: "provider label without URL", provider: "chatgpt", want: true},
		{name: "target subdomain", provider: "chatgpt", pageURL: "https://app.chatgpt.com/", want: true},
		{name: "unrelated suffix lookalike", provider: "chatgpt", pageURL: "https://notchatgpt.com/", want: false},
		{name: "target in path only", provider: "chatgpt", pageURL: "https://evil.example/path/chatgpt.com", want: false},
		{name: "unselected target", provider: "gemini", pageURL: "https://gemini.google.com/", want: false},
		{name: "parent domain alias match", provider: "chatgpt", pageURL: "https://chatgpt.com/", want: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := corporateTargetFilterMatches(filter, tc.provider, tc.pageURL); got != tc.want {
				t.Fatalf("corporateTargetFilterMatches() = %v, want %v", got, tc.want)
			}
		})
	}
	if corporateTargetFilterMatches("none", "chatgpt", "https://chatgpt.com/") {
		t.Fatal("the explicit none target selection must not match any website")
	}
}

func TestAuthorizeAISessionRequiresConfiguredWorkspaceID(t *testing.T) {
	ctx := context.Background()
	m := newTargetsDomainManager(t)
	if _, err := m.UpdateControls(ctx, map[string]any{
		"enforce_corporate_domains": true,
		"corporate_email_domains":   "@company.com",
		"allowed_workspace_ids":     "tenant-allowed",
		"corporate_target_websites": "chatgpt.com",
	}); err != nil {
		t.Fatalf("configure corporate authorization: %v", err)
	}

	for _, tc := range []struct {
		name, workspace string
		wantDecision    string
		wantReason      string
	}{
		{name: "missing workspace", wantDecision: "block", wantReason: "UNAUTHORIZED_WORKSPACE"},
		{name: "wrong workspace", workspace: "tenant-other", wantDecision: "block", wantReason: "UNAUTHORIZED_WORKSPACE"},
		{name: "approved workspace", workspace: "TENANT-ALLOWED", wantDecision: "allow", wantReason: "APPROVED_WORKSPACE"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got, err := m.AuthorizeAISession(ctx, AuthorizeAISessionRequest{
				Provider:    "chatgpt",
				EmailDomain: "company.com",
				WorkspaceID: tc.workspace,
				PageURL:     "https://chatgpt.com/",
			})
			if err != nil {
				t.Fatalf("authorize: %v", err)
			}
			if got.Decision != tc.wantDecision || got.ReasonCode != tc.wantReason {
				t.Fatalf("decision/reason = %s/%s, want %s/%s", got.Decision, got.ReasonCode, tc.wantDecision, tc.wantReason)
			}
		})
	}

	updated, err := m.UpdateControls(ctx, map[string]any{"corporate_email_domains": "https://company.com/path"})
	if err != nil {
		t.Fatalf("a pasted URL must normalize to its domain: %v", err)
	}
	if updated.CorporateEmailDomains != "company.com" {
		t.Fatalf("corporate_email_domains = %q, want company.com", updated.CorporateEmailDomains)
	}
	if _, err := m.UpdateControls(ctx, map[string]any{"corporate_email_domains": "bad_domain!"}); err == nil {
		t.Fatal("invalid email domain input must be rejected")
	}
}
