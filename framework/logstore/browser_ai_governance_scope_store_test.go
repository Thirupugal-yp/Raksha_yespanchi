package logstore

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestGovernanceScopePersistsInDB(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file::memory:?cache=shared&_gov_scope="+t.Name()), &gorm.Config{})
	if err != nil {
		t.Skipf("sqlite unavailable: %v", err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()
	if err := m.AutoMigrate(ctx); err != nil {
		t.Fatalf("AutoMigrate: %v", err)
	}
	m.ensureGovernanceScopeColumns(ctx)

	commonDomain := "chatgpt.com"
	if err := m.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain:     commonDomain,
		Monitored:  true,
		ScopeType:  ScopeCommon,
		ScopeLabel: "Common",
	}); err != nil {
		t.Fatalf("create common target: %v", err)
	}
	// Same domain under user scope must also store.
	if err := m.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain:     commonDomain,
		Monitored:  true,
		ScopeType:  ScopeUser,
		ScopeID:    "thru",
		ScopeLabel: "thru · thru@corp.com",
	}); err != nil {
		t.Fatalf("create user target: %v", err)
	}

	var rows []BrowserTargetWebsite
	if err := m.GetDB().WithContext(ctx).Where("domain = ?", commonDomain).Find(&rows).Error; err != nil {
		t.Fatalf("query targets: %v", err)
	}
	if len(rows) != 2 {
		t.Fatalf("expected 2 scoped rows, got %d", len(rows))
	}
	var userRow *BrowserTargetWebsite
	for i := range rows {
		if rows[i].ScopeType == ScopeUser && rows[i].ScopeID == "thru" {
			userRow = &rows[i]
		}
	}
	if userRow == nil {
		t.Fatal("user-scoped row missing from DB")
	}
	if userRow.ScopeLabel != "thru · thru@corp.com" {
		t.Fatalf("scope_label not stored: %q", userRow.ScopeLabel)
	}

	if err := m.CreateRule(ctx, &BrowserGuardRule{
		Name:       "PII thru",
		Pattern:    "ssn",
		Action:     "BLOCK",
		Active:     true,
		ScopeType:  ScopeUser,
		ScopeID:    "thru",
		ScopeLabel: "thru · thru@corp.com",
	}); err != nil {
		t.Fatalf("create user rule: %v", err)
	}
	var rules []BrowserGuardRule
	if err := m.GetDB().WithContext(ctx).Where("scope_type = ? AND scope_id = ?", ScopeUser, "thru").Find(&rules).Error; err != nil {
		t.Fatalf("query rules: %v", err)
	}
	if len(rules) != 1 || rules[0].ScopeLabel == "" {
		t.Fatalf("user rule not stored correctly: %+v", rules)
	}

	ctrl, err := m.UpdateControlsForScope(ctx, ScopeUser, "thru", "thru · thru@corp.com", map[string]any{
		"block_upload": true,
	})
	if err != nil {
		t.Fatalf("update user controls: %v", err)
	}
	if ctrl == nil || ctrl.ScopeType != ScopeUser || ctrl.ScopeID != "thru" || !ctrl.BlockUpload {
		t.Fatalf("user controls not stored: %+v", ctrl)
	}
	common, err := m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
	if err != nil || common == nil {
		t.Fatalf("common controls: %v", err)
	}
	if common.BlockUpload {
		t.Fatal("user controls edit must not mutate Common")
	}
}

func TestResolveAgentOrgContextAndTeamControls(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file::memory:?cache=shared&_gov_org="+t.Name()), &gorm.Config{})
	if err != nil {
		t.Skipf("sqlite unavailable: %v", err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()
	if err := m.AutoMigrate(ctx); err != nil {
		t.Fatalf("AutoMigrate: %v", err)
	}
	m.ensureGovernanceScopeColumns(ctx)

	now := time.Now()
	custID := "cust-1"
	buID := "bu-1"
	if err := db.AutoMigrate(&tables.TableUser{}, &tables.TableTeam{}, &tables.TableTeamMember{}, &tables.TableCustomer{}, &tables.TableBusinessUnit{}); err != nil {
		t.Fatalf("gov tables: %v", err)
	}
	if err := db.Create(&tables.TableCustomer{ID: custID, Name: "Acme", CreatedAt: now, UpdatedAt: now}).Error; err != nil {
		t.Fatalf("customer: %v", err)
	}
	if err := db.Create(&tables.TableBusinessUnit{ID: buID, Name: "Retail", CustomerID: &custID, CreatedAt: now, UpdatedAt: now}).Error; err != nil {
		t.Fatalf("bu: %v", err)
	}
	if err := db.Create(&tables.TableUser{
		ID: "u-alice", Username: "alice", Email: "alice@corp.com", Password: "x", Role: "user", Status: "approved",
		CreatedAt: now, UpdatedAt: now,
	}).Error; err != nil {
		t.Fatalf("user: %v", err)
	}
	if err := db.Create(&tables.TableTeam{
		ID: "t-eng", Name: "Engineering", CustomerID: &custID, BusinessUnitID: &buID, CreatedAt: now, UpdatedAt: now,
	}).Error; err != nil {
		t.Fatalf("team: %v", err)
	}
	if err := db.Create(&tables.TableTeamMember{TeamID: "t-eng", UserID: "u-alice", CreatedAt: now, UpdatedAt: now}).Error; err != nil {
		t.Fatalf("member: %v", err)
	}

	org := m.ResolveAgentOrgContext(ctx, "alice@corp.com", "alice", "")
	if org == nil || !orgHasID(org.TeamIDs, "t-eng") || !orgHasID(org.BusinessUnitIDs, buID) || !orgHasID(org.CustomerIDs, custID) {
		t.Fatalf("org cascade incomplete: %+v", org)
	}

	if _, err := m.UpdateControlsForScope(ctx, ScopeTeam, "t-eng", "Engineering", map[string]any{
		"block_upload": true,
	}); err != nil {
		t.Fatalf("team controls: %v", err)
	}
	ctrl, err := m.GetControlsForAgent(ctx, "alice@corp.com", "alice", "", org)
	if err != nil || ctrl == nil || ctrl.ScopeType != ScopeTeam || !ctrl.BlockUpload {
		t.Fatalf("team controls should apply to member agent: %+v err=%v", ctrl, err)
	}

	// Unrelated agent → Common only
	other := m.ResolveAgentOrgContext(ctx, "bob@corp.com", "bob", "")
	ctrl2, err := m.GetControlsForAgent(ctx, "bob@corp.com", "bob", "", other)
	if err != nil || ctrl2 == nil || ctrl2.ScopeType != ScopeCommon {
		t.Fatalf("unrelated agent must stay on Common: %+v err=%v", ctrl2, err)
	}
}
