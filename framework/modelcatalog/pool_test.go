package modelcatalog

import (
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestExtractModelIDs(t *testing.T) {
	mk := func(ids ...string) *schemas.GatewayListModelsResponse {
		resp := &schemas.GatewayListModelsResponse{
			Data: make([]schemas.Model, 0, len(ids)),
		}
		for _, id := range ids {
			resp.Data = append(resp.Data, schemas.Model{ID: id})
		}
		return resp
	}

	tests := []struct {
		name     string
		provider schemas.ModelProvider
		in       *schemas.GatewayListModelsResponse
		want     []string
	}{
		{
			name:     "nil response",
			provider: schemas.OpenAI,
			in:       nil,
			want:     nil,
		},
		{
			name:     "bare ids",
			provider: schemas.OpenAI,
			in:       mk("gpt-4", "gpt-4o"),
			want:     []string{"gpt-4", "gpt-4o"},
		},
		{
			name:     "matching provider prefix stripped",
			provider: schemas.OpenAI,
			in:       mk("openai/gpt-4", "openai/gpt-4o"),
			want:     []string{"gpt-4", "gpt-4o"},
		},
		{
			name:     "matching prefix dedupes with bare",
			provider: schemas.OpenAI,
			in:       mk("gpt-4", "openai/gpt-4"),
			want:     []string{"gpt-4"},
		},
		{
			name:     "foreign prefixes kept under openrouter",
			provider: schemas.OpenRouter,
			in:       mk("openai/gpt-4", "anthropic/claude-3-5-sonnet", "openrouter/auto"),
			want:     []string{"openai/gpt-4", "anthropic/claude-3-5-sonnet", "auto"},
		},
		{
			name:     "foreign prefixes kept under custom provider name",
			provider: schemas.ModelProvider("my-proxy"),
			in:       mk("openai/gpt-4", "gpt-4o-mini", "meta/llama-3-8b"),
			want:     []string{"openai/gpt-4", "gpt-4o-mini", "meta/llama-3-8b"},
		},
		{
			name:     "duplicate full foreign ids",
			provider: schemas.OpenRouter,
			in:       mk("openai/gpt-4", "openai/gpt-4"),
			want:     []string{"openai/gpt-4"},
		},
		{
			name:     "skips empty ids",
			provider: schemas.OpenAI,
			in:       mk("", "gpt-4"),
			want:     []string{"gpt-4"},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := extractModelIDs(tt.in, tt.provider)
			if len(got) != len(tt.want) {
				t.Fatalf("len=%d want %d; got=%v want=%v", len(got), len(tt.want), got, tt.want)
			}
			for i := range tt.want {
				if got[i] != tt.want[i] {
					t.Fatalf("got=%v want=%v", got, tt.want)
				}
			}
		})
	}
}

func TestGetUnfilteredModelsForProviderIncludesKeyAllowedAndAliases(t *testing.T) {
	cat := NewTestCatalog(nil)
	enabled := true
	disabled := false
	cat.SetKeyConfigForProvider("my-custom", []schemas.Key{
		{
			ID:      "k1",
			Enabled: &enabled,
			Models:  schemas.WhiteList{"*", "manual-model-b"},
			Aliases: schemas.KeyAliases{"deploy-alias-a": {ModelID: "manual-model-b"}},
		},
		{
			ID:      "k2",
			Enabled: &disabled,
			Models:  schemas.WhiteList{"disabled-only"},
		},
	})

	got := cat.GetUnfilteredModelsForProvider("my-custom")
	want := []string{"deploy-alias-a", "manual-model-b"}
	if len(got) != len(want) {
		t.Fatalf("got=%v, want %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("got[%d]=%q, want %q", i, got[i], want[i])
		}
	}
}
