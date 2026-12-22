package governance

import (
	"encoding/json"
	"fmt"
	"math"
	"sync"
	"time"
	"unicode/utf8"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/modelcatalog"
)

const (
	budgetGenerationCapContextKey schemas.GatewayContextKey = "gateway-governance-budget-generation-cap"
	budgetCapCharsPerToken                                  = 2
	budgetCapCostEpsilon                                    = 1e-12
)

// budgetGenerationCap is the per-request spend ceiling derived from the
// tightest remaining committed budget. Generation is capped before the
// provider call and stopped mid-stream once this request would consume it.
type budgetGenerationCap struct {
	mu          sync.Mutex
	Remaining   float64
	Limit       float64
	Usage       float64
	InputRate   float64
	OutputRate  float64
	InputTokens int
	OutputChars int
	OutputToks  int
	Provider    schemas.ModelProvider
	Model       string
	RequestType schemas.RequestType
}

func (p *GovernancePlugin) applyBudgetGenerationCap(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) *schemas.GatewayError {
	if p == nil || ctx == nil || req == nil || !isBudgetCappedRequest(req) {
		return nil
	}

	provider, model, _ := req.GetRequestFields()
	if model == "" {
		return nil
	}

	remaining, limit, usage, hasBudget := p.tightestRemainingBudget(ctx, provider, model)
	if !hasBudget {
		return nil
	}

	inputRate, outputRate, ratesOK := p.tokenRates(ctx, provider, model)
	if !ratesOK {
		return budgetCapError(fmt.Sprintf(
			"Budget cannot be enforced because pricing for this model is unavailable (%s of %s used).",
			FormatBudgetUSD(usage), FormatBudgetUSD(limit),
		))
	}
	if inputRate <= 0 && outputRate <= 0 {
		return nil
	}

	inputTokens := estimateRequestInputTokens(req)
	inputCost := float64(inputTokens) * inputRate
	if remaining+budgetCapCostEpsilon < inputCost || (outputRate > 0 && remaining-inputCost+budgetCapCostEpsilon < outputRate) {
		return budgetCapError(fmt.Sprintf(
			"Budget limit reached (%s of %s used). Generation stopped.",
			FormatBudgetUSD(usage), FormatBudgetUSD(limit),
		))
	}

	maxOut := affordableOutputTokens(remaining, inputCost, outputRate)
	if maxOut < 1 && outputRate > 0 {
		return budgetCapError(fmt.Sprintf(
			"Budget limit reached (%s of %s used). Generation stopped.",
			FormatBudgetUSD(usage), FormatBudgetUSD(limit),
		))
	}
	if maxOut > 0 {
		capRequestOutputTokens(req, maxOut)
	}

	cap := &budgetGenerationCap{
		Remaining:   remaining,
		Limit:       limit,
		Usage:       usage,
		InputRate:   inputRate,
		OutputRate:  outputRate,
		InputTokens: inputTokens,
		Provider:    provider,
		Model:       model,
		RequestType: req.RequestType,
	}
	ctx.SetValue(budgetGenerationCapContextKey, cap)
	if p.logger != nil {
		p.logger.Info("budget generation cap applied: remaining=%.6f limit=%.6f usage=%.6f max_output_tokens=%d model=%s",
			remaining, limit, usage, maxOut, model)
	}
	return nil
}

func (p *GovernancePlugin) stopStreamIfBudgetReached(ctx *schemas.GatewayContext, chunk *schemas.GatewayStreamChunk) error {
	if p == nil || ctx == nil || chunk == nil {
		return nil
	}
	raw := ctx.Value(budgetGenerationCapContextKey)
	cap, ok := raw.(*budgetGenerationCap)
	if !ok || cap == nil {
		return nil
	}

	cap.mu.Lock()
	defer cap.mu.Unlock()

	cap.OutputChars += streamChunkOutputChars(chunk)
	estimatedOut := estimateTokensFromChars(cap.OutputChars)
	if usage := streamChunkUsage(chunk); usage != nil && usage.CompletionTokens > estimatedOut {
		estimatedOut = usage.CompletionTokens
	}
	if estimatedOut > cap.OutputToks {
		cap.OutputToks = estimatedOut
	}

	cost := float64(cap.InputTokens)*cap.InputRate + float64(cap.OutputToks)*cap.OutputRate
	if usage := streamChunkUsage(chunk); usage != nil && p.modelCatalog != nil {
		scopes := modelcatalog.PricingLookupScopesFromContext(ctx, string(cap.Provider))
		if actual := p.modelCatalog.CalculateCostForUsage(usage, cap.Provider, cap.Model, cap.RequestType, scopes); actual > cost {
			cost = actual
		}
	}
	p.stampCapUsageOnContext(ctx, cap)
	if cost > cap.Remaining+budgetCapCostEpsilon {
		return &schemas.StreamInterceptionError{GatewayError: budgetCapError(fmt.Sprintf(
			"Budget limit reached (%s of %s used). Generation stopped.",
			FormatBudgetUSD(cap.Usage+math.Min(cost, cap.Remaining)), FormatBudgetUSD(cap.Limit),
		))}
	}
	return nil
}

func (p *GovernancePlugin) stampCapUsageOnContext(ctx *schemas.GatewayContext, cap *budgetGenerationCap) {
	if ctx == nil || cap == nil {
		return
	}
	usage, _ := ctx.Value(schemas.GatewayContextKeyStreamAccumulatedUsage).(*schemas.GatewayLLMUsage)
	if usage == nil {
		usage = &schemas.GatewayLLMUsage{}
		ctx.SetValue(schemas.GatewayContextKeyStreamAccumulatedUsage, usage)
	}
	if usage.PromptTokens == 0 && cap.InputTokens > 0 {
		usage.PromptTokens = cap.InputTokens
	}
	if cap.OutputToks > usage.CompletionTokens {
		usage.CompletionTokens = cap.OutputToks
	}
	if total := usage.PromptTokens + usage.CompletionTokens; total > usage.TotalTokens {
		usage.TotalTokens = total
	}
}

func (p *GovernancePlugin) billedUsageFromCap(ctx *schemas.GatewayContext, existing *schemas.GatewayLLMUsage) *schemas.GatewayLLMUsage {
	if existing != nil && (existing.TotalTokens > 0 || existing.PromptTokens > 0 || existing.CompletionTokens > 0) {
		return existing
	}
	if ctx == nil {
		return existing
	}
	raw := ctx.Value(budgetGenerationCapContextKey)
	cap, ok := raw.(*budgetGenerationCap)
	if !ok || cap == nil {
		return existing
	}
	cap.mu.Lock()
	defer cap.mu.Unlock()
	if cap.InputTokens == 0 && cap.OutputToks == 0 {
		return existing
	}
	return &schemas.GatewayLLMUsage{
		PromptTokens:     cap.InputTokens,
		CompletionTokens: cap.OutputToks,
		TotalTokens:      cap.InputTokens + cap.OutputToks,
	}
}

func (p *GovernancePlugin) tightestRemainingBudget(ctx *schemas.GatewayContext, provider schemas.ModelProvider, model string) (remaining, limit, usage float64, ok bool) {
	if p.store == nil {
		return 0, 0, 0, false
	}
	virtualKey := gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyVirtualKey)
	userID := gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyUserID)
	budgetIDs, _ := p.store.CollectApplicableGovernanceIDs(ctx, virtualKey, userID, provider, model)
	if len(budgetIDs) == 0 {
		return 0, 0, 0, false
	}

	local, _ := p.store.(*LocalGovernanceStore)
	found := false
	for _, id := range budgetIDs {
		budget := p.store.LoadBudget(ctx, id)
		if budget == nil || budget.MaxLimit <= 0 {
			continue
		}
		current := budget.CurrentUsage
		if local != nil && budget.ResetDuration != "" && local.budgetResetTarget(budget, time.Now()) != nil {
			current = 0
		}
		left := budget.MaxLimit - current
		if !found || left < remaining {
			remaining = left
			limit = budget.MaxLimit
			usage = current
			found = true
		}
	}
	if !found {
		return 0, 0, 0, false
	}
	if remaining < 0 {
		remaining = 0
	}
	return remaining, limit, usage, true
}

func (p *GovernancePlugin) tokenRates(ctx *schemas.GatewayContext, provider schemas.ModelProvider, model string) (inputRate, outputRate float64, ok bool) {
	if p.modelCatalog == nil {
		return 0, 0, false
	}

	vkID := gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyGovernanceVirtualKeyID)
	keyIDs := p.pricingKeyIDs(ctx, provider)
	for _, keyID := range keyIDs {
		scopes := &modelcatalog.PricingLookupScopes{
			VirtualKeyID:  vkID,
			SelectedKeyID: keyID,
			Provider:      string(provider),
		}
		inCost := p.modelCatalog.CalculateCostForUsage(&schemas.GatewayLLMUsage{PromptTokens: 1000, TotalTokens: 1000}, provider, model, schemas.ChatCompletionRequest, scopes)
		outCost := p.modelCatalog.CalculateCostForUsage(&schemas.GatewayLLMUsage{CompletionTokens: 1000, TotalTokens: 1000}, provider, model, schemas.ChatCompletionRequest, scopes)
		if inCost > 0 {
			ok = true
			if rate := inCost / 1000; rate > inputRate {
				inputRate = rate
			}
		}
		if outCost > 0 {
			ok = true
			if rate := outCost / 1000; rate > outputRate {
				outputRate = rate
			}
		}
	}

	if entry := p.modelCatalog.GetPricingEntryForModel(model, provider); entry != nil {
		if entry.InputCostPerToken != nil && *entry.InputCostPerToken > inputRate {
			inputRate = *entry.InputCostPerToken
			ok = true
		}
		if entry.OutputCostPerToken != nil && *entry.OutputCostPerToken > outputRate {
			outputRate = *entry.OutputCostPerToken
			ok = true
		}
		if entry.InputCostPerToken != nil || entry.OutputCostPerToken != nil {
			ok = true
		}
	}
	return inputRate, outputRate, ok
}

func (p *GovernancePlugin) pricingKeyIDs(ctx *schemas.GatewayContext, provider schemas.ModelProvider) []string {
	seen := map[string]struct{}{"": {}}
	ids := []string{""}
	add := func(id string) {
		if id == "" {
			return
		}
		if _, exists := seen[id]; exists {
			return
		}
		seen[id] = struct{}{}
		ids = append(ids, id)
	}
	if ctx != nil {
		add(gateway.GetStringFromContext(ctx, schemas.GatewayContextKeySelectedKeyID))
		add(gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyRoutingPinnedAPIKeyID))
		add(gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyAPIKeyID))
		add(gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyPromptPinnedAPIKeyID))
	}
	if p.inMemoryStore != nil {
		if cfg, exists := p.inMemoryStore.GetConfiguredProviders()[provider]; exists {
			for _, key := range cfg.Keys {
				add(key.ID)
			}
		}
	}
	return ids
}

func isBudgetCappedRequest(req *schemas.GatewayRequest) bool {
	switch req.RequestType {
	case schemas.ChatCompletionRequest, schemas.ChatCompletionStreamRequest,
		schemas.TextCompletionRequest, schemas.TextCompletionStreamRequest,
		schemas.ResponsesRequest, schemas.ResponsesStreamRequest:
		return true
	default:
		return req.ChatRequest != nil || req.TextCompletionRequest != nil || req.ResponsesRequest != nil
	}
}

func estimateRequestInputTokens(req *schemas.GatewayRequest) int {
	chars := 0
	messages := 0
	switch {
	case req.ChatRequest != nil:
		for _, msg := range req.ChatRequest.Input {
			messages++
			chars += chatMessageChars(msg)
		}
		if req.ChatRequest.Params != nil && len(req.ChatRequest.Params.Tools) > 0 {
			if raw, err := json.Marshal(req.ChatRequest.Params.Tools); err == nil {
				chars += utf8.RuneCount(raw)
			}
		}
	case req.TextCompletionRequest != nil && req.TextCompletionRequest.Input != nil:
		messages = 1
		if req.TextCompletionRequest.Input.PromptStr != nil {
			chars += utf8.RuneCountInString(*req.TextCompletionRequest.Input.PromptStr)
		}
		for _, prompt := range req.TextCompletionRequest.Input.PromptArray {
			chars += utf8.RuneCountInString(prompt)
		}
	case req.ResponsesRequest != nil:
		if req.ResponsesRequest.Params != nil && req.ResponsesRequest.Params.Instructions != nil {
			chars += utf8.RuneCountInString(*req.ResponsesRequest.Params.Instructions)
		}
		for _, msg := range req.ResponsesRequest.Input {
			messages++
			if msg.Content != nil && msg.Content.ContentStr != nil {
				chars += utf8.RuneCountInString(*msg.Content.ContentStr)
			} else if raw, err := json.Marshal(msg); err == nil {
				chars += utf8.RuneCount(raw)
			}
		}
	}
	tokens := estimateTokensFromChars(chars) + messages*4 + 8
	if tokens < 1 {
		return 1
	}
	return tokens
}

func chatMessageChars(msg schemas.ChatMessage) int {
	chars := 0
	if msg.Content != nil {
		if msg.Content.ContentStr != nil {
			chars += utf8.RuneCountInString(*msg.Content.ContentStr)
		}
		for _, block := range msg.Content.ContentBlocks {
			if block.Text != nil {
				chars += utf8.RuneCountInString(*block.Text)
			}
		}
	}
	if msg.ChatAssistantMessage != nil {
		for _, call := range msg.ChatAssistantMessage.ToolCalls {
			if call.Function.Arguments != "" {
				chars += utf8.RuneCountInString(call.Function.Arguments)
			}
		}
	}
	return chars
}

func estimateTokensFromChars(chars int) int {
	if chars <= 0 {
		return 0
	}
	return (chars + budgetCapCharsPerToken - 1) / budgetCapCharsPerToken
}

func affordableOutputTokens(remaining, inputCost, outputRate float64) int {
	if outputRate <= 0 {
		return 0
	}
	spendable := remaining - inputCost
	if spendable <= 0 {
		return 0
	}
	maxOut := int(math.Floor((spendable + budgetCapCostEpsilon) / outputRate))
	if maxOut < 0 {
		return 0
	}
	return maxOut
}

func capRequestOutputTokens(req *schemas.GatewayRequest, maxOut int) {
	if req == nil || maxOut < 1 {
		return
	}
	switch {
	case req.ChatRequest != nil:
		if req.ChatRequest.Params == nil {
			req.ChatRequest.Params = &schemas.ChatParameters{}
		}
		req.ChatRequest.Params.MaxCompletionTokens = lowerIntPtr(req.ChatRequest.Params.MaxCompletionTokens, maxOut)
		if req.ChatRequest.Params.Reasoning != nil && req.ChatRequest.Params.Reasoning.MaxTokens != nil {
			req.ChatRequest.Params.Reasoning.MaxTokens = lowerIntPtr(req.ChatRequest.Params.Reasoning.MaxTokens, maxOut)
		}
	case req.TextCompletionRequest != nil:
		if req.TextCompletionRequest.Params == nil {
			req.TextCompletionRequest.Params = &schemas.TextCompletionParameters{}
		}
		req.TextCompletionRequest.Params.MaxTokens = lowerIntPtr(req.TextCompletionRequest.Params.MaxTokens, maxOut)
	case req.ResponsesRequest != nil:
		if req.ResponsesRequest.Params == nil {
			req.ResponsesRequest.Params = &schemas.ResponsesParameters{}
		}
		req.ResponsesRequest.Params.MaxOutputTokens = lowerIntPtr(req.ResponsesRequest.Params.MaxOutputTokens, maxOut)
	}
}

func lowerIntPtr(current *int, maxOut int) *int {
	if current == nil || *current > maxOut {
		v := maxOut
		return &v
	}
	return current
}

func streamChunkOutputChars(chunk *schemas.GatewayStreamChunk) int {
	if chunk == nil {
		return 0
	}
	chars := 0
	if chunk.GatewayChatResponse != nil {
		for _, choice := range chunk.GatewayChatResponse.Choices {
			if choice.ChatStreamResponseChoice != nil && choice.ChatStreamResponseChoice.Delta != nil {
				delta := choice.ChatStreamResponseChoice.Delta
				if delta.Content != nil {
					chars += utf8.RuneCountInString(*delta.Content)
				}
				if delta.Reasoning != nil {
					chars += utf8.RuneCountInString(*delta.Reasoning)
				}
				if delta.Refusal != nil {
					chars += utf8.RuneCountInString(*delta.Refusal)
				}
			}
			if choice.ChatNonStreamResponseChoice != nil && choice.ChatNonStreamResponseChoice.Message != nil {
				chars += chatMessageChars(*choice.ChatNonStreamResponseChoice.Message)
			}
			if choice.TextCompletionResponseChoice != nil && choice.TextCompletionResponseChoice.Text != nil {
				chars += utf8.RuneCountInString(*choice.TextCompletionResponseChoice.Text)
			}
		}
	}
	if chunk.GatewayTextCompletionResponse != nil {
		for _, choice := range chunk.GatewayTextCompletionResponse.Choices {
			if choice.TextCompletionResponseChoice != nil && choice.TextCompletionResponseChoice.Text != nil {
				chars += utf8.RuneCountInString(*choice.TextCompletionResponseChoice.Text)
			}
		}
	}
	if chunk.GatewayResponsesStreamResponse != nil && chunk.GatewayResponsesStreamResponse.Delta != nil {
		chars += utf8.RuneCountInString(*chunk.GatewayResponsesStreamResponse.Delta)
	}
	return chars
}

func streamChunkUsage(chunk *schemas.GatewayStreamChunk) *schemas.GatewayLLMUsage {
	if chunk == nil {
		return nil
	}
	if chunk.GatewayChatResponse != nil && chunk.GatewayChatResponse.Usage != nil {
		return chunk.GatewayChatResponse.Usage
	}
	if chunk.GatewayTextCompletionResponse != nil && chunk.GatewayTextCompletionResponse.Usage != nil {
		return chunk.GatewayTextCompletionResponse.Usage
	}
	return nil
}

func (p *GovernancePlugin) costFromAnyProviderKey(usage *schemas.GatewayLLMUsage, provider schemas.ModelProvider, model string, requestType schemas.RequestType, scopes *modelcatalog.PricingLookupScopes) float64 {
	if p == nil || p.modelCatalog == nil || usage == nil {
		return 0
	}
	base := modelcatalog.PricingLookupScopes{}
	if scopes != nil {
		base = *scopes
	}
	best := 0.0
	for _, keyID := range p.pricingKeyIDs(nil, provider) {
		try := base
		try.SelectedKeyID = keyID
		try.Provider = string(provider)
		if cost := p.modelCatalog.CalculateCostForUsage(usage, provider, model, requestType, &try); cost > best {
			best = cost
		}
	}
	return best
}

func responseUsage(result *schemas.GatewayResponse) *schemas.GatewayLLMUsage {
	if result == nil {
		return nil
	}
	switch {
	case result.ChatResponse != nil:
		return result.ChatResponse.Usage
	case result.TextCompletionResponse != nil:
		return result.TextCompletionResponse.Usage
	default:
		return nil
	}
}

func budgetCapError(message string) *schemas.GatewayError {
	status := 402
	errType := string(DecisionBudgetExceeded)
	allowFallbacks := false
	return &schemas.GatewayError{
		Type:           &errType,
		StatusCode:     &status,
		AllowFallbacks: &allowFallbacks,
		Error: &schemas.ErrorField{
			Message: message,
		},
	}
}
