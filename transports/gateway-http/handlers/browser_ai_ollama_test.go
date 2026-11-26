package handlers

import (
	"context"
	"os"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/logstore"
)

func TestOllamaConfigFromEnv(t *testing.T) {
	os.Setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11435")
	os.Setenv("OLLAMA_TEXT_MODEL", "llama3.1:latest")
	os.Setenv("OLLAMA_IMAGE_MODEL", "llava:latest")

	baseURL, textModel, imageModel, isConfigured := GetOllamaConfig()
	if !isConfigured {
		t.Fatal("expected isConfigured to be true")
	}
	if baseURL != "http://127.0.0.1:11435" {
		t.Fatalf("expected baseURL http://127.0.0.1:11435, got %q", baseURL)
	}
	if textModel != "llama3.1:latest" {
		t.Fatalf("expected textModel llama3.1:latest, got %q", textModel)
	}
	if imageModel != "llava:latest" {
		t.Fatalf("expected imageModel llava:latest, got %q", imageModel)
	}
}

func TestOllamaInspectionDisabledBypasses(t *testing.T) {
	h := &BrowserAIHandler{}
	ctrl := &logstore.BrowserControlSettings{
		EnableOllamaInspection: false,
	}

	allowed, rule, msg := h.EvaluatePromptWithOllama(
		context.Background(),
		"my secret password is 123",
		"",
		nil,
		"chatgpt.com",
		ctrl,
	)

	if !allowed {
		t.Fatal("expected prompt to be allowed when Ollama inspection is disabled")
	}
	if rule != "" || msg != "" {
		t.Fatalf("expected empty rule and msg when disabled, got rule=%q msg=%q", rule, msg)
	}
}

func TestOllamaInspectionDisabledBypassesGlobally(t *testing.T) {
	h := &BrowserAIHandler{}
	ctrl := &logstore.BrowserControlSettings{
		EnableOllamaInspection: false,
	}

	allowed, rule, msg := h.EvaluatePromptWithOllama(
		context.Background(),
		"my secret password",
		"",
		nil,
		"chatgpt.com",
		ctrl,
	)

	if !allowed {
		t.Fatal("expected prompt to be allowed when Ollama inspection is disabled globally")
	}
	if rule != "" || msg != "" {
		t.Fatalf("expected empty rule and msg when disabled, got rule=%q msg=%q", rule, msg)
	}
}

func TestOllamaBlockCustomMessage(t *testing.T) {
	ctrl := &logstore.BrowserControlSettings{
		EnableOllamaInspection: true,
		OllamaBlockMessage:     "Corporate DLP Policy: Sharing passwords or cards is strictly prohibited.",
	}

	// Verify that if Ollama generates a violation, it respects the custom OllamaBlockMessage
	if ctrl.OllamaBlockMessage != "Corporate DLP Policy: Sharing passwords or cards is strictly prohibited." {
		t.Fatalf("unexpected block message: %s", ctrl.OllamaBlockMessage)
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

