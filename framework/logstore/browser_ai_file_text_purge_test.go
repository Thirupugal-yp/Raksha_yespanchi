package logstore

import (
	"context"
	"fmt"
	"strings"
	"testing"
	"time"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestPurgeFileTextBefore(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file:filetext?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	if err := db.AutoMigrate(&BrowserAILog{}); err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	start := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	cutoff := start.Add(48 * time.Hour)
	const meta = `{"extracted_text":"SECRET","upload_images":["SECRET"],"files":[{"name":"a.txt","text":"SECRET","base64":"SECRET"}],"file_name":"a.txt","n":12345678901234567890}`

	add := func(id, name, metadata string, at time.Time) {
		t.Helper()
		row := BrowserAILog{ID: id, AttachmentName: name, Metadata: metadata, Timestamp: at, CreatedAt: at,
			UserPromptFull: "a.txt -- summarise", Action: "Blocked", RuleTriggered: "Pin"}
		if err := db.Create(&row).Error; err != nil {
			t.Fatal(err)
		}
	}
	for i := 0; i < fileTextPurgeBatch+5; i++ { // more than one batch
		add(fmt.Sprintf("expired-%03d", i), "a.txt", meta, start.Add(time.Hour))
	}
	add("fresh", "a.txt", meta, cutoff.Add(time.Minute))
	add("expired-old", "a.txt", meta, start.AddDate(-1, 0, 0))
	add("no-file", "", meta, start.Add(time.Hour))
	add("broken", "a.txt", `{"extracted_text":"cut off`, start.Add(time.Hour))

	n, err := m.PurgeFileTextBefore(context.Background(), cutoff)
	if err != nil || n != fileTextPurgeBatch+6 {
		t.Fatalf("cleaned %d rows, err=%v", n, err)
	}
	var rows []BrowserAILog
	if err := db.Find(&rows).Error; err != nil {
		t.Fatal(err)
	}
	if len(rows) != fileTextPurgeBatch+9 {
		t.Fatalf("log rows must stay, got %d", len(rows))
	}
	for _, r := range rows {
		if !strings.HasPrefix(r.ID, "expired-") {
			if strings.Contains(r.Metadata, "file_content_expired") {
				t.Errorf("%s must not be touched", r.ID)
			}
			continue
		}
		if strings.Contains(r.Metadata, "SECRET") {
			t.Fatalf("%s still has file text: %s", r.ID, r.Metadata)
		}
		if !strings.Contains(r.Metadata, "12345678901234567890") || !strings.Contains(r.Metadata, `"name":"a.txt"`) ||
			r.AttachmentName != "a.txt" || r.UserPromptFull != "a.txt -- summarise" || r.RuleTriggered != "Pin" {
			t.Fatalf("%s lost log details: %+v", r.ID, r)
		}
	}
	if n, err = m.PurgeFileTextBefore(context.Background(), cutoff); err != nil || n != 0 {
		t.Fatalf("second run cleaned %d rows, err=%v", n, err)
	}
}
