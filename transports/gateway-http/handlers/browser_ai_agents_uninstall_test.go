package handlers

import (
	"context"
	"testing"
)

func TestUninstallClearFailuresClearsMemoryWithoutRecursion(t *testing.T) {
	ip := "203.0.113.50"
	uninstallAttemptsMu.Lock()
	delete(uninstallAttempts, ip)
	uninstallAttemptsMu.Unlock()

	h := &BrowserAIHandler{} // no DB — memory fallback path only
	n := h.uninstallRecordFailure(context.Background(), ip)
	if n < 1 {
		t.Fatalf("expected failure count >= 1, got %d", n)
	}
	uninstallAttemptsMu.Lock()
	_, exists := uninstallAttempts[ip]
	uninstallAttemptsMu.Unlock()
	if !exists {
		t.Fatal("expected in-memory uninstall attempt after RecordFailure")
	}

	// Must return (not stack-overflow) and delete the IP from memory.
	h.uninstallClearFailures(context.Background(), ip)

	uninstallAttemptsMu.Lock()
	_, exists = uninstallAttempts[ip]
	uninstallAttemptsMu.Unlock()
	if exists {
		t.Fatal("expected uninstallAttempts entry cleared after uninstallClearFailures")
	}
}
