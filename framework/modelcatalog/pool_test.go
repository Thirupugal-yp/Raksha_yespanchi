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
