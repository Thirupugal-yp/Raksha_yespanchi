package handlers

import (
	"testing"
)

func TestStoreBrowserAIAttachmentKeepsRealJSONFiles(t *testing.T) {
	t.Setenv("APP_DIR", t.TempDir())
	data := []byte("{\n  \"$schema\": \"http://json-schema.org/draft-07/schema#\",\n  \"type\": \"object\"\n}\n")
	stored, ctype, err := storeBrowserAIAttachment("log-json-1", "config.schema.json", data, "application/json")
	if err != nil || stored == "" {
		t.Fatalf("real .json upload rejected: stored=%q err=%v", stored, err)
	}
	if ctype != "application/json" {
		t.Fatalf("content type = %q, want application/json", ctype)
	}
}

func TestStoreBrowserAIAttachmentStillRejectsJSONMetadata(t *testing.T) {
	t.Setenv("APP_DIR", t.TempDir())
	meta := []byte(`{"file_uuid":"abc","file_name":"report.pdf","size_bytes":1234}`)
	if _, _, err := storeBrowserAIAttachment("log-json-2", "report.pdf", meta, ""); err == nil {
		t.Fatal("upload-API JSON metadata stored as a file")
	}
}
