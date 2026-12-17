package logstore

import (
	"context"
	"path/filepath"
	"testing"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

// The dashboard list is served from a cached first page. A file is linked to its row just after
// the row is written, so the cached page must not keep the row without its View link.
func TestLogListShowsViewLinkAfterFileIsStored(t *testing.T) {
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "view.db")), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()
	list := func() BrowserAILog {
		t.Helper()
		logs, _, err := m.GetLogs(ctx, "", "", "", "", 25, 0)
		if err != nil || len(logs) != 1 {
			t.Fatalf("logs=%d err=%v", len(logs), err)
		}
		return logs[0]
	}
	if _, _, err := m.GetLogs(ctx, "", "", "", "", 25, 0); err != nil { // dashboard already open
		t.Fatal(err)
	}
	row, _, err := m.InterceptPrompt(ctx, "Claude", "report.txt -- hello", "127.0.0.1",
		map[string]any{"file_name": "report.txt", "upload_scan": true, "domain": "claude.ai"})
	if err != nil {
		t.Fatal(err)
	}
	list()
	if err := m.UpdateLogAttachmentMeta(ctx, row.ID, "report.txt", "id_report.txt", "text/plain", 5, "attachments/id_report.txt", nil); err != nil {
		t.Fatal(err)
	}
	if got := list().AttachmentStoredName; got != "id_report.txt" {
		t.Fatalf("list still shows the row without its file: %q", got)
	}
	if err := m.ClearLogAttachmentFileByStoredName(ctx, "id_report.txt"); err != nil {
		t.Fatal(err)
	}
	if got := list().AttachmentStoredName; got != "" {
		t.Fatalf("expired file still offered for View: %q", got)
	}
}
