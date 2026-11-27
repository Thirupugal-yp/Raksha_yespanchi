package logstore

import (
	"context"
	"path/filepath"
	"testing"
	"time"
)

func TestCanUseMatViewFiltersRejectsNonAggregateStatuses(t *testing.T) {
	if !canUseMatViewFilters(SearchFilters{}) {
		t.Fatal("empty filters should be matview-eligible")
	}
	if !canUseMatViewFilters(SearchFilters{Status: []string{"success", "error"}}) {
		t.Fatal("success/error filters should be matview-eligible")
	}
	for _, st := range []string{"cancelled", "warning", "processing"} {
		if canUseMatViewFilters(SearchFilters{Status: []string{st}}) {
			t.Fatalf("status %q must bypass mv_logs_hourly", st)
		}
		if canUseMatViewFilters(SearchFilters{Status: []string{"success", st}}) {
			t.Fatalf("mixed status [success %q] must bypass mv_logs_hourly", st)
		}
	}
}

func TestSQLiteMultiValueDimensionFilters(t *testing.T) {
	ctx := context.Background()
	dbPath := filepath.Join(t.TempDir(), "multivalue.db")
	store, err := NewLogStore(ctx, &Config{
		Enabled:       true,
		Type:          LogStoreTypeSQLite,
		RetentionDays: 30,
		Config:        &SQLiteConfig{Path: dbPath},
	}, logstoreTestLogger{})
	if err != nil {
		t.Fatalf("NewLogStore: %v", err)
	}
	defer store.Close(ctx)

	now := time.Now().UTC()
	promptID := "prompt-uuid-1"
	promptName := "support-prompt"
	promptVer := "2"
	skillID := "skill-uuid-1"
	skillName := "my-skill"
	stopReason := "stop"
	entry := &Log{
		ID:                    "log-mv-1",
		Timestamp:             now,
		Object:                "chat.completion",
		Provider:              "openai",
		Model:                 "gpt-4o",
		Status:                "success",
		StopReason:            &stopReason,
		SelectedPromptID:      &promptID,
		SelectedPromptName:    &promptName,
		SelectedPromptVersion: &promptVer,
		SkillID:               &skillID,
		SkillName:             &skillName,
		TeamIDsParsed:         []string{"team-primary", "team-secondary"},
		CustomerIDsParsed:     []string{"cust-a", "cust-b"},
		BusinessUnitIDsParsed: []string{"bu-x", "bu-y"},
	}
	if err := store.Create(ctx, entry); err != nil {
		t.Fatalf("Create log: %v", err)
	}

	resTeam, err := store.SearchLogs(ctx, SearchFilters{TeamIDs: []string{"team-secondary"}}, PaginationOptions{Limit: 10})
	if err != nil || len(resTeam.Logs) != 1 {
		t.Fatalf("TeamIDs JSON array match failed: err=%v len=%d", err, len(resTeam.Logs))
	}
	got := resTeam.Logs[0]
	if got.SelectedPromptID == nil || *got.SelectedPromptID != promptID ||
		got.SelectedPromptName == nil || *got.SelectedPromptName != promptName ||
		got.SelectedPromptVersion == nil || *got.SelectedPromptVersion != promptVer ||
		got.SkillID == nil || *got.SkillID != skillID ||
		got.SkillName == nil || *got.SkillName != skillName ||
		got.StopReason == nil || *got.StopReason != stopReason {
		t.Fatalf("SearchLogs listSelectColumns dropped prompt/skill/stop_reason attribution: %+v", got)
	}
	resCust, err := store.SearchLogs(ctx, SearchFilters{CustomerIDs: []string{"cust-b"}}, PaginationOptions{Limit: 10})
	if err != nil || len(resCust.Logs) != 1 {
		t.Fatalf("CustomerIDs JSON array match failed: err=%v len=%d", err, len(resCust.Logs))
	}
	resBU, err := store.SearchLogs(ctx, SearchFilters{BusinessUnitIDs: []string{"bu-y"}}, PaginationOptions{Limit: 10})
	if err != nil || len(resBU.Logs) != 1 {
		t.Fatalf("BusinessUnitIDs JSON array match failed: err=%v len=%d", err, len(resBU.Logs))
	}
}
