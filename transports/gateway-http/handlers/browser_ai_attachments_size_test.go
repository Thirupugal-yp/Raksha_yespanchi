package handlers

import (
	"bytes"
	"strings"
	"testing"

	"github.com/valyala/fasthttp"
)

func TestLargeAttachmentIsStoredForView(t *testing.T) {
	t.Setenv("APP_DIR", t.TempDir())
	data := append([]byte("PK\x03\x04"), bytes.Repeat([]byte{7}, 60<<20)...)
	stored, ctype, err := storeBrowserAIAttachment("log-big-1", "folder.zip", data, "application/zip")
	if err != nil || stored == "" {
		t.Fatalf("60 MiB zip must be stored for View, got %q, %v", stored, err)
	}
	if ctype != "application/zip" {
		t.Fatalf("content type = %q", ctype)
	}
}

func TestGuardUploadBodyLimitNeedsGuardKey(t *testing.T) {
	secret := strings.Repeat("s", 40)
	t.Setenv("GATEWAY_GUARD_SECRET", secret)
	const configured = 100 << 20
	limit := func(method, uri, key string) int {
		var h fasthttp.RequestHeader
		h.SetMethod(method)
		h.SetRequestURI(uri)
		if key != "" {
			h.Set(guardKeyHeader, key)
		}
		return GuardUploadBodyLimit(&h, configured)
	}
	if got := limit("POST", "/api/browser-ai/intercept-file", secret); got <= browserAIAttachmentMaxBytes {
		t.Fatalf("Guard upload limit = %d", got)
	}
	for name, got := range map[string]int{
		"no key":     limit("POST", "/api/browser-ai/intercept-file", ""),
		"wrong key":  limit("POST", "/api/browser-ai/intercept-file", strings.Repeat("x", 40)),
		"other path": limit("POST", "/api/browser-ai/rules", secret),
	} {
		if got != configured {
			t.Fatalf("%s must keep the configured limit, got %d", name, got)
		}
	}
}

func TestTextFilesStartingLikeJSONGetAView(t *testing.T) {
	t.Setenv("APP_DIR", t.TempDir())
	for name, want := range map[string]string{
		"app.log": "text/plain", "data.json": "application/json", "rows.jsonl": "application/json", "notes.txt": "text/plain",
	} {
		stored, ctype, err := storeBrowserAIAttachment("log-text-"+name, name, []byte("[INFO] service started\n[INFO] ready\n"), "")
		if err != nil || stored == "" || ctype != want {
			t.Fatalf("%s: stored=%q type=%q err=%v", name, stored, ctype, err)
		}
	}
}

func TestZipWithStoredPDFStaysAZip(t *testing.T) {
	zip := []byte("PK\x03\x04 report.pdf %PDF-1.4 body %%EOF central directory")
	if got := extractAttachmentPayload(zip); !bytes.Equal(got, zip) {
		t.Fatalf("zip was cut down to %q", got)
	}
}
