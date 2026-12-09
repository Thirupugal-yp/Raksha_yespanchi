package utils

import "testing"

func TestPrepareProviderBaseURL(t *testing.T) {
	tests := []struct {
		in   string
		want string
	}{
		{"", ""},
		{"  https://llm.chutes.ai/v1  ", "https://llm.chutes.ai/v1"},
		{`"https://llm.chutes.ai/v1"`, "https://llm.chutes.ai/v1"},
		{"'https://llm.chutes.ai/v1'", "https://llm.chutes.ai/v1"},
		{"llm.chutes.ai/v1", "https://llm.chutes.ai/v1"},
		{"llm.chutes.ai", "https://llm.chutes.ai"},
		{"http://localhost:1234/v1", "http://localhost:1234/v1"},
	}
	for _, tt := range tests {
		got := PrepareProviderBaseURL(tt.in)
		if got != tt.want {
			t.Fatalf("PrepareProviderBaseURL(%q) = %q, want %q", tt.in, got, tt.want)
		}
	}
}

func TestNormalizeOpenAICompatibleBaseURL(t *testing.T) {
	tests := []struct {
		in   string
		want string
	}{
		{"", ""},
		{"https://api.openai.com", "https://api.openai.com"},
		{"https://api.openai.com/", "https://api.openai.com"},
		{"https://api.openai.com/v1", "https://api.openai.com"},
		{"https://api.openai.com/v1/", "https://api.openai.com"},
		{"https://api.openai.com/V1", "https://api.openai.com"},
		{"https://api.siliconflow.com/v1", "https://api.siliconflow.com"},
		{"https://api.anthropic.com/v1", "https://api.anthropic.com"},
		{"https://api.groq.com/openai/v1", "https://api.groq.com/openai"},
		{"https://openrouter.ai/api/v1", "https://openrouter.ai/api"},
		{"https://api.fireworks.ai/inference/v1", "https://api.fireworks.ai/inference"},
		{"  https://api.deepseek.com/v1/  ", "https://api.deepseek.com"},
		// Chutes / OpenAI-compat SDK pastes
		{"https://llm.chutes.ai/v1", "https://llm.chutes.ai"},
		{"https://llm.chutes.ai/v1/", "https://llm.chutes.ai"},
		{"llm.chutes.ai/v1", "https://llm.chutes.ai"},
		{`"https://llm.chutes.ai/v1"`, "https://llm.chutes.ai"},
		// Full endpoint pastes must still resolve to the host root
		{"https://api.openai.com/v1/chat/completions", "https://api.openai.com"},
		{"https://api.openai.com/v1/models", "https://api.openai.com"},
		{"https://api.openai.com/v1/embeddings", "https://api.openai.com"},
		{"https://api.anthropic.com/v1/messages", "https://api.anthropic.com"},
		{"https://api.siliconflow.com/v1/chat/completions/", "https://api.siliconflow.com"},
		{"https://llm.chutes.ai/v1/models", "https://llm.chutes.ai"},
		{"https://llm.chutes.ai/v1/chat/completions", "https://llm.chutes.ai"},
		// Non-/v1 version segments and provider mounts must be preserved
		{"https://generativelanguage.googleapis.com/v1beta", "https://generativelanguage.googleapis.com/v1beta"},
		{"https://api.deepinfra.com/v1/openai", "https://api.deepinfra.com/v1/openai"},
		{"https://api.upstage.ai/v1/solar", "https://api.upstage.ai/v1/solar"},
		{"https://open.bigmodel.cn/api/paas/v4", "https://open.bigmodel.cn/api/paas/v4"},
	}
	for _, tt := range tests {
		got := NormalizeOpenAICompatibleBaseURL(tt.in)
		if got != tt.want {
			t.Fatalf("NormalizeOpenAICompatibleBaseURL(%q) = %q, want %q", tt.in, got, tt.want)
		}
	}
}
