package handlers

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/google/uuid"
)

func TestPurgeUserRelationsRemovesBrowserAIAssignments(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	db := store.DB()
	ba := logstore.NewBrowserAIManager(db)
	ctx := context.Background()
	if err := ba.AutoMigrate(ctx); err != nil {
		t.Fatalf("browser AI migrate: %v", err)
	}

	uid := uuid.NewString()
	email := "purge-ba@test.local"
	user := &tables.TableUser{
		ID:        uid,
		Username:  "purge_ba_user",
		Email:     email,
		Password:  "hash",
		Role:      "user",
		Status:    tables.UserStatusApproved,
		CreatedAt: time.Now().UTC(),
		UpdatedAt: time.Now().UTC(),
	}
	if err := store.CreateUser(ctx, user); err != nil {
		t.Fatalf("CreateUser: %v", err)
	}
	if err := ba.CreateTarget(ctx, &logstore.BrowserTargetWebsite{
		Domain: "chatgpt.com", Monitored: true,
		ScopeType: logstore.ScopeUser, ScopeID: email, ScopeLabel: email,
	}); err != nil {
		t.Fatalf("create target: %v", err)
	}
	if err := ba.CreateRule(ctx, &logstore.BrowserGuardRule{
		Name: "secret", Pattern: "key", Action: "BLOCK", Active: true,
		ScopeType: logstore.ScopeUser, ScopeID: uid, ScopeLabel: "purge_ba_user",
	}); err != nil {
		t.Fatalf("create rule: %v", err)
	}

	if err := purgeUserRelations(ctx, store, nil, user); err != nil {
		t.Fatalf("purgeUserRelations: %v", err)
	}

	var targets, rules int64
	_ = db.Model(&logstore.BrowserTargetWebsite{}).Where("scope_type = ?", logstore.ScopeUser).Count(&targets)
	_ = db.Model(&logstore.BrowserGuardRule{}).Where("scope_type = ?", logstore.ScopeUser).Count(&rules)
	if targets != 0 || rules != 0 {
		t.Fatalf("browser AI user assignments remain: targets=%d rules=%d", targets, rules)
	}
	if _, err := store.GetUserByID(ctx, uid); err == nil {
		t.Fatal("user still present after purge")
	}
}

func TestPurgeTeamCascadeRemovesBrowserAIAssignments(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	db := store.DB()
	ba := logstore.NewBrowserAIManager(db)
	ctx := context.Background()
	if err := ba.AutoMigrate(ctx); err != nil {
		t.Fatalf("browser AI migrate: %v", err)
	}

	teamID := "team-" + uuid.NewString()[:8]
	if err := store.CreateTeam(ctx, &tables.TableTeam{
		ID: teamID, Name: "BA Team", CreatedAt: time.Now().UTC(), UpdatedAt: time.Now().UTC(),
	}); err != nil {
		t.Fatalf("CreateTeam: %v", err)
	}
	if err := ba.CreateTarget(ctx, &logstore.BrowserTargetWebsite{
		Domain: "gemini.google.com", Monitored: true,
		ScopeType: logstore.ScopeTeam, ScopeID: teamID, ScopeLabel: "BA Team",
	}); err != nil {
		t.Fatalf("create team target: %v", err)
	}

	if err := store.DeleteTeam(ctx, teamID); err != nil {
		t.Fatalf("DeleteTeam: %v", err)
	}
	purgeBrowserAIGovernanceScope(ctx, db, logstore.ScopeTeam, teamID)

	var left int64
	_ = db.Model(&logstore.BrowserTargetWebsite{}).Where("scope_type = ? AND scope_id = ?", logstore.ScopeTeam, teamID).Count(&left)
	if left != 0 {
		t.Fatalf("team-scoped targets remain: %d", left)
	}
}
