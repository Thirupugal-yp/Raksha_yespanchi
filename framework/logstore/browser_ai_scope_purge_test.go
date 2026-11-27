package logstore

import (
	"context"
	"testing"
	"time"

	"github.com/glebarez/sqlite"
	"gorm.io/gorm"
)

func newPurgeTestManager(t *testing.T) *BrowserAIManager {
	t.Helper()
	db, err := gorm.Open(sqlite.Open("file:"+t.Name()+"?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Skipf("sqlite unavailable: %v", err)
	}
	m := NewBrowserAIManager(db)
	if err := m.AutoMigrate(context.Background()); err != nil {
		t.Fatalf("AutoMigrate: %v", err)
	}
	m.ensureGovernanceScopeColumns(context.Background())
	return m
}

func TestPurgeGovernanceScopeRemovesTargetsRulesControls(t *testing.T) {
	m := newPurgeTestManager(t)
	ctx := context.Background()
	uid := "user-abc-123"
	email := "thru@corp.com"

	if err := m.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain: "chatgpt.com", Monitored: true,
		ScopeType: ScopeUser, ScopeID: uid, ScopeLabel: "thru · " + email,
	}); err != nil {
		t.Fatalf("create target by id: %v", err)
	}
	if err := m.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain: "claude.ai", Monitored: true,
		ScopeType: ScopeUser, ScopeID: email, ScopeLabel: email,
	}); err != nil {
		t.Fatalf("create target by email: %v", err)
	}
	if err := m.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain: "keep-common.com", Monitored: true,
		ScopeType: ScopeCommon, ScopeLabel: "Common",
	}); err != nil {
		t.Fatalf("create common target: %v", err)
	}
	if err := m.CreateRule(ctx, &BrowserGuardRule{
		Name: "PII", Pattern: "ssn", Action: "BLOCK", Active: true,
		ScopeType: ScopeUser, ScopeID: uid, ScopeLabel: "thru",
	}); err != nil {
		t.Fatalf("create rule: %v", err)
	}
	if _, err := m.UpdateControlsForScope(ctx, ScopeUser, uid, "thru", map[string]any{
		"clipboard_enabled": false,
	}); err != nil {
		t.Fatalf("create controls: %v", err)
	}

	n, err := m.PurgeGovernanceScope(ctx, ScopeUser, UserScopePurgeIDs(uid, email, "thru")...)
	if err != nil {
		t.Fatalf("purge: %v", err)
	}
	if n < 3 {
		t.Fatalf("expected at least 3 rows purged, got %d", n)
	}

	var targets int64
	_ = m.GetDB().Model(&BrowserTargetWebsite{}).Where("scope_type = ?", ScopeUser).Count(&targets)
	if targets != 0 {
		t.Fatalf("user-scoped targets remain: %d", targets)
	}
	var common int64
	_ = m.GetDB().Model(&BrowserTargetWebsite{}).Where("scope_type = ?", ScopeCommon).Count(&common)
	if common != 1 {
		t.Fatalf("common target should remain, got %d", common)
	}
	var rules int64
	_ = m.GetDB().Model(&BrowserGuardRule{}).Where("scope_type = ?", ScopeUser).Count(&rules)
	if rules != 0 {
		t.Fatalf("user-scoped rules remain: %d", rules)
	}
	var controls int64
	_ = m.GetDB().Model(&BrowserControlSettings{}).
		Where("scope_type = ? AND scope_id = ?", ScopeUser, uid).Count(&controls)
	if controls != 0 {
		t.Fatalf("user-scoped controls remain: %d", controls)
	}
}

func TestPurgeGovernanceScopeRefusesCommon(t *testing.T) {
	m := newPurgeTestManager(t)
	if _, err := m.PurgeGovernanceScope(context.Background(), ScopeCommon); err == nil {
		t.Fatal("expected error refusing common purge")
	}
}

func TestDeleteAgentsCascadesDependentRows(t *testing.T) {
	m := newPurgeTestManager(t)
	ctx := context.Background()
	agentID := "agent-cascade-1"
	now := time.Now().UTC()
	if err := m.GetDB().Create(&BrowserAIAgent{
		ID: agentID, Hostname: "host-1", Status: AgentStatusActive, CreatedAt: now, UpdatedAt: now,
	}).Error; err != nil {
		t.Fatalf("create agent: %v", err)
	}
	if err := m.GetDB().Create(&BrowserAILog{
		ID: "log-1", Timestamp: now, AgentID: agentID, Platform: "chatgpt", CreatedAt: now,
	}).Error; err != nil {
		t.Fatalf("create log: %v", err)
	}
	if err := m.GetDB().Create(&BrowserAISearchLog{
		ID: "slog-1", Timestamp: now, AgentID: agentID, Engine: "Google", CreatedAt: now,
	}).Error; err != nil {
		t.Fatalf("create search log: %v", err)
	}
	if err := m.GetDB().Create(&BrowserAIAgentExtensionStatusEvent{
		ID: "evt-1", AgentID: agentID, Status: "online", StartedAt: now, CreatedAt: now,
	}).Error; err != nil {
		t.Fatalf("create extension event: %v", err)
	}
	if err := m.GetDB().Create(&BrowserAIWarningEmailLog{
		ID: "warn-1", AgentID: agentID, CreatedAt: now,
	}).Error; err != nil {
		t.Fatalf("create warning email: %v", err)
	}

	n, err := m.DeleteAgents(ctx, []string{agentID})
	if err != nil {
		t.Fatalf("DeleteAgents: %v", err)
	}
	if n != 1 {
		t.Fatalf("deleted agents = %d, want 1", n)
	}
	for _, pair := range []struct {
		name string
		count func() int64
	}{
		{"logs", func() int64 {
			var c int64
			_ = m.GetDB().Model(&BrowserAILog{}).Where("agent_id = ?", agentID).Count(&c)
			return c
		}},
		{"search", func() int64 {
			var c int64
			_ = m.GetDB().Model(&BrowserAISearchLog{}).Where("agent_id = ?", agentID).Count(&c)
			return c
		}},
		{"ext", func() int64 {
			var c int64
			_ = m.GetDB().Model(&BrowserAIAgentExtensionStatusEvent{}).Where("agent_id = ?", agentID).Count(&c)
			return c
		}},
		{"warn", func() int64 {
			var c int64
			_ = m.GetDB().Model(&BrowserAIWarningEmailLog{}).Where("agent_id = ?", agentID).Count(&c)
			return c
		}},
	} {
		if pair.count() != 0 {
			t.Fatalf("%s rows remain after agent delete", pair.name)
		}
	}
}

func TestValidateGovernanceScopeRejectsUnknown(t *testing.T) {
	if err := ValidateGovernanceScope("planet", "x"); err == nil {
		t.Fatal("expected unknown scope_type error")
	}
	if err := ValidateGovernanceScope(ScopeUser, ""); err == nil {
		t.Fatal("expected missing scope_id error")
	}
	if err := ValidateGovernanceScope(ScopeUser, "u1"); err != nil {
		t.Fatalf("valid user scope: %v", err)
	}
}
