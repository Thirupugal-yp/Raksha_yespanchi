package logstore

import (
	"bytes"
	"context"
	"errors"
	"testing"
	"time"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestBrowserAIAttachmentBlobRoundTripAndPurge(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file:attblob?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()

	data := bytes.Repeat([]byte{0, 1, 2, 255, 254}, 400_000) // ~2 MB binary, includes NUL bytes
	if err := m.SaveAttachmentBlob(ctx, "log1_report.pdf", "application/pdf", data); err != nil {
		t.Fatal(err)
	}
	// Overwrite must replace, not duplicate.
	if err := m.SaveAttachmentBlob(ctx, "log1_report.pdf", "application/pdf", data); err != nil {
		t.Fatal(err)
	}
	got, ctype, created, err := m.GetAttachmentBlob(ctx, "log1_report.pdf")
	if err != nil || ctype != "application/pdf" || !bytes.Equal(got, data) || created.IsZero() {
		t.Fatalf("round trip mismatch: err=%v ctype=%q len=%d", err, ctype, len(got))
	}
	if _, _, _, err := m.GetAttachmentBlob(ctx, "missing"); !errors.Is(err, ErrAttachmentBlobNotFound) {
		t.Fatalf("want ErrAttachmentBlobNotFound, got %v", err)
	}
	names, err := m.PurgeAttachmentBlobsBefore(ctx, time.Now().Add(time.Hour))
	if err != nil || len(names) != 1 || names[0] != "log1_report.pdf" {
		t.Fatalf("purge: names=%v err=%v", names, err)
	}
	if _, _, _, err := m.GetAttachmentBlob(ctx, "log1_report.pdf"); !errors.Is(err, ErrAttachmentBlobNotFound) {
		t.Fatalf("blob should be gone after purge, got %v", err)
	}
}
