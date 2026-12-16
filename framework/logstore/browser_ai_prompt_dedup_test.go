package logstore

import (
	"context"
	"path/filepath"
	"testing"
	"time"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

// The browser extension (Enter/Send check) and the MitM proxy (network request) both
// report the same send a few seconds apart — that must be ONE Prompt Log row, while a
// prompt the employee really sends twice from the same writer stays two rows.
func TestInterceptPromptMergesExtensionAndProxyDuplicates(t *testing.T) {
	ctx := context.Background()
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "dedup.db")), &gorm.Config{})
	if err != nil {
		t.Skipf("sqlite unavailable: %v", err)
	}
	m := NewBrowserAIManager(db)
	if err := m.AutoMigrate(ctx); err != nil {
		t.Fatalf("migrate: %v", err)
	}
	if err := db.Create(&BrowserGuardRule{ID: "r-card", Name: "Card Number", RuleType: "regex", Severity: "CRITICAL",
		Action: "BLOCK", Pattern: `\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b`, Active: true}).Error; err != nil {
		t.Fatalf("seed rule: %v", err)
	}

	count := func(prompt string) int64 {
		var n int64
		db.Model(&BrowserAILog{}).Where("user_prompt_full = ?", prompt).Count(&n)
		return n
	}
	age := func(prompt string, d time.Duration) {
		at := time.Now().Add(-d)
		db.Model(&BrowserAILog{}).Where("user_prompt_full = ?", prompt).
			Updates(map[string]any{"created_at": at, "timestamp": at})
		m.rewindRecentPromptLogs(prompt, d)
	}
	ext := func() map[string]any {
		return map[string]any{"source": "extension", "monitor": "browser", "domain": "chat.deepseek.com"}
	}
	proxy := func() map[string]any {
		return map[string]any{"domain": "chat.deepseek.com", "method": "POST"}
	}

	// 1) extension then proxy, 4s apart → one row
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "hiii there", "127.0.0.1", ext()); err != nil {
		t.Fatal(err)
	}
	age("hiii there", 4*time.Second)
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "hiii there", "192.168.1.5", proxy()); err != nil {
		t.Fatal(err)
	}
	if got := count("hiii there"); got != 1 {
		t.Fatalf("extension+proxy duplicate: want 1 row, got %d", got)
	}

	// 2) same writer (proxy) again, 3s later → a real second send → two rows
	age("hiii there", 3*time.Second)
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "hiii there", "192.168.1.5", proxy()); err != nil {
		t.Fatal(err)
	}
	if got := count("hiii there"); got != 2 {
		t.Fatalf("same-writer repeat after 3s: want 2 rows, got %d", got)
	}

	// 3) same writer packet retry within 300ms → still merged
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "retransmit me", "192.168.1.5", proxy()); err != nil {
		t.Fatal(err)
	}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "retransmit me", "192.168.1.5", proxy()); err != nil {
		t.Fatal(err)
	}
	if got := count("retransmit me"); got != 1 {
		t.Fatalf("retransmit: want 1 row, got %d", got)
	}

	// 3a) extension eval_id and proxy send_id differ, but it is still one user Send.
	extSend := map[string]any{"source": "extension", "monitor": "browser", "domain": "chat.deepseek.com", "eval_id": "eval-one"}
	proxySend := map[string]any{"domain": "chat.deepseek.com", "method": "POST", "send_id": "px-one"}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "one send two writers", "127.0.0.1", extSend); err != nil {
		t.Fatal(err)
	}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "one send two writers", "192.168.1.5", proxySend); err != nil {
		t.Fatal(err)
	}
	if got := count("one send two writers"); got != 1 {
		t.Fatalf("extension+proxy different ids: want 1 row, got %d", got)
	}
	// Second Send of the same text must stay its own row even when the first proxy report is late.
	extSend2 := map[string]any{"source": "extension", "monitor": "browser", "domain": "chat.deepseek.com", "eval_id": "eval-two"}
	proxySend2 := map[string]any{"domain": "chat.deepseek.com", "method": "POST", "send_id": "px-two"}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "one send two writers", "127.0.0.1", extSend2); err != nil {
		t.Fatal(err)
	}
	if got := count("one send two writers"); got != 2 {
		t.Fatalf("second send before late proxy: want 2 rows, got %d", got)
	}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "one send two writers", "192.168.1.5", proxySend2); err != nil {
		t.Fatal(err)
	}
	if got := count("one send two writers"); got != 2 {
		t.Fatalf("second send proxy merge: want 2 rows, got %d", got)
	}

	// 3b) same prompt, new send id → a real second Send → two rows
	firstSend := map[string]any{"domain": "chat.deepseek.com", "method": "POST", "send_id": "send-1"}
	secondSend := map[string]any{"domain": "chat.deepseek.com", "method": "POST", "send_id": "send-2"}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "send twice", "192.168.1.5", firstSend); err != nil {
		t.Fatal(err)
	}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "send twice", "192.168.1.5", secondSend); err != nil {
		t.Fatal(err)
	}
	if got := count("send twice"); got != 2 {
		t.Fatalf("same prompt new send id: want 2 rows, got %d", got)
	}
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "send twice", "192.168.1.5", secondSend); err != nil {
		t.Fatal(err)
	}
	if got := count("send twice"); got != 2 {
		t.Fatalf("same send id retry: want 2 rows, got %d", got)
	}

	// 4) different prompt is never merged
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "something else", "127.0.0.1", ext()); err != nil {
		t.Fatal(err)
	}
	if got := count("something else"); got != 1 {
		t.Fatalf("different prompt: want 1 row, got %d", got)
	}

	// 5) merged row keeps the strongest action (extension Allowed, proxy Blocked)
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "card 4111 1111 1111 1111", "127.0.0.1", ext()); err != nil {
		t.Fatal(err)
	}
	age("card 4111 1111 1111 1111", 2*time.Second)
	if _, _, err := m.InterceptPrompt(ctx, "DeepSeek", "card 4111 1111 1111 1111", "192.168.1.5", proxy()); err != nil {
		t.Fatal(err)
	}
	var rows []BrowserAILog
	db.Where("user_prompt_full = ?", "card 4111 1111 1111 1111").Find(&rows)
	if len(rows) != 1 || rows[0].Action != "Blocked" {
		t.Fatalf("merged block row: want 1 Blocked row, got %d rows (%+v)", len(rows), rows)
	}
}

func TestPromptLogWriter(t *testing.T) {
	if promptLogWriter(map[string]any{"source": "Extension"}) != "extension" {
		t.Fatal("extension source")
	}
	if promptLogWriter(nil) != "proxy" || promptLogWriterFromJSON(`{"domain":"x"}`) != "proxy" {
		t.Fatal("proxy default")
	}
	if promptLogWriterFromJSON(`{"source":"extension"}`) != "extension" {
		t.Fatal("json extension")
	}
	if a := promptLogAge(time.Now().Add(-2 * time.Second)); a < time.Second || a > 3*time.Second {
		t.Fatalf("age: %v", a)
	}
}
