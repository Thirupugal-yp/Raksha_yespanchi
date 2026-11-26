package logstore

import (
	"context"
	"path/filepath"
	"testing"
	"time"

	"github.com/glebarez/sqlite"
	"gorm.io/gorm"
)

// Prompt Log and Search Log rows carry the Guard agent's email (same pick as the
// Guard Agents "Email" column), and the search box finds rows by that email.
func TestBrowserAILogsUserEmail(t *testing.T) {
	ctx := context.Background()
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "user_email.db")), &gorm.Config{})
	if err != nil {
		t.Fatalf("open sqlite: %v", err)
	}
	if sqlDB, _ := db.DB(); sqlDB != nil {
		defer sqlDB.Close()
	}
	mgr := NewBrowserAIManager(db)
	if err := mgr.AutoMigrate(ctx); err != nil {
		t.Fatalf("AutoMigrate: %v", err)
	}

	now := time.Now()
	agents := []BrowserAIAgent{
		{ID: "a-contact", Hostname: "pc1", ContactEmail: "Priya@corp.com", ADUpn: "priya@ad.corp.com", LastSeenAt: now, InstalledAt: now},
		{ID: "a-upn", Hostname: "pc2", ContactEmail: "not-an-email", ADUpn: "ravi@ad.corp.com", LastSeenAt: now, InstalledAt: now},
		{ID: "a-none", Hostname: "pc3", Username: "localuser", LastSeenAt: now, InstalledAt: now},
	}
	for i := range agents {
		if err := db.Create(&agents[i]).Error; err != nil {
			t.Fatalf("create agent: %v", err)
		}
	}
	for i, id := range []string{"a-contact", "a-upn", "a-none", "a-missing"} {
		if err := db.Create(&BrowserAILog{ID: "p" + id, AgentID: id, Timestamp: now.Add(time.Duration(i) * time.Second), Action: "Allowed", UserPromptFull: "hello"}).Error; err != nil {
			t.Fatalf("create log: %v", err)
		}
		if err := db.Create(&BrowserAISearchLog{ID: "s" + id, AgentID: id, Timestamp: now.Add(time.Duration(i) * time.Second), Query: "weather"}).Error; err != nil {
			t.Fatalf("create search log: %v", err)
		}
	}
	want := map[string]string{"a-contact": "Priya@corp.com", "a-upn": "ravi@ad.corp.com", "a-none": "", "a-missing": ""}
	wantUser := map[string]string{"a-contact": "priya@ad.corp.com", "a-upn": "ravi@ad.corp.com", "a-none": "localuser", "a-missing": ""}

	logs, _, err := mgr.GetLogs(ctx, "", "", "", "", 50, 0)
	if err != nil {
		t.Fatalf("GetLogs: %v", err)
	}
	if len(logs) != 4 {
		t.Fatalf("GetLogs returned %d rows, want 4", len(logs))
	}
	for _, l := range logs {
		if l.UserEmail != want[l.AgentID] {
			t.Errorf("prompt log %s: user_email=%q want %q", l.AgentID, l.UserEmail, want[l.AgentID])
		}
		if l.AgentUser != wantUser[l.AgentID] {
			t.Errorf("prompt log %s: agent_user=%q want %q", l.AgentID, l.AgentUser, wantUser[l.AgentID])
		}
	}
	search, _, _, _, _, err := mgr.GetSearchLogs(ctx, "", "", "", "", 50, 0)
	if err != nil {
		t.Fatalf("GetSearchLogs: %v", err)
	}
	for _, l := range search {
		if l.UserEmail != want[l.AgentID] {
			t.Errorf("search log %s: user_email=%q want %q", l.AgentID, l.UserEmail, want[l.AgentID])
		}
		if l.AgentUser != wantUser[l.AgentID] {
			t.Errorf("search log %s: agent_user=%q want %q", l.AgentID, l.AgentUser, wantUser[l.AgentID])
		}
	}

	// Search by email (case-insensitive) finds only that agent's rows.
	byMail, total, err := mgr.GetLogs(ctx, "", "", "", "PRIYA@corp", 50, 0)
	if err != nil || total != 1 || len(byMail) != 1 || byMail[0].AgentID != "a-contact" {
		t.Errorf("prompt search by email: total=%d rows=%v err=%v", total, byMail, err)
	}
	sByMail, sTotal, _, _, _, err := mgr.GetSearchLogs(ctx, "", "", "", "ravi@", 50, 0)
	if err != nil || sTotal != 1 || len(sByMail) != 1 || sByMail[0].AgentID != "a-upn" {
		t.Errorf("search-log search by email: total=%d rows=%v err=%v", sTotal, sByMail, err)
	}
	// Search by laptop user name finds that agent's rows.
	byUser, uTotal, err := mgr.GetLogs(ctx, "", "", "", "localuser", 50, 0)
	if err != nil || uTotal != 1 || len(byUser) != 1 || byUser[0].AgentID != "a-none" {
		t.Errorf("prompt search by user: total=%d err=%v", uTotal, err)
	}
	// A log saved with only the hostname (no agent_id) still gets the agent's email and user.
	if err := db.Create(&BrowserAILog{ID: "p-hostonly", AgentHostname: "PC2", Timestamp: now.Add(time.Minute), Action: "Allowed", UserPromptFull: "hi"}).Error; err != nil {
		t.Fatalf("create host-only log: %v", err)
	}
	if err := db.Create(&BrowserAISearchLog{ID: "s-hostonly", AgentHostname: "pc2", Timestamp: now.Add(time.Minute), Query: "q"}).Error; err != nil {
		t.Fatalf("create host-only search log: %v", err)
	}
	hostLogs, _, _ := mgr.GetLogs(ctx, "", "", "", "", 50, 0)
	for _, l := range hostLogs {
		if l.ID == "p-hostonly" && (l.UserEmail != "ravi@ad.corp.com" || l.AgentUser != "ravi@ad.corp.com") {
			t.Errorf("host-only prompt log: email=%q user=%q", l.UserEmail, l.AgentUser)
		}
	}
	hostSearch, _, _, _, _, _ := mgr.GetSearchLogs(ctx, "", "", "", "", 50, 0)
	for _, l := range hostSearch {
		if l.ID == "s-hostonly" && l.UserEmail != "ravi@ad.corp.com" {
			t.Errorf("host-only search log: email=%q user=%q", l.UserEmail, l.AgentUser)
		}
	}
	// A term matching no agent must not break the query or match everything.
	none, nTotal, err := mgr.GetLogs(ctx, "", "", "", "nobody-matches-this", 50, 0)
	if err != nil || nTotal != 0 || len(none) != 0 {
		t.Errorf("no-match search: total=%d err=%v", nTotal, err)
	}
}
