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

func TestNormalizeGeminiBaseURL(t *testing.T) {
	const want = "https://generativelanguage.googleapis.com/v1beta"
	tests := []struct{ in, want string }{
		{"", ""},
		{"generativelanguage.googleapis.com", want},
		{"https://generativelanguage.googleapis.com/", want},
		{"https://generativelanguage.googleapis.com/v1beta", want},
		{"https://generativelanguage.googleapis.com/v1beta/", want},
		{"https://generativelanguage.googleapis.com/v1beta/openai", want},
		{"https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent", want},
		{"https://generativelanguage.googleapis.com/v1", "https://generativelanguage.googleapis.com/v1"},
		{"https://gateway.ai.cloudflare.com/v1/acct/gw/google-ai-studio/v1beta", "https://gateway.ai.cloudflare.com/v1/acct/gw/google-ai-studio/v1beta"},
	}
	for _, tt := range tests {
		if got := NormalizeGeminiBaseURL(tt.in); got != tt.want {
			t.Fatalf("NormalizeGeminiBaseURL(%q) = %q, want %q", tt.in, got, tt.want)
		}
	}
}

func TestNormalizeCohereBaseURL(t *testing.T) {
	tests := []struct{ in, want string }{
		{"", ""},
		{"https://api.cohere.ai", "https://api.cohere.ai"},
		{"https://api.cohere.com/", "https://api.cohere.com"},
		{"https://api.cohere.com/v1", "https://api.cohere.com"},
		{"https://api.cohere.com/v2", "https://api.cohere.com"},
		{"https://api.cohere.com/v2/chat", "https://api.cohere.com"},
		{"https://api.cohere.com/v1/tokenize", "https://api.cohere.com"},
		{"api.cohere.com/v2", "https://api.cohere.com"},
		{"https://proxy.example.com/cohere/v2", "https://proxy.example.com/cohere"},
	}
	for _, tt := range tests {
		if got := NormalizeCohereBaseURL(tt.in); got != tt.want {
			t.Fatalf("NormalizeCohereBaseURL(%q) = %q, want %q", tt.in, got, tt.want)
		}
	}
}

func TestBaseURLHasVersionSegment(t *testing.T) {
	tests := []struct {
		in   string
		want bool
	}{
		{"https://open.bigmodel.cn/api/paas/v4", true},
		{"https://ark.cn-beijing.volces.com/api/v3", true},
		{"https://generativelanguage.googleapis.com/v1beta/openai", true},
		{"https://api.deepinfra.com/v1/openai", true},
		{"https://api.openai.com", false},
		{"https://openrouter.ai/api", false},
		{"https://api.groq.com/openai", false},
		{"https://api.venice.ai/api", false},
	}
	for _, tt := range tests {
		if got := BaseURLHasVersionSegment(tt.in); got != tt.want {
			t.Fatalf("BaseURLHasVersionSegment(%q) = %v, want %v", tt.in, got, tt.want)
		}
	}
}
