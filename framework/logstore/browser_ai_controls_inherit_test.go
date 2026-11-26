package logstore

import (
	"context"
	"testing"

	"github.com/gateway/gateway/framework/configstore/tables"
	sqlite "github.com/glebarez/sqlite"
	"gorm.io/gorm"
)

func newInheritTestManager(t *testing.T) (*BrowserAIManager, context.Context) {
	t.Helper()
	db, err := gorm.Open(sqlite.Open("file::memory:?cache=shared&_ctrl_inherit="+t.Name()), &gorm.Config{})
	if err != nil {
		t.Skipf("sqlite unavailable: %v", err)
	}
	ctx := context.Background()
	if err := db.AutoMigrate(&tables.TableCustomer{}, &tables.TableBusinessUnit{}, &tables.TableTeam{}, &tables.TableTeamMember{}, &tables.TableUser{}); err != nil {
		t.Skipf("governance tables unavailable on sqlite: %v", err)
	}
	m := NewBrowserAIManager(db)
	if err := m.AutoMigrate(ctx); err != nil {
		t.Fatalf("AutoMigrate: %v", err)
	}
	m.ensureGovernanceScopeColumns(ctx)
	if _, err := m.GetControlsForScope(ctx, ScopeCommon, "", "Common"); err != nil {
		t.Fatalf("seed common: %v", err)
	}
	return m, ctx
}

func strPtr(s string) *string { return &s }

// Customer C → Team T → users alice + bob.
func seedOrg(t *testing.T, m *BrowserAIManager, ctx context.Context) {
	t.Helper()
	db := m.GetDB().WithContext(ctx)
	must := func(err error) {
		if err != nil {
			t.Fatalf("seed org: %v", err)
		}
	}
	must(db.Create(&tables.TableCustomer{ID: "cust-1", Name: "Acme"}).Error)
	must(db.Create(&tables.TableTeam{ID: "team-1", Name: "Sales", CustomerID: strPtr("cust-1")}).Error)
	must(db.Create(&tables.TableUser{ID: "u-alice", Email: "alice@acme.com", Username: "alice"}).Error)
	must(db.Create(&tables.TableUser{ID: "u-bob", Email: "bob@acme.com", Username: "bob"}).Error)
	must(db.Create(&tables.TableTeamMember{TeamID: "team-1", UserID: "u-alice"}).Error)
	must(db.Create(&tables.TableTeamMember{TeamID: "team-1", UserID: "u-bob"}).Error)
}

func agentCtrl(t *testing.T, m *BrowserAIManager, ctx context.Context, email string) *BrowserControlSettings {
	t.Helper()
	c, err := m.GetControlsForAgent(ctx, email, "", "", nil)
	if err != nil || c == nil {
		t.Fatalf("GetControlsForAgent(%s): %v", email, err)
	}
	return c
}

func TestControlsInheritCommonCustomerTeamUser(t *testing.T) {
	m, ctx := newInheritTestManager(t)
	seedOrg(t, m, ctx)

	// Opening a scope in the admin UI must not freeze a copy of Common.
	if _, err := m.GetControlsForScope(ctx, ScopeCustomer, "cust-1", "Acme"); err != nil {
		t.Fatalf("view customer: %v", err)
	}
	var n int64
	m.GetDB().Model(&BrowserControlSettings{}).Where("scope_type = ?", ScopeCustomer).Count(&n)
	if n != 0 {
		t.Fatalf("viewing a scope created %d rows; want 0", n)
	}

	// Customer blocks clipboard → every user inside the customer.
	if _, err := m.UpdateControlsForScope(ctx, ScopeCustomer, "cust-1", "Acme", map[string]any{"block_clipboard": true}); err != nil {
		t.Fatalf("customer update: %v", err)
	}
	// Team blocks download → team users only.
	if _, err := m.UpdateControlsForScope(ctx, ScopeTeam, "team-1", "Sales", map[string]any{"block_download": true}); err != nil {
		t.Fatalf("team update: %v", err)
	}
	for _, email := range []string{"alice@acme.com", "bob@acme.com"} {
		c := agentCtrl(t, m, ctx, email)
		if !c.BlockClipboard || !c.BlockDownload {
			t.Fatalf("%s: clipboard=%v download=%v; want both true (customer + team)", email, c.BlockClipboard, c.BlockDownload)
		}
	}

	// Common must stay untouched.
	common, _ := m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
	if common.BlockClipboard || common.BlockDownload {
		t.Fatal("scoped edits leaked into Common")
	}
	if outsider := agentCtrl(t, m, ctx, "zed@other.com"); outsider.BlockClipboard || outsider.BlockDownload {
		t.Fatal("user outside the customer got customer/team overrides")
	}

	// A later Common change still reaches users inside the customer (no snapshot).
	if _, err := m.UpdateControlsForScope(ctx, ScopeCommon, "", "Common", map[string]any{"block_screenshot": true}); err != nil {
		t.Fatalf("common update: %v", err)
	}
	if c := agentCtrl(t, m, ctx, "alice@acme.com"); !c.BlockScreenshot {
		t.Fatal("Common change did not reach a customer user")
	}

	// User override wins for that user only.
	if _, err := m.UpdateControlsForScope(ctx, ScopeUser, "alice@acme.com", "alice", map[string]any{"block_clipboard": false}); err != nil {
		t.Fatalf("user update: %v", err)
	}
	if c := agentCtrl(t, m, ctx, "alice@acme.com"); c.BlockClipboard {
		t.Fatal("user override did not win over customer")
	}
	if c := agentCtrl(t, m, ctx, "bob@acme.com"); !c.BlockClipboard {
		t.Fatal("alice's override leaked to bob")
	}

	// Admin view shows only that scope's own overrides.
	view, _ := m.GetControlsForScope(ctx, ScopeCustomer, "cust-1", "Acme")
	if view.OverriddenFields != "block_clipboard" || !view.BlockClipboard || !view.BlockScreenshot {
		t.Fatalf("customer view = overridden %q clipboard %v screenshot %v", view.OverriddenFields, view.BlockClipboard, view.BlockScreenshot)
	}

	// Reset customer → bob follows Common again for clipboard.
	if _, err := m.ResetControlsForScope(ctx, ScopeCustomer, "cust-1", "Acme", nil); err != nil {
		t.Fatalf("reset: %v", err)
	}
	if c := agentCtrl(t, m, ctx, "bob@acme.com"); c.BlockClipboard || !c.BlockDownload {
		t.Fatalf("after reset bob clipboard=%v download=%v; want false/true", c.BlockClipboard, c.BlockDownload)
	}
}

func TestControlsResetSingleField(t *testing.T) {
	m, ctx := newInheritTestManager(t)
	if _, err := m.UpdateControlsForScope(ctx, ScopeUser, "x@corp.com", "x", map[string]any{"block_clipboard": true, "block_download": true}); err != nil {
		t.Fatalf("update: %v", err)
	}
	v, err := m.ResetControlsForScope(ctx, ScopeUser, "x@corp.com", "x", []string{"block_clipboard"})
	if err != nil {
		t.Fatalf("reset field: %v", err)
	}
	if v.BlockClipboard || !v.BlockDownload || v.OverriddenFields != "block_download" {
		t.Fatalf("after field reset: clipboard=%v download=%v overridden=%q", v.BlockClipboard, v.BlockDownload, v.OverriddenFields)
	}
	if _, err := m.ResetControlsForScope(ctx, ScopeCommon, "", "", nil); err == nil {
		t.Fatal("reset on Common must be rejected")
	}
}

func TestControlsLegacySnapshotMigrates(t *testing.T) {
	m, ctx := newInheritTestManager(t)
	common, _ := m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
	// Old-style full snapshot with one real difference.
	legacy := *common
	legacy.ID = ControlsIDForScope(ScopeTeam, "t-old")
	legacy.ScopeType = ScopeTeam
	legacy.ScopeID = "t-old"
	legacy.OverriddenFields = ""
	legacy.BlockDownload = true
	if err := m.GetDB().Create(&legacy).Error; err != nil {
		t.Fatalf("create legacy: %v", err)
	}
	// Identical snapshot → should be dropped.
	same := *common
	same.ID = ControlsIDForScope(ScopeTeam, "t-same")
	same.ScopeType = ScopeTeam
	same.ScopeID = "t-same"
	same.OverriddenFields = ""
	if err := m.GetDB().Create(&same).Error; err != nil {
		t.Fatalf("create same: %v", err)
	}

	v, _ := m.GetControlsForScope(ctx, ScopeTeam, "t-old", "")
	if v.OverriddenFields != "block_download" || !v.BlockDownload {
		t.Fatalf("legacy migrate: overridden=%q download=%v", v.OverriddenFields, v.BlockDownload)
	}
	if _, err := m.GetControlsForScope(ctx, ScopeTeam, "t-same", ""); err != nil {
		t.Fatalf("view same: %v", err)
	}
	var n int64
	m.GetDB().Model(&BrowserControlSettings{}).Where("id = ?", same.ID).Count(&n)
	if n != 0 {
		t.Fatal("identical legacy snapshot was not removed")
	}
}
