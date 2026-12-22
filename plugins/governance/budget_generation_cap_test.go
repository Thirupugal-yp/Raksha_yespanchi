package governance

import (
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestCapRequestOutputTokensLowersUnboundedGeneration(t *testing.T) {
	req := &schemas.GatewayRequest{
		RequestType: schemas.ChatCompletionStreamRequest,
		ChatRequest: &schemas.GatewayChatRequest{
			Provider: "servam",
			Model:    "sarvam-105b",
			Params:   &schemas.ChatParameters{},
		},
	}
	capRequestOutputTokens(req, 12)
	if req.ChatRequest.Params.MaxCompletionTokens == nil || *req.ChatRequest.Params.MaxCompletionTokens != 12 {
		t.Fatalf("expected max_completion_tokens=12, got %#v", req.ChatRequest.Params.MaxCompletionTokens)
	}

	existing := 4
	req.ChatRequest.Params.MaxCompletionTokens = &existing
	capRequestOutputTokens(req, 12)
	if *req.ChatRequest.Params.MaxCompletionTokens != 4 {
		t.Fatalf("expected existing lower cap to stay, got %d", *req.ChatRequest.Params.MaxCompletionTokens)
	}
}

func TestAffordableOutputTokensStayWithinRemainingBudget(t *testing.T) {
	maxOut := affordableOutputTokens(0.798, 0.050, 0.001)
	if maxOut != 748 {
		t.Fatalf("expected 748 affordable tokens, got %d", maxOut)
	}
	if float64(maxOut)*0.001+0.050 > 0.798+budgetCapCostEpsilon {
		t.Fatalf("capped spend exceeded remaining budget")
	}
	if affordableOutputTokens(0.040, 0.050, 0.001) != 0 {
		t.Fatal("expected no affordable output when input already exceeds remaining")
	}
}

func TestStopStreamIfBudgetReached(t *testing.T) {
	plugin := &GovernancePlugin{}
	ctx := schemas.NewGatewayContext(nil, schemas.NoDeadline)
	content := "hello world this is more than the remaining budget allows"
	ctx.SetValue(budgetGenerationCapContextKey, &budgetGenerationCap{
		Remaining:   0.002,
		Limit:       2,
		Usage:       1.998,
		InputRate:   0.001,
		OutputRate:  0.001,
		InputTokens: 1,
	})
	chunk := &schemas.GatewayStreamChunk{
		GatewayChatResponse: &schemas.GatewayChatResponse{
			Choices: []schemas.GatewayResponseChoice{{
				ChatStreamResponseChoice: &schemas.ChatStreamResponseChoice{
					Delta: &schemas.ChatStreamResponseChoiceDelta{Content: &content},
				},
			}},
		},
	}
	if err := plugin.stopStreamIfBudgetReached(ctx, chunk); err == nil {
		t.Fatal("expected stream to stop once remaining budget is consumed")
	}

	ctx.SetValue(budgetGenerationCapContextKey, &budgetGenerationCap{
		Remaining:   2,
		Limit:       2,
		Usage:       0,
		InputRate:   0.001,
		OutputRate:  0.001,
		InputTokens: 1,
	})
	short := "ok"
	chunk.GatewayChatResponse.Choices[0].ChatStreamResponseChoice.Delta.Content = &short
	if err := plugin.stopStreamIfBudgetReached(ctx, chunk); err != nil {
		t.Fatalf("expected stream to continue while budget remains: %v", err)
	}
}

func TestEstimateRequestInputTokensIsConservative(t *testing.T) {
	prompt := "abcd"
	req := &schemas.GatewayRequest{
		ChatRequest: &schemas.GatewayChatRequest{
			Input: []schemas.ChatMessage{{
				Content: &schemas.ChatMessageContent{ContentStr: &prompt},
			}},
		},
	}
	tokens := estimateRequestInputTokens(req)
	if tokens < 2 {
		t.Fatalf("expected conservative token estimate, got %d", tokens)
	}
}
