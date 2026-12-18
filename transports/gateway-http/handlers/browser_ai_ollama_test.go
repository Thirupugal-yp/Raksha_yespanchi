package handlers

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/logstore"
)

func TestOllamaConfigFromEnv(t *testing.T) {
	t.Setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11435")
	t.Setenv("OLLAMA_TEXT_MODEL", "custom-text:latest")
	t.Setenv("OLLAMA_IMAGE_MODEL", "custom-vision:latest")

	baseURL, textModel, imageModel, isConfigured := GetOllamaConfig()
	if !isConfigured {
		t.Fatal("expected isConfigured to be true when OLLAMA_BASE_URL is set")
	}
	if baseURL != "http://127.0.0.1:11435" {
		t.Fatalf("expected baseURL http://127.0.0.1:11435, got %q", baseURL)
	}
	if textModel != "custom-text:latest" {
		t.Fatalf("expected textModel from env, got %q", textModel)
	}
	if imageModel != "custom-vision:latest" {
		t.Fatalf("expected imageModel from env, got %q", imageModel)
	}
}

func TestOllamaConfigUnconfiguredWithoutEnvURL(t *testing.T) {
	t.Setenv("OLLAMA_BASE_URL", "")
	t.Setenv("OLLAMA_TEXT_MODEL", "")
	t.Setenv("OLLAMA_IMAGE_MODEL", "")
	_, _, _, isConfigured := GetOllamaConfig()
	if isConfigured {
		t.Fatal("empty OLLAMA_BASE_URL must report not configured")
	}
}

// fakeOllama answers every chat call with the given text and records what it was asked.
func fakeOllama(t *testing.T, answer string, status int) *[]string {
	t.Helper()
	var asked []string
	var mu sync.Mutex
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		mu.Lock()
		asked = append(asked, string(body))
		mu.Unlock()
		w.WriteHeader(status)
		_ = json.NewEncoder(w).Encode(map[string]any{"message": map[string]string{"content": answer}})
	}))
	t.Cleanup(srv.Close)
	t.Setenv("OLLAMA_BASE_URL", srv.URL)
	t.Setenv("OLLAMA_TEXT_MODEL", "llama3.1:latest")
	t.Setenv("OLLAMA_IMAGE_MODEL", "llava:latest")
	ollamaRestMu.Lock()
	ollamaRestUntil = map[string]time.Time{}
	ollamaRestMu.Unlock()
	return &asked
}

func testRules() []logstore.BrowserGuardRule {
	return []logstore.BrowserGuardRule{
		{Name: "Pin", Description: "Indian postal PIN code", Action: "BLOCK", Pattern: `(?:^|\D)[1-9]\d{5}(?:\D|$)`, WarningMessage: "pin not allowed"},
		{Name: "Mobile number", Action: "REDACT", Pattern: `(?:^|\D)[6-9]\d{9}(?:\D|$)`, WarningMessage: "mobile not allowed"},
	}
}

var ollamaOn = &logstore.BrowserControlSettings{EnableOllamaInspection: true}

func TestOllamaChecksOnlyTheGuardRules(t *testing.T) {
	asked := fakeOllama(t, `{"matches":[{"rule":1,"text":"six zero zero zero four two"},{"rule":2,"text":"98765 43210"}]}`, 200)
	v := (&BrowserAIHandler{}).EvaluatePromptWithOllama("send to six zero zero zero four two, call 98765 43210", "", nil, testRules(), ollamaOn)
	if !v.Evaluated || v.Rule == nil || v.Rule.Name != "Pin" {
		t.Fatalf("strictest rule must win: %+v", v)
	}
	if strings.Contains(v.Masked, "zero") || strings.Contains(v.Masked, "43210") || !strings.HasPrefix(v.Masked, "send to XXX XXXX") {
		t.Fatalf("values must be hidden: %q", v.Masked)
	}
	for _, want := range []string{"1. Pin: Indian postal PIN code", "2. Mobile number: mobile not allowed"} {
		if !strings.Contains((*asked)[0], want) {
			t.Fatalf("rule %q not sent: %s", want, (*asked)[0])
		}
	}
	for _, builtin := range []string{"Aadhaar", "password", "credit", "Trade secret"} {
		if strings.Contains((*asked)[0], builtin) {
			t.Fatalf("a built-in policy (%s) is sent beside the admin's rules", builtin)
		}
	}
}

func TestOllamaMadeUpHitsAreDropped(t *testing.T) {
	fakeOllama(t, `{"matches":[{"rule":2,"text":"48213377"},{"rule":1,"text":"600042"},{"rule":9,"text":"order"}]}`, 200)
	v := (&BrowserAIHandler{}).EvaluatePromptWithOllama("order 48213377 shipped", "", nil, testRules(), ollamaOn)
	if !v.Evaluated || v.Rule != nil || v.Masked != "order 48213377 shipped" {
		t.Fatalf("got %+v", v)
	}
}

func TestOllamaDownLeavesRegexDecision(t *testing.T) {
	t.Setenv("OLLAMA_TEXT_MODEL", "llama3.1:latest")
	fakeOllama(t, "", 500)
	h := &BrowserAIHandler{}
	for i := 0; i < 3; i++ {
		if v := h.EvaluatePromptWithOllama("hello there", "", nil, testRules(), ollamaOn); v.Evaluated || v.Rule != nil {
			t.Fatalf("a server that is down must not decide: %+v", v)
		}
	}
	if !ollamaResting("llama3.1:latest") {
		t.Fatal("a server that is down must not delay every Send")
	}
}

func TestOllamaImageUsesVisionModelAndRules(t *testing.T) {
	asked := fakeOllama(t, `{"matches":[{"rule":1,"text":"600042"}]}`, 200)
	v := (&BrowserAIHandler{}).EvaluatePromptWithOllama("", "", []string{"data:image/png;base64,QUJD"}, testRules(), ollamaOn)
	if v.Rule == nil || v.Rule.Name != "Pin" || !strings.Contains((*asked)[0], "llava") || !strings.Contains((*asked)[0], `"images":["QUJD"]`) {
		t.Fatalf("got %+v asked %s", v, *asked)
	}
}

func TestOllamaWithoutEnvIsUnused(t *testing.T) {
	asked := fakeOllama(t, `{"matches":[{"rule":1,"text":"600042"}]}`, 200)
	t.Setenv("OLLAMA_TEXT_MODEL", "")
	if v := (&BrowserAIHandler{}).EvaluatePromptWithOllama("600042", "", nil, testRules(), ollamaOn); v.Evaluated || len(*asked) != 0 {
		t.Fatal("no model in .env: nothing may be assumed")
	}
}

func TestOllamaClearsKeepsRegexWhenMatchIsUnread(t *testing.T) {
	// Ollama only saw the front of a long file (empty matches); PIN lives past the budget.
	fakeOllama(t, `{"matches":[]}`, 200)
	t.Setenv("OLLAMA_MAX_TEXT_CHARS", "20")
	front := strings.Repeat("a", 20)
	pinTail := " pin 613002 end"
	v := (&BrowserAIHandler{}).EvaluatePromptWithOllama(front+pinTail, "", nil, testRules(), ollamaOn)
	if !v.Evaluated || v.Whole || v.Rule != nil {
		t.Fatalf("partial clear setup failed: %+v Whole=%v ReadLen=%d", v, v.Whole, len([]rune(v.Read)))
	}
	if v.Clears("Pin", testRules()) {
		t.Fatal("Ollama must not clear a PIN it never read — regex decision stands")
	}
}

func TestOllamaMaxTextZeroReadsWholeFile(t *testing.T) {
	fakeOllama(t, `{"matches":[]}`, 200)
	t.Setenv("OLLAMA_MAX_TEXT_CHARS", "0")
	body := strings.Repeat("safe text ", 500) // well past the old 12k soft default
	v := (&BrowserAIHandler{}).EvaluatePromptWithOllama(body, "", nil, testRules(), ollamaOn)
	if !v.Evaluated || !v.Whole {
		t.Fatalf("budget 0 must read every character: Evaluated=%v Whole=%v read=%d want=%d",
			v.Evaluated, v.Whole, len([]rune(strings.ReplaceAll(v.Read, "\n", ""))), len([]rune(body)))
	}
}

func TestTimeoutForTextChunkScalesAndCaps(t *testing.T) {
	t.Setenv("OLLAMA_TEXT_TIMEOUT_SECONDS", "180")
	t.Setenv("OLLAMA_TEXT_TIMEOUT_MAX_SECONDS", "600")
	small := timeoutForTextChunk(100)
	if small < 180*time.Second || small > 181*time.Second {
		t.Fatalf("small chunk: got %v want ~180s", small)
	}
	big := timeoutForTextChunk(50_000) // +100s → 280s
	if big < 280*time.Second || big > 281*time.Second {
		t.Fatalf("large chunk: got %v want ~280s", big)
	}
	capped := timeoutForTextChunk(1_000_000) // would be huge → max 600s
	if capped != 600*time.Second {
		t.Fatalf("cap: got %v want 600s", capped)
	}
}

func TestOllamaTimeoutDoesNotRestFiveMinutes(t *testing.T) {
	t.Setenv("OLLAMA_TEXT_MODEL", "llama3.1:latest")
	ollamaRestMu.Lock()
	ollamaRestUntil = map[string]time.Time{}
	ollamaRestMu.Unlock()
	ollamaHandleCallError("text check", "http://127.0.0.1:9", "llama3.1:latest", fmt.Errorf("ollama connection failed: i/o timeout"))
	if ollamaResting("llama3.1:latest") {
		t.Fatal("a slow timeout must not rest the model for 5 minutes")
	}
	ollamaHandleCallError("text check", "http://127.0.0.1:9", "llama3.1:latest", fmt.Errorf("ollama connection failed: connection refused"))
	if !ollamaResting("llama3.1:latest") {
		t.Fatal("unreachable server must still rest so every Send is not delayed")
	}
}

func TestOllamaOffOrNoRulesAsksNothing(t *testing.T) {
	asked := fakeOllama(t, `{"matches":[]}`, 200)
	h := &BrowserAIHandler{}
	h.EvaluatePromptWithOllama("600042", "", nil, testRules(), &logstore.BrowserControlSettings{})
	h.EvaluatePromptWithOllama("600042", "", nil, nil, ollamaOn)
	if len(*asked) != 0 {
		t.Fatal("Ollama must stay unused")
	}
}

func TestOllamaLiveRegexGeneration(t *testing.T) {
	baseURL, textModel, _, isConfigured := GetOllamaConfig()
	if !isConfigured || baseURL == "" {
		t.Skip("Ollama server not configured")
	}

	sysPrompt := `You convert a SECURITY_POLICY into ONE Go RE2 regular expression.
Return ONLY this JSON (no markdown):
{"pattern":"<regex>","focus":"<short>","notes":"<short>"}`

	userMsg := "SECURITY_POLICY: block 10-digit Indian mobile numbers\n\nJSON only. pattern = valid RE2 derived from this policy."

	resp, err := CallOllamaChatAPI(baseURL, textModel, sysPrompt, userMsg, 75*time.Second)
	if err != nil {
		t.Logf("Live Ollama inference warning: %v", err)
		return
	}
	if resp == "" {
		t.Fatal("expected non-empty response from Ollama")
	}
	t.Logf("Live Ollama generated: %s", resp)
}

func TestPromptOptimizationOwnSwitch(t *testing.T) {
	long := strings.Repeat("Please could you kindly help me to write a short summary of our weekly meeting notes. ", 6) + "Order 4521 is due."
	short := "Summarize the weekly meeting notes. Order 4521 is due."
	rules := testRules()

	fakeOllama(t, short, 200)
	if out, ok := OptimizePromptWithOllama(long, rules, &logstore.BrowserControlSettings{EnablePromptOptimization: true}); !ok || out != short {
		t.Fatalf("switch ON, Ollama inspection OFF: must still shorten, got ok=%v %q", ok, out)
	}
	if _, ok := OptimizePromptWithOllama(long, rules, &logstore.BrowserControlSettings{EnableOllamaInspection: true}); ok {
		t.Fatal("switch OFF: prompt must go as written")
	}
	if _, ok := OptimizePromptWithOllama("hi there", rules, &logstore.BrowserControlSettings{EnablePromptOptimization: true}); ok {
		t.Fatal("a short prompt is left alone")
	}
	on := &logstore.BrowserControlSettings{EnablePromptOptimization: true}
	for name, answer := range map[string]string{
		"a number the prompt does not hold": "Summarize notes. Order 9999 is due.",
		"a value a Guard Rule stops":        "Summarize notes for pin 600042.",
		"not shorter":                       long + " extra",
	} {
		fakeOllama(t, answer, 200)
		if out, ok := OptimizePromptWithOllama(long, rules, on); ok || out != strings.TrimSpace(long) {
			t.Fatalf("%s: original must go, got %q", name, out)
		}
	}
	fakeOllama(t, "", 500)
	if out, ok := OptimizePromptWithOllama(long, rules, on); ok || out != strings.TrimSpace(long) {
		t.Fatal("server down: original must go")
	}
}
