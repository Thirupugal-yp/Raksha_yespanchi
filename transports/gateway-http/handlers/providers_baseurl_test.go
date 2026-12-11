package handlers

import (
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestNormalizeProviderBaseURLByFormat(t *testing.T) {
	tests := []struct {
		format string
		in     string
		want   string
	}{
		{"openai", "https://llm.chutes.ai/v1", "https://llm.chutes.ai"},
		{"anthropic", "api.anthropic.com/v1/messages", "https://api.anthropic.com"},
		{"gemini", "generativelanguage.googleapis.com", "https://generativelanguage.googleapis.com/v1beta"},
		{"gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "https://generativelanguage.googleapis.com/v1beta"},
		{"cohere", "https://api.cohere.com/v2", "https://api.cohere.com"},
		{"bedrock", "bedrock-runtime.us-east-1.amazonaws.com/", "https://bedrock-runtime.us-east-1.amazonaws.com"},
		{"fireworks", "https://api.fireworks.ai/inference/v1", "https://api.fireworks.ai/inference"},
		{"huggingface", "https://router.huggingface.co/v1", "https://router.huggingface.co"},
		{"replicate", "https://api.replicate.com/v1", "https://api.replicate.com"},
	}
	for _, tt := range tests {
		custom := &schemas.CustomProviderConfig{BaseProviderType: schemas.ModelProvider(tt.format)}
		if got := normalizeProviderBaseURL(tt.in, custom); got != tt.want {
			t.Fatalf("normalizeProviderBaseURL(%q, %s) = %q, want %q", tt.in, tt.format, got, tt.want)
		}
	}
}

func TestApplyVersionedOpenAIPathOverrides(t *testing.T) {
	t.Run("versioned base gets versionless paths", func(t *testing.T) {
		custom := &schemas.CustomProviderConfig{BaseProviderType: schemas.OpenAI}
		applyVersionedOpenAIPathOverrides("https://open.bigmodel.cn/api/paas/v4", custom)
		if got := custom.RequestPathOverrides[schemas.ChatCompletionRequest]; got != "/chat/completions" {
			t.Fatalf("chat override = %q", got)
		}
		if got := custom.RequestPathOverrides[schemas.ListModelsRequest]; got != "/models" {
			t.Fatalf("models override = %q", got)
		}
	})
	t.Run("user overrides are preserved", func(t *testing.T) {
		custom := &schemas.CustomProviderConfig{
			BaseProviderType:     schemas.OpenAI,
			RequestPathOverrides: map[schemas.RequestType]string{schemas.ChatCompletionRequest: "/custom/chat"},
		}
		applyVersionedOpenAIPathOverrides("https://host/api/v3", custom)
		if got := custom.RequestPathOverrides[schemas.ChatCompletionRequest]; got != "/custom/chat" {
			t.Fatalf("user override replaced: %q", got)
		}
	})
	t.Run("plain host and other formats untouched", func(t *testing.T) {
		custom := &schemas.CustomProviderConfig{BaseProviderType: schemas.OpenAI}
		applyVersionedOpenAIPathOverrides("https://api.openai.com", custom)
		if custom.RequestPathOverrides != nil {
			t.Fatalf("unexpected overrides: %v", custom.RequestPathOverrides)
		}
		other := &schemas.CustomProviderConfig{BaseProviderType: schemas.Anthropic}
		applyVersionedOpenAIPathOverrides("https://host/v4", other)
		if other.RequestPathOverrides != nil {
			t.Fatalf("unexpected overrides for anthropic: %v", other.RequestPathOverrides)
		}
	})
}
