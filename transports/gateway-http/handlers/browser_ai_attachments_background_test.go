package handlers

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestSaveAttachmentBlobFromDisk(t *testing.T) {
	old := browserAIBlobRetryDelay
	browserAIBlobRetryDelay = time.Millisecond
	t.Cleanup(func() { browserAIBlobRetryDelay = old })

	path := filepath.Join(t.TempDir(), "id_folder.zip")
	if err := os.WriteFile(path, []byte("PK\x03\x04 body"), 0o600); err != nil {
		t.Fatal(err)
	}

	calls := 0
	saveAttachmentBlobFromDisk(func(_ context.Context, name, ctype string, data []byte) error {
		calls++
		if name != "id_folder.zip" || ctype != "application/zip" || string(data) != "PK\x03\x04 body" {
			t.Errorf("wrong copy: %q %q %q", name, ctype, data)
		}
		if calls == 1 {
			return errors.New("connection reset")
		}
		return nil
	}, path, "id_folder.zip", "application/zip")
	if calls != 2 {
		t.Fatalf("expected one retry, got %d calls", calls)
	}

	saveAttachmentBlobFromDisk(func(context.Context, string, string, []byte) error {
		t.Error("a purged file must not be saved")
		return nil
	}, path+".gone", "x", "")
	if len(browserAIBlobSaveSlots) != 0 {
		t.Fatal("save slot was not released")
	}
}
