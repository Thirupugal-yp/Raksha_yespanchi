package logstore

import (
	"context"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestCompleteLogFileText(t *testing.T) {
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "text.db")), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()
	log := func(partial bool) string {
		t.Helper()
		row, _, err := m.InterceptPrompt(ctx, "Claude", "scan.pdf -- "+time.Now().String(), "127.0.0.1", map[string]any{
			"file_name": "scan.pdf", "upload_scan": true, "domain": "claude.ai", "agent_id": "a1",
			"extracted_text": "first page", "file_text_partial": partial, "send_id": time.Now().String(),
		})
		if err != nil {
			t.Fatal(err)
		}
		return row.ID
	}
	text := func(id string) string {
		t.Helper()
		row, err := m.GetLogByID(ctx, id)
		if err != nil {
			t.Fatal(err)
		}
		return row.Metadata
	}

	id := log(true)
	if ok, err := m.CompleteLogFileText(ctx, id, "other-agent", "x"); ok || err != nil {
		t.Fatalf("another agent changed the row: %v %v", ok, err)
	}
	if ok, err := m.CompleteLogFileText(ctx, id, "a1", "first page and the last page"); !ok || err != nil {
		t.Fatalf("not completed: %v %v", ok, err)
	}
	if got := text(id); !strings.Contains(got, "the last page") || strings.Contains(got, "file_text_partial") {
		t.Fatalf("wrong metadata: %s", got)
	}
	if ok, _ := m.CompleteLogFileText(ctx, id, "a1", "again"); ok {
		t.Fatal("a complete row must not change")
	}

	id = log(true)
	if _, err := m.PurgeFileTextBefore(ctx, time.Now().Add(time.Hour)); err != nil {
		t.Fatal(err)
	}
	if ok, _ := m.CompleteLogFileText(ctx, id, "a1", "late secret"); ok || strings.Contains(text(id), "late secret") {
		t.Fatal("text of an expired file came back")
	}
}

func TestMergeLogMetadataJSON_PromptOptimized(t *testing.T) {
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "meta.db")), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()
	row, _, err := m.InterceptPrompt(ctx, "ChatGPT", "line one\nline two", "127.0.0.1", map[string]any{
		"domain": "chatgpt.com", "send_id": "opt-meta-1",
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := m.MergeLogMetadataJSON(ctx, row.ID, map[string]any{
		"prompt_optimized":  true,
		"optimized_forward": "short version",
	}); err != nil {
		t.Fatal(err)
	}
	got, err := m.GetLogByID(ctx, row.ID)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(got.Metadata, `"prompt_optimized":true`) && !strings.Contains(got.Metadata, `"prompt_optimized": true`) {
		t.Fatalf("missing prompt_optimized in metadata: %s", got.Metadata)
	}
	if !strings.Contains(got.Metadata, "short version") {
		t.Fatalf("missing optimized_forward in metadata: %s", got.Metadata)
	}
}
