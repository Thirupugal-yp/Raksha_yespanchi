package logstore

import (
	"context"
	"fmt"
	"path/filepath"
	"testing"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

// Every uploaded file is one Prompt Log row: names that contain each other, equal names and
// re-posts must not change the count.
func TestInterceptPromptKeepsOneRowPerUploadedFile(t *testing.T) {
	ctx := context.Background()
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "files.db")), &gorm.Config{})
	if err != nil {
		t.Skipf("sqlite unavailable: %v", err)
	}
	m := NewBrowserAIManager(db)
	if err := m.AutoMigrate(ctx); err != nil {
		t.Fatalf("migrate: %v", err)
	}
	post := func(source, name, rowID string, i, n int) {
		t.Helper()
		meta := map[string]any{"domain": "claude.ai", "upload_scan": true, "file_name": name, "source": source, "agent_hostname": "mac-1"}
		if rowID != "" {
			meta["file_row_id"] = rowID
		}
		prompt := fmt.Sprintf("read these (%s(%d/%d))", name, i, n)
		if _, _, err := m.InterceptPrompt(ctx, "Claude", prompt, "127.0.0.1", meta); err != nil {
			t.Fatal(err)
		}
	}
	id := func(batch, i int) string { return fmt.Sprintf("%08x%08x", batch, i) }
	want := func(title string, n int64) {
		t.Helper()
		var got int64
		db.Model(&BrowserAILog{}).Count(&got)
		if got != n {
			t.Fatalf("%s: want %d rows, got %d", title, n, got)
		}
		db.Where("1 = 1").Delete(&BrowserAILog{})
		m = NewBrowserAIManager(db) // recent rows are also kept in memory
	}

	for batch, withID := range []bool{true, false} { // false = Guards already installed
		rowID := func(i int) string {
			if !withID {
				return ""
			}
			return id(batch+1, i)
		}
		names := []string{"111.png", "11.png", "1.png", "a_b.png", "axb.png", "b.png"}
		for i, n := range names {
			post("proxy", n, rowID(i), i+1, len(names))
		}
		want(fmt.Sprintf("names inside names (id=%v)", withID), int64(len(names)))

		for i := 0; i < 60; i++ {
			post("proxy", "image.png", rowID(100+i), i+1, 60)
		}
		want(fmt.Sprintf("60 files with one name (id=%v)", withID), 60)
	}

	for i := 0; i < 3; i++ {
		post("proxy", "image.png", id(9, i), i+1, 3)
	}
	for i := 0; i < 3; i++ {
		post("proxy", "image.png", id(9, i), i+1, 3)
	}
	want("the same rows posted again", 3)

	for i := 0; i < 3; i++ {
		post("extension", "image.png", "", i+1, 3)
	}
	for i := 0; i < 3; i++ {
		post("proxy", "image.png", id(10, i), i+1, 3)
	}
	want("extension and Guard report the same 3 files", 3)

	// The same name, caption and position again in the next Send: other content, so another file.
	for send := 0; send < 4; send++ {
		post("proxy", "report.pdf", id(20+send, 0), 1, 1)
	}
	want("same file name in 4 Sends", 4)

	odd := []string{"app_name.txt", "Intel(R) Core(TM) spec.pdf", "gemini-pro notes.pdf", "screen_height.csv", "wordprocessingml.docx",
		"cursor.exe", "contrib_service.py", "upload_attachment.ts", "is_dark_mode.json", "ping", "launch.json", "analytics.js"}
	for i, n := range odd {
		post("proxy", n, id(40, i), i+1, len(odd))
	}
	want("names that look like site traffic", int64(len(odd)))
}
