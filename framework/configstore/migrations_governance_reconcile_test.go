package configstore

import (
	"context"
	"encoding/json"
	"reflect"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestReconcileBUMembershipPure(t *testing.T) {
	buA, ghost := "bu-a", "bu-ghost"
	teams := []reconcileTeam{
		{ID: "t1", BU: &buA},   // column says bu-a
		{ID: "t2"},             // only listed by bu-b
		{ID: "t3", BU: &ghost}, // column points at a missing unit
		{ID: "t4", BU: &buA},   // column says bu-a, bu-b also lists it: column wins
	}
	units := []reconcileUnit{
		{ID: "bu-a", Teams: []string{"t1", "missing"}},
		{ID: "bu-b", Teams: []string{"t2", "t4"}},
	}
	teamBU, unitTeams := reconcileBUMembership(teams, units)
	if teamBU["t1"] != "bu-a" || teamBU["t2"] != "bu-b" || teamBU["t4"] != "bu-a" {
		t.Fatalf("teamBU = %v", teamBU)
	}
	if _, ok := teamBU["t3"]; ok {
		t.Fatal("a team pointing at a missing unit must be unlinked")
	}
	if !reflect.DeepEqual(unitTeams["bu-a"], []string{"t1", "t4"}) || !reflect.DeepEqual(unitTeams["bu-b"], []string{"t2"}) {
		t.Fatalf("unitTeams = %v", unitTeams)
	}
}

func TestMigrationGovernanceReconcile_DB(t *testing.T) {
	db, err := gorm.Open(sqlite.Open(":memory:"), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	if err := db.AutoMigrate(allConfigstoreModels()...); err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	now := time.Now()
	bu := "bu-1"
	ghost := "bu-ghost"
	listed, _ := json.Marshal([]string{"t-listed", "t-gone"})
	listedStr := string(listed)
	must := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	must(db.Create(&tables.TableBusinessUnit{ID: bu, Name: "BU", CreatedAt: now, UpdatedAt: now}).Error)
	must(db.Model(&tables.TableBusinessUnit{}).Where("id = ?", bu).Update("team_ids_json", listedStr).Error)
	must(db.Create(&tables.TableTeam{ID: "t-listed", Name: "listed"}).Error)
	must(db.Create(&tables.TableTeam{ID: "t-col", Name: "col", BusinessUnitID: &bu}).Error)
	must(db.Create(&tables.TableTeam{ID: "t-ghost", Name: "ghost", BusinessUnitID: &ghost}).Error)
	active := true
	must(db.Create(&tables.TableVirtualKey{ID: "vk-1", Name: "vk", IsActive: &active}).Error)
	must(db.Create(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-1", TeamID: "t-listed", CreatedAt: now, UpdatedAt: now}).Error)
	must(db.Create(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-1", TeamID: "t-deleted", CreatedAt: now, UpdatedAt: now}).Error)
	must(db.Create(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-deleted", TeamID: "t-listed", CreatedAt: now, UpdatedAt: now}).Error)

	t.Setenv(governanceReconcileDryRunEnv, "true")
	must(migrationGovernanceReconcile(ctx, db, schemaTestLogger{}))
	var joinCount int64
	db.Model(&tables.TableVirtualKeyTeam{}).Count(&joinCount)
	if joinCount != 3 || db.Migrator().HasTable(governanceReconcileBackupTable) {
		t.Fatalf("dry run changed data (joins=%d)", joinCount)
	}

	t.Setenv(governanceReconcileDryRunEnv, "")
	must(migrationGovernanceReconcile(ctx, db, schemaTestLogger{}))
	must(migrationGovernanceReconcile(ctx, db, schemaTestLogger{})) // idempotent

	db.Model(&tables.TableVirtualKeyTeam{}).Count(&joinCount)
	if joinCount != 1 {
		t.Fatalf("orphan join rows left: %d", joinCount)
	}
	var listedTeam, ghostTeam tables.TableTeam
	must(db.First(&listedTeam, "id = ?", "t-listed").Error)
	must(db.First(&ghostTeam, "id = ?", "t-ghost").Error)
	if listedTeam.BusinessUnitID == nil || *listedTeam.BusinessUnitID != bu {
		t.Fatalf("listed team must be linked to its unit: %v", listedTeam.BusinessUnitID)
	}
	if ghostTeam.BusinessUnitID != nil {
		t.Fatalf("team pointing at a missing unit must be unlinked: %v", *ghostTeam.BusinessUnitID)
	}
	var unit tables.TableBusinessUnit
	must(db.First(&unit, "id = ?", bu).Error)
	if !reflect.DeepEqual(unit.ParsedTeamIDs, []string{"t-col", "t-listed"}) {
		t.Fatalf("unit team ids = %v", unit.ParsedTeamIDs)
	}
	var backups int64
	db.Table(governanceReconcileBackupTable).Count(&backups)
	if backups == 0 {
		t.Fatal("changed rows must be backed up")
	}
}
