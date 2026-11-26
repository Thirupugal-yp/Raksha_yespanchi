package logstore

import (
	"context"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/glebarez/sqlite"
	"gorm.io/gorm"
)

func newUninstallFlowManager(t *testing.T) *BrowserAIManager {
	t.Helper()
	db, err := gorm.Open(sqlite.Open("file:"+t.Name()+"?mode=memory&cache=private"), &gorm.Config{})
	if err != nil {
		t.Skipf("sqlite unavailable: %v", err)
	}
	m := NewBrowserAIManager(db)
	if err := m.AutoMigrate(context.Background()); err != nil {
		t.Fatalf("migrate: %v", err)
	}

	// Seed active license so UpsertAgentHeartbeat seat checks pass
	pub, priv, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatalf("ed25519: %v", err)
	}
	orig := MasterPublicKeyBytes
	MasterPublicKeyBytes = pub
	t.Cleanup(func() { MasterPublicKeyBytes = orig })

	payload := EnterpriseLicensePayload{
		Version:          "1.0",
		LicenseID:        "TEST-LIC-1",
		ClientName:       "Test Client",
		Tier:             "Enterprise On-Premise",
		MaxSeats:         500,
		MaxProductUsers:  500,
		InstallID:        "*",
		ServerHardwareID: "*",
		Revision:         1,
		IssuedAt:         time.Now().UTC().Format(time.RFC3339),
		ExpiresAt:        time.Now().UTC().Add(365 * 24 * time.Hour).Format(time.RFC3339),
	}
	rawPayload, _ := json.Marshal(payload)
	sig := ed25519.Sign(priv, rawPayload)
	inner, _ := json.Marshal(map[string]string{
		"format":      "gateway_enterprise_license_v1",
		"payload_b64": base64.StdEncoding.EncodeToString(rawPayload),
		"signature":   base64.StdEncoding.EncodeToString(sig),
	})
	token, err := SealLicenseFile(inner)
	if err != nil {
		t.Fatalf("seal: %v", err)
	}
	if _, err := m.GetOrCreateInstallID(context.Background()); err != nil {
		t.Fatalf("installID: %v", err)
	}
	if _, err := m.ActivateLicense(context.Background(), []byte(token), "admin"); err != nil {
		t.Fatalf("activate: %v", err)
	}
	return m
}

func TestUninstallKeyFlow_PerGuardCompanyRotateExpire(t *testing.T) {
	ctx := context.Background()
	m := newUninstallFlowManager(t)

	for _, id := range []string{"guard-a", "guard-b"} {
		if _, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{ID: id, Hostname: id + "-laptop"}); err != nil {
			t.Fatalf("heartbeat %s: %v", id, err)
		}
	}
	keyA, _, err := m.GetAgentUninstallKeyReveal(ctx, "guard-a")
	if err != nil || keyA == "" {
		t.Fatalf("reveal guard-a: key=%q err=%v", keyA, err)
	}
	keyB, _, err := m.GetAgentUninstallKeyReveal(ctx, "guard-b")
	if err != nil || keyB == "" || keyB == keyA {
		t.Fatalf("guard-b must have its own key: err=%v same=%v", err, keyB == keyA)
	}
	if again, _, _ := m.GetAgentUninstallKeyReveal(ctx, "guard-a"); again != keyA {
		t.Fatalf("repeat reveal on the same day must return the same key")
	}

	verify := func(agent, key string) bool {
		ok, _, err := m.VerifyAgentUninstallKey(ctx, agent, key)
		if err != nil {
			t.Fatalf("verify: %v", err)
		}
		return ok
	}
	if !verify("guard-a", keyA) {
		t.Fatal("guard-a key must uninstall guard-a")
	}
	if verify("guard-a", keyB) {
		t.Fatal("guard-b key must not uninstall guard-a")
	}

	const company = "Company-Uninstall-Key-2026"
	if _, err := m.SaveUninstallKey(ctx, company, "admin", nil); err != nil {
		t.Fatalf("save company key: %v", err)
	}
	if !verify("guard-a", company) || !verify("guard-b", company) {
		t.Fatal("company key must uninstall every Guard")
	}
	if verify("guard-a", "wrong-key") {
		t.Fatal("wrong key must be rejected")
	}

	rotated, _, err := m.RotateAgentUninstallKey(ctx, "guard-a")
	if err != nil || rotated == "" || rotated == keyA {
		t.Fatalf("rotate must issue a new key: err=%v", err)
	}
	if verify("guard-a", keyA) {
		t.Fatal("old key must stop working after rotation")
	}
	if !verify("guard-a", rotated) {
		t.Fatal("rotated key must work")
	}

	yesterday := time.Now().UTC().Add(-25 * time.Hour)
	if err := m.db.Model(&BrowserAIAgent{}).Where("id = ?", "guard-a").Update("uninstall_key_rotated_at", yesterday).Error; err != nil {
		t.Fatalf("age key: %v", err)
	}
	if verify("guard-a", rotated) {
		t.Fatal("yesterday's key must stop working")
	}
	if !verify("guard-a", company) {
		t.Fatal("company key must still work when the daily key expired")
	}
	n, err := m.AutoRotateDailyAgentUninstallKeys(ctx)
	if err != nil || n < 1 {
		t.Fatalf("daily auto-rotate: n=%d err=%v", n, err)
	}
	today, _, err := m.GetAgentUninstallKeyReveal(ctx, "guard-a")
	if err != nil || today == "" || today == rotated {
		t.Fatalf("admin must see a new key after daily rotation: err=%v", err)
	}
	if !verify("guard-a", today) {
		t.Fatal("today's key must work")
	}
}

func TestUninstalledAgentStatusPreservedAcrossHeartbeats(t *testing.T) {
	ctx := context.Background()
	m := newUninstallFlowManager(t)

	agentID := "guard-test-uninstalled"
	// 1. Initial heartbeat registers active agent
	agent, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:       agentID,
		Hostname: "test-laptop",
		Username: "employee1",
	})
	if err != nil || agent.Status != AgentStatusActive {
		t.Fatalf("expected active agent on initial heartbeat, got status=%v err=%v", agent.Status, err)
	}

	// 2. Mark agent uninstalled (as happens when uninstall key is verified)
	uninstalledAgent, err := m.MarkAgentUninstalled(ctx, agentID)
	if err != nil {
		t.Fatalf("MarkAgentUninstalled failed: %v", err)
	}
	if uninstalledAgent.Status != AgentStatusUninstalled {
		t.Fatalf("expected status uninstalled, got %q", uninstalledAgent.Status)
	}
	if uninstalledAgent.UninstalledAt == nil {
		t.Fatal("expected non-nil UninstalledAt")
	}
	originalUninstalledAt := *uninstalledAgent.UninstalledAt

	// 3. Trailing heartbeat from shutting-down agent process lands
	hbAgent, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:       agentID,
		Hostname: "test-laptop",
		Username: "employee1",
	})
	if err != nil {
		t.Fatalf("trailing heartbeat failed: %v", err)
	}

	// 4. Must STILL be uninstalled, not resurrected to active!
	if hbAgent.Status != AgentStatusUninstalled {
		t.Fatalf("trailing heartbeat resurrected agent to %q, expected %q", hbAgent.Status, AgentStatusUninstalled)
	}
	if hbAgent.UninstalledAt == nil || !hbAgent.UninstalledAt.Equal(originalUninstalledAt) {
		t.Fatalf("UninstalledAt timestamp was modified or cleared by heartbeat")
	}

	// 5. ListAgents must list this agent with status "uninstalled"
	agents, total, err := m.ListAgents(ctx, "", "", 10, 0)
	if err != nil || total != 1 || len(agents) != 1 {
		t.Fatalf("ListAgents failed: total=%d len=%d err=%v", total, len(agents), err)
	}
	if agents[0].Status != AgentStatusUninstalled {
		t.Fatalf("ListAgents returned agent with status %q, expected %q", agents[0].Status, AgentStatusUninstalled)
	}
}

func TestTamperDetection_UnauthorizedUninstallAttempt(t *testing.T) {
	ctx := context.Background()
	m := newUninstallFlowManager(t)

	agentID := "guard-tamper-target"
	// 1. Initial agent heartbeat registers active agent with "ok" health
	agent, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:           agentID,
		Hostname:     "finance-laptop-01",
		Username:     "john.doe",
		IPAddress:    "192.168.1.55",
		HealthStatus: "ok",
		HealthDetail: "All security checks passed",
	})
	if err != nil || agent.Status != AgentStatusActive {
		t.Fatalf("expected active agent on initial heartbeat, got err=%v", err)
	}
	if agent.HealthStatus != "ok" {
		t.Fatalf("expected health status 'ok', got %q", agent.HealthStatus)
	}

	// 2. Employee enters invalid uninstall key -> verification fails
	ok, _, err := m.VerifyAgentUninstallKey(ctx, agentID, "wrong-password-123")
	if err != nil {
		t.Fatalf("verify error: %v", err)
	}
	if ok {
		t.Fatal("wrong uninstall key must be rejected")
	}

	// 3. Unauthorized uninstall triggers tamper recording
	tamperReason := "Unauthorized uninstall attempted with invalid key"
	if err := m.RecordAgentTamper(ctx, agentID, tamperReason); err != nil {
		t.Fatalf("RecordAgentTamper failed: %v", err)
	}

	// 4. Verify in DB that agent is marked "tampered"
	storedAgent, err := m.GetAgent(ctx, agentID)
	if err != nil {
		t.Fatalf("GetAgent failed: %v", err)
	}
	if storedAgent.HealthStatus != "tampered" {
		t.Fatalf("expected health_status 'tampered', got %q", storedAgent.HealthStatus)
	}
	if !strings.Contains(storedAgent.HealthDetail, tamperReason) {
		t.Fatalf("expected health_detail to contain %q, got %q", tamperReason, storedAgent.HealthDetail)
	}

	// 5. Verify ListAgents reports health_status "tampered"
	agents, total, err := m.ListAgents(ctx, "", "", 10, 0)
	if err != nil || total < 1 {
		t.Fatalf("ListAgents failed: total=%d err=%v", total, err)
	}
	var found *BrowserAIAgent
	for i := range agents {
		if agents[i].ID == agentID {
			found = &agents[i]
			break
		}
	}
	if found == nil {
		t.Fatalf("agent %s not found in ListAgents", agentID)
	}
	if found.HealthStatus != "tampered" {
		t.Fatalf("ListAgents expected health_status 'tampered', got %q", found.HealthStatus)
	}

	// 6. Subagent sends subsequent regular heartbeat with HealthStatus "ok"
	// The tamper flag MUST be sticky and NOT overwritten by regular heartbeats!
	hbAgent, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:           agentID,
		Hostname:     "finance-laptop-01",
		Username:     "john.doe",
		IPAddress:    "192.168.1.55",
		HealthStatus: "ok",
		HealthDetail: "Normal proxy operations",
	})
	if err != nil {
		t.Fatalf("heartbeat failed: %v", err)
	}
	if hbAgent.HealthStatus != "tampered" {
		t.Fatalf("CRITICAL SECURITY FLAW: heartbeat wiped out tamper status! Got %q, expected 'tampered'", hbAgent.HealthStatus)
	}

	// 7. Admin acknowledges and clears the tamper alert
	if err := m.ClearAgentTamper(ctx, agentID); err != nil {
		t.Fatalf("ClearAgentTamper failed: %v", err)
	}
	cleared, err := m.GetAgent(ctx, agentID)
	if err != nil {
		t.Fatalf("GetAgent after clear: %v", err)
	}
	if cleared.HealthStatus != "ok" {
		t.Fatalf("after clear expected ok, got %q", cleared.HealthStatus)
	}
	// 7b. Stale local tamper.flag must NOT bring Tampered back after Acknowledge.
	staleHB, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:           agentID,
		Hostname:     agentID + "-laptop",
		HealthStatus: "tampered",
		HealthDetail: "Unauthorized uninstall attempted with invalid key",
		Status:       AgentStatusActive,
	})
	if err != nil {
		t.Fatalf("stale tamper heartbeat: %v", err)
	}
	if staleHB.HealthStatus != "ok" {
		t.Fatalf("Acknowledge must stick against stale tamper.flag heartbeat; got %q", staleHB.HealthStatus)
	}
	// 7c. A NEW ReportAgentTamper (fresh bad key / kill) may set Tampered again.
	if err := m.RecordAgentTamper(ctx, agentID, "Unauthorized process kill / remove attempt"); err != nil {
		t.Fatalf("RecordAgentTamper after clear: %v", err)
	}
	fresh, err := m.GetAgent(ctx, agentID)
	if err != nil {
		t.Fatalf("GetAgent after fresh tamper: %v", err)
	}
	if fresh.HealthStatus != "tampered" {
		t.Fatalf("new tamper event must show Tampered again, got %q", fresh.HealthStatus)
	}
	// 8. Admin clears again — then normal heartbeat stays ok.
	if err := m.ClearAgentTamper(ctx, agentID); err != nil {
		t.Fatalf("ClearAgentTamper (2nd): %v", err)
	}
	normalHbAgent, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:           agentID,
		Hostname:     "finance-laptop-01",
		Username:     "john.doe",
		IPAddress:    "192.168.1.55",
		HealthStatus: "ok",
		HealthDetail: "All checks passing",
	})
	if err != nil {
		t.Fatalf("heartbeat failed: %v", err)
	}
	if normalHbAgent.HealthStatus != "ok" {
		t.Fatalf("expected health_status 'ok', got %q", normalHbAgent.HealthStatus)
	}

	// 9. Legitimate uninstall with proper key marks agent uninstalled
	uninstalledAgent, err := m.MarkAgentUninstalled(ctx, agentID)
	if err != nil {
		t.Fatalf("MarkAgentUninstalled failed: %v", err)
	}
	if uninstalledAgent.Status != AgentStatusUninstalled {
		t.Fatalf("expected status uninstalled, got %q", uninstalledAgent.Status)
	}
}

func TestOfflineAgentNeverAutoUninstalled(t *testing.T) {
	ctx := context.Background()
	m := newUninstallFlowManager(t)

	agentID := "guard-offline-laptop"
	// 1. Agent was active 10 minutes ago
	tenMinutesAgo := time.Now().Add(-10 * time.Minute)
	_, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:        agentID,
		Hostname:  "sales-laptop-offline",
		Username:  "alice",
		IPAddress: "192.168.1.88",
	})
	if err != nil {
		t.Fatalf("heartbeat failed: %v", err)
	}
	// Manually age the last seen timestamp
	db := m.GetDB()
	if err := db.Model(&BrowserAIAgent{}).Where("id = ?", agentID).Update("last_seen_at", tenMinutesAgo).Error; err != nil {
		t.Fatalf("update last_seen_at: %v", err)
	}

	// 2. Call ReconcileMissingGuardsForOfflineAgents, CountAgentsStatus, and ListAgents
	m.ReconcileMissingGuardsForOfflineAgents(ctx)

	active, uninstalled, paused, offline, err := m.CountAgentsStatus(ctx, "")
	if err != nil {
		t.Fatalf("CountAgentsStatus failed: %v", err)
	}
	if offline != 1 {
		t.Fatalf("expected offline count to be 1, got %d", offline)
	}
	if uninstalled != 0 {
		t.Fatalf("CRITICAL BUG: offline laptop was automatically uninstalled! uninstalled count = %d", uninstalled)
	}
	if active != 0 || paused != 0 {
		t.Fatalf("unexpected counts: active=%d paused=%d", active, paused)
	}

	// 3. Verify via ListAgents and GetAgent that status remains Active and IsOnline is false
	agents, total, err := m.ListAgents(ctx, "", "", 10, 0)
	if err != nil || total != 1 || len(agents) != 1 {
		t.Fatalf("ListAgents: total=%d len=%d err=%v", total, len(agents), err)
	}
	if agents[0].Status != AgentStatusActive {
		t.Fatalf("offline agent status got converted to %q, MUST remain %q", agents[0].Status, AgentStatusActive)
	}
	if agents[0].IsOnline {
		t.Fatalf("offline agent should have IsOnline=false")
	}

	gotAgent, err := m.GetAgent(ctx, agentID)
	if err != nil {
		t.Fatalf("GetAgent failed: %v", err)
	}
	if gotAgent.Status != AgentStatusActive {
		t.Fatalf("GetAgent status got converted to %q, MUST remain %q", gotAgent.Status, AgentStatusActive)
	}
	if gotAgent.IsOnline {
		t.Fatalf("GetAgent should have IsOnline=false")
	}
}

func TestUninstalledAgentForcesExtensionStatusUninstalled(t *testing.T) {
	ctx := context.Background()
	m := newUninstallFlowManager(t)

	agentID := "guard-ext-test"
	// 1. Initial heartbeat with extension connected
	_, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:              agentID,
		Hostname:        "dev-box",
		ExtensionStatus: "connected",
	})
	if err != nil {
		t.Fatalf("heartbeat: %v", err)
	}

	agent, err := m.GetAgent(ctx, agentID)
	if err != nil {
		t.Fatalf("GetAgent: %v", err)
	}
	if agent.ExtensionStatus != "connected" {
		t.Fatalf("expected connected, got %q", agent.ExtensionStatus)
	}

	// 2. Mark agent uninstalled (e.g. local or remote uninstall)
	uninstalledAgent, err := m.MarkAgentUninstalled(ctx, agentID)
	if err != nil {
		t.Fatalf("MarkAgentUninstalled: %v", err)
	}
	if uninstalledAgent.Status != AgentStatusUninstalled {
		t.Fatalf("expected status uninstalled, got %q", uninstalledAgent.Status)
	}
	if uninstalledAgent.ExtensionStatus != "uninstalled" {
		t.Fatalf("CRITICAL: uninstalled agent has ExtensionStatus %q, MUST be 'uninstalled'", uninstalledAgent.ExtensionStatus)
	}

	// 3. GetAgent and ListAgents MUST both return ExtensionStatus == "uninstalled"
	gotAgent, err := m.GetAgent(ctx, agentID)
	if err != nil {
		t.Fatalf("GetAgent: %v", err)
	}
	if gotAgent.ExtensionStatus != "uninstalled" {
		t.Fatalf("GetAgent returned extension_status %q, MUST be 'uninstalled'", gotAgent.ExtensionStatus)
	}

	agents, _, err := m.ListAgents(ctx, "", "", 10, 0)
	if err != nil || len(agents) == 0 {
		t.Fatalf("ListAgents err=%v", err)
	}
	if agents[0].ExtensionStatus != "uninstalled" {
		t.Fatalf("ListAgents returned extension_status %q, MUST be 'uninstalled'", agents[0].ExtensionStatus)
	}

	// 4. Trailing heartbeat attempting to report "connected" MUST NOT overwrite uninstalled
	trailingHb, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:              agentID,
		Hostname:        "dev-box",
		ExtensionStatus: "connected",
	})
	if err != nil {
		t.Fatalf("trailing heartbeat: %v", err)
	}
	if trailingHb.Status != AgentStatusUninstalled {
		t.Fatalf("expected status uninstalled, got %q", trailingHb.Status)
	}
	if trailingHb.ExtensionStatus != "uninstalled" {
		t.Fatalf("trailing heartbeat corrupted extension status to %q, MUST be 'uninstalled'", trailingHb.ExtensionStatus)
	}
}

func TestExtensionStatusTransitions_ConnectedOffUninstalled(t *testing.T) {
	ctx := context.Background()
	m := newUninstallFlowManager(t)

	agentID := "guard-ext-toggle"

	// 1. Extension Connected
	hb1, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:              agentID,
		Hostname:        "toggle-pc",
		ExtensionStatus: "connected",
	})
	if err != nil || hb1.ExtensionStatus != "connected" {
		t.Fatalf("hb1 failed or status != connected: %v", hb1.ExtensionStatus)
	}

	// 2. Extension turned Off
	hb2, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:              agentID,
		Hostname:        "toggle-pc",
		ExtensionStatus: "off",
	})
	if err != nil || hb2.ExtensionStatus != "off" {
		t.Fatalf("hb2 failed or status != off: %v", hb2.ExtensionStatus)
	}

	// 3. Extension Removed / Uninstalled
	hb3, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:              agentID,
		Hostname:        "toggle-pc",
		ExtensionStatus: "uninstalled",
	})
	if err != nil || hb3.ExtensionStatus != "uninstalled" {
		t.Fatalf("hb3 failed or status != uninstalled: %v", hb3.ExtensionStatus)
	}

	// 4. Extension re-installed and Connected
	hb4, err := m.UpsertAgentHeartbeat(ctx, &BrowserAIAgent{
		ID:              agentID,
		Hostname:        "toggle-pc",
		ExtensionStatus: "connected",
	})
	if err != nil || hb4.ExtensionStatus != "connected" {
		t.Fatalf("hb4 failed or status != connected: %v", hb4.ExtensionStatus)
	}

	// 5. Verify event history
	events, err := m.ListAgentExtensionStatusHistory(ctx, agentID, 10)
	if err != nil {
		t.Fatalf("ListAgentExtensionStatusHistory failed: %v", err)
	}
	if len(events) < 4 {
		t.Fatalf("expected at least 4 recorded lifecycle transitions, got %d", len(events))
	}
}

