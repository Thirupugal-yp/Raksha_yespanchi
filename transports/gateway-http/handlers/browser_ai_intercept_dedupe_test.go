package handlers

import (
	"testing"
	"time"
)

func TestSamePromptNewSendIsNotCollapsed(t *testing.T) {
	promptDedupeLock.Lock()
	promptDedupeMap = make(map[string]promptDedupeCacheEntry)
	promptDedupeLock.Unlock()

	keys1 := promptLogKeys("agent-1", "10.0.0.1", "ChatGPT", "hello again", "eval-send-1")
	savePromptDedupeSend(keys1, []byte(`{"allowed":true}`), "eval-send-1")

	if _, hit := collapseIncomingPrompt(keys1, "eval-send-1"); !hit {
		t.Fatal("same eval_id must collapse the same send")
	}

	keys2 := promptLogKeys("agent-1", "10.0.0.1", "ChatGPT", "hello again", "eval-send-2")
	if _, hit := collapseIncomingPrompt(keys2, "eval-send-2"); hit {
		t.Fatal("same prompt with a new eval_id is a new Send and must be logged")
	}
}

func TestProxyThenExtensionSameSendCollapses(t *testing.T) {
	promptDedupeLock.Lock()
	promptDedupeMap = make(map[string]promptDedupeCacheEntry)
	promptDedupeLock.Unlock()

	proxyKeys := promptLogKeys("agent-1", "10.0.0.1", "Claude", "repeat me", "")
	savePromptDedupeSend(proxyKeys, []byte(`{"allowed":true}`), "")

	extKeys := promptLogKeys("agent-1", "10.0.0.1", "Claude", "repeat me", "eval-a")
	if _, hit := collapseIncomingPrompt(extKeys, "eval-a"); !hit {
		t.Fatal("extension row of the same send must reuse the proxy row")
	}
	rememberPromptSendID(extKeys, "eval-a")

	nextKeys := promptLogKeys("agent-1", "10.0.0.1", "Claude", "repeat me", "eval-b")
	if _, hit := collapseIncomingPrompt(nextKeys, "eval-b"); hit {
		t.Fatal("second Send after the first send_id was recorded must create a new row")
	}
}

func TestProxyOnlyRepeatAfterRetryWindowLogsAgain(t *testing.T) {
	promptDedupeLock.Lock()
	promptDedupeMap = make(map[string]promptDedupeCacheEntry)
	promptDedupeLock.Unlock()

	keys := promptLogKeys("agent-1", "10.0.0.1", "Gemini", "same text", "")
	savePromptDedupeSend(keys, []byte(`{"allowed":true}`), "")
	if _, hit := collapseIncomingPrompt(keys, ""); !hit {
		t.Fatal("same-instant proxy retry must collapse")
	}

	promptDedupeLock.Lock()
	for _, k := range keys {
		entry := promptDedupeMap[k]
		entry.timestamp = time.Now().Add(-600 * time.Millisecond)
		promptDedupeMap[k] = entry
	}
	promptDedupeLock.Unlock()

	if _, hit := collapseIncomingPrompt(keys, ""); hit {
		t.Fatal("proxy-only second Send after the retry window must log again")
	}
}
