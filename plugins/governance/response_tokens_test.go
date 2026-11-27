package governance

import (
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestResponseTotalTokensCoversEveryUsageBearingType(t *testing.T) {
	cases := []struct {
		name string
		resp *schemas.GatewayResponse
		want int
	}{
		{"nil", nil, 0},
		{"empty", &schemas.GatewayResponse{}, 0},
		{"chat", &schemas.GatewayResponse{ChatResponse: &schemas.GatewayChatResponse{Usage: &schemas.GatewayLLMUsage{TotalTokens: 150}}}, 150},
		{"embedding", &schemas.GatewayResponse{EmbeddingResponse: &schemas.GatewayEmbeddingResponse{Usage: &schemas.GatewayLLMUsage{TotalTokens: 42}}}, 42},
		{"rerank", &schemas.GatewayResponse{RerankResponse: &schemas.GatewayRerankResponse{Usage: &schemas.GatewayLLMUsage{TotalTokens: 7}}}, 7},
		{"image generation", &schemas.GatewayResponse{ImageGenerationResponse: &schemas.GatewayImageGenerationResponse{Usage: &schemas.ImageUsage{TotalTokens: 1056}}}, 1056},
		{"rerank without usage", &schemas.GatewayResponse{RerankResponse: &schemas.GatewayRerankResponse{}}, 0},
		{"image without usage", &schemas.GatewayResponse{ImageGenerationResponse: &schemas.GatewayImageGenerationResponse{}}, 0},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			if got := responseTotalTokens(c.resp); got != c.want {
				t.Fatalf("responseTotalTokens = %d, want %d", got, c.want)
			}
		})
	}
}

func TestFormatBudgetUSD(t *testing.T) {
	cases := map[float64]string{
		0:         "$0.00",
		10:        "$10.00",
		0.01:      "$0.01",
		1234.567:  "$1234.57",
		0.002:     "$0.002",
		0.00225:   "$0.00225",
		0.000001:  "$0.000001",
		0.0000001: "$0.00",
	}
	for in, want := range cases {
		if got := FormatBudgetUSD(in); got != want {
			t.Errorf("FormatBudgetUSD(%v) = %q, want %q", in, got, want)
		}
	}
}
