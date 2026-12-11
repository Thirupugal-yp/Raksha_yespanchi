package configstore

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/migrator"
	"gorm.io/gorm"
)

// A team's Business Unit is stored twice: governance_teams.business_unit_id and the unit's own
// team_ids list. They can drift apart, and join rows (virtual key -> user/team/customer/unit)
// can outlive the thing they point at. This migration makes the two agree and removes dangling
// join rows.
//
// Rules: a team's business_unit_id wins when it points at an existing unit; otherwise the unit
// that lists the team claims it (lowest unit id if several do). Unknown ids are dropped. Every
// removed/changed row is copied to governance_reconcile_backup first.
// GOVERNANCE_RECONCILE_DRY_RUN=true only reports counts and does not record the migration.

const (
	governanceReconcileMigrationID = "governance_reconcile_bu_team_and_orphans"
	governanceReconcileDryRunEnv   = "GOVERNANCE_RECONCILE_DRY_RUN"
	governanceReconcileBackupTable = "governance_reconcile_backup"
)

type governanceReconcileBackup struct {
	ID          uint      `gorm:"primaryKey;autoIncrement"`
	SourceTable string    `gorm:"column:source_table;size:64;index"`
	RowID       string    `gorm:"column:row_id;size:128;index"`
	Original    string    `gorm:"type:text"`
	CreatedAt   time.Time `gorm:"autoCreateTime"`
}

func (governanceReconcileBackup) TableName() string { return governanceReconcileBackupTable }

type governanceReconcileStats struct {
	TeamsLinked, TeamsUnlinked, UnitsRewritten, OrphanJoinRows int
}

type reconcileTeam struct {
	ID string
	BU *string
}

type reconcileUnit struct {
	ID    string
	Teams []string
}

// reconcileBUMembership is the pure part: given the teams and units it returns the final
// team->unit mapping and each unit's final sorted team list.
func reconcileBUMembership(teams []reconcileTeam, units []reconcileUnit) (teamBU map[string]string, unitTeams map[string][]string) {
	unitSet := make(map[string]bool, len(units))
	for _, u := range units {
		unitSet[u.ID] = true
	}
	teamSet := make(map[string]bool, len(teams))
	teamBU = make(map[string]string, len(teams))
	for _, t := range teams {
		teamSet[t.ID] = true
		if t.BU != nil && unitSet[*t.BU] {
			teamBU[t.ID] = *t.BU
		}
	}
	sorted := append([]reconcileUnit(nil), units...)
	sort.Slice(sorted, func(i, j int) bool { return sorted[i].ID < sorted[j].ID })
	for _, u := range sorted {
		for _, tid := range u.Teams {
			if !teamSet[tid] {
				continue
			}
			if _, owned := teamBU[tid]; !owned {
				teamBU[tid] = u.ID
			}
		}
	}
	unitTeams = make(map[string][]string, len(units))
	for _, u := range units {
		unitTeams[u.ID] = []string{}
	}
	for tid, bu := range teamBU {
		unitTeams[bu] = append(unitTeams[bu], tid)
	}
	for bu := range unitTeams {
		sort.Strings(unitTeams[bu])
	}
	return teamBU, unitTeams
}

func backupGovernanceRow(tx *gorm.DB, table, id string, original any) error {
	raw, err := json.Marshal(original)
	if err != nil {
		return err
	}
	return tx.Create(&governanceReconcileBackup{SourceTable: table, RowID: id, Original: string(raw)}).Error
}

func reconcileGovernance(ctx context.Context, tx *gorm.DB, dry bool) (governanceReconcileStats, error) {
	var st governanceReconcileStats
	teamTable, buTable := tables.TableTeam{}.TableName(), tables.TableBusinessUnit{}.TableName()

	var teamRows []map[string]any
	if err := tx.WithContext(ctx).Table(teamTable).Select("id", "business_unit_id").Find(&teamRows).Error; err != nil {
		return st, fmt.Errorf("load teams: %w", err)
	}
	var buRows []map[string]any
	if err := tx.WithContext(ctx).Table(buTable).Select("id", "team_ids_json").Find(&buRows).Error; err != nil {
		return st, fmt.Errorf("load business units: %w", err)
	}
	teams := make([]reconcileTeam, 0, len(teamRows))
	currentBU := map[string]string{}
	for _, r := range teamRows {
		t := reconcileTeam{ID: rowString(r["id"])}
		if bu := strings.TrimSpace(rowString(r["business_unit_id"])); bu != "" {
			t.BU = &bu
			currentBU[t.ID] = bu
		}
		teams = append(teams, t)
	}
	units := make([]reconcileUnit, 0, len(buRows))
	currentList := map[string]string{}
	for _, r := range buRows {
		u := reconcileUnit{ID: rowString(r["id"])}
		raw := rowString(r["team_ids_json"])
		currentList[u.ID] = raw
		if strings.TrimSpace(raw) != "" {
			_ = json.Unmarshal([]byte(raw), &u.Teams)
		}
		units = append(units, u)
	}

	teamBU, unitTeams := reconcileBUMembership(teams, units)

	for _, t := range teams {
		want, has := teamBU[t.ID]
		have := currentBU[t.ID]
		if has && want == have || !has && have == "" {
			continue
		}
		if has {
			st.TeamsLinked++
		} else {
			st.TeamsUnlinked++
		}
		if dry {
			continue
		}
		if err := backupGovernanceRow(tx, teamTable, t.ID, map[string]any{"id": t.ID, "business_unit_id": have}); err != nil {
			return st, err
		}
		var value any
		if has {
			value = want
		}
		if err := tx.WithContext(ctx).Table(teamTable).Where("id = ?", t.ID).Update("business_unit_id", value).Error; err != nil {
			return st, err
		}
	}
	for _, u := range units {
		wantJSON, _ := json.Marshal(unitTeams[u.ID])
		var haveList []string
		if raw := strings.TrimSpace(currentList[u.ID]); raw != "" {
			_ = json.Unmarshal([]byte(raw), &haveList)
		}
		sort.Strings(haveList)
		haveJSON, _ := json.Marshal(append([]string{}, haveList...))
		if string(wantJSON) == string(haveJSON) {
			continue
		}
		st.UnitsRewritten++
		if dry {
			continue
		}
		if err := backupGovernanceRow(tx, buTable, u.ID, map[string]any{"id": u.ID, "team_ids_json": currentList[u.ID]}); err != nil {
			return st, err
		}
		if err := tx.WithContext(ctx).Table(buTable).Where("id = ?", u.ID).Update("team_ids_json", string(wantJSON)).Error; err != nil {
			return st, err
		}
	}

	vkTable := tables.TableVirtualKey{}.TableName()
	joins := []struct{ table, col, target string }{
		{tables.TableVirtualKeyUser{}.TableName(), "user_id", tables.TableUser{}.TableName()},
		{tables.TableVirtualKeyTeam{}.TableName(), "team_id", teamTable},
		{tables.TableVirtualKeyCustomer{}.TableName(), "customer_id", tables.TableCustomer{}.TableName()},
		{tables.TableVirtualKeyBusinessUnit{}.TableName(), "business_unit_id", buTable},
	}
	for _, j := range joins {
		if !tx.Migrator().HasTable(j.table) || !tx.Migrator().HasTable(j.target) {
			continue
		}
		var orphans []map[string]any
		q := tx.WithContext(ctx).Table(j.table).
			Where("virtual_key_id NOT IN (?)", tx.Table(vkTable).Select("id")).
			Or(j.col+" NOT IN (?)", tx.Table(j.target).Select("id"))
		if err := q.Find(&orphans).Error; err != nil {
			return st, fmt.Errorf("scan %s: %w", j.table, err)
		}
		st.OrphanJoinRows += len(orphans)
		if dry {
			continue
		}
		for _, o := range orphans {
			id := rowString(o["id"])
			if err := backupGovernanceRow(tx, j.table, id, o); err != nil {
				return st, err
			}
			if err := tx.WithContext(ctx).Exec("DELETE FROM "+j.table+" WHERE id = ?", o["id"]).Error; err != nil {
				return st, err
			}
		}
	}
	return st, nil
}

func migrationGovernanceReconcile(ctx context.Context, db *gorm.DB, logger schemas.Logger) error {
	logger.Info("[configstore] starting migration %s", governanceReconcileMigrationID)
	defer logger.Info("[configstore] finished migration %s", governanceReconcileMigrationID)

	dryRun := strings.EqualFold(strings.TrimSpace(os.Getenv(governanceReconcileDryRunEnv)), "true")
	run := func(tx *gorm.DB, dry bool) error {
		if !dry {
			if err := tx.WithContext(ctx).AutoMigrate(&governanceReconcileBackup{}); err != nil {
				return fmt.Errorf("create backup table: %w", err)
			}
		}
		st, err := reconcileGovernance(ctx, tx, dry)
		if err != nil {
			return err
		}
		logger.Info("[configstore] %s: teams_linked=%d teams_unlinked=%d units_rewritten=%d orphan_join_rows=%d dry_run=%v",
			governanceReconcileMigrationID, st.TeamsLinked, st.TeamsUnlinked, st.UnitsRewritten, st.OrphanJoinRows, dry)
		return nil
	}
	if dryRun {
		return run(db, true)
	}
	m := migrator.New(db, migrator.DefaultOptions, []*migrator.Migration{{
		ID:       governanceReconcileMigrationID,
		Migrate:  func(tx *gorm.DB) error { return run(tx, false) },
		Rollback: func(tx *gorm.DB) error { return nil }, // restore from governance_reconcile_backup if ever needed
	}})
	if err := m.Migrate(); err != nil {
		return fmt.Errorf("error while running %s migration: %w", governanceReconcileMigrationID, err)
	}
	return nil
}
