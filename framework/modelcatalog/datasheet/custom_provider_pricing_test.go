package datasheet

import (
	"math"
	"testing"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/core/schemas"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

func customProviderResp(provider string) *schemas.GatewayResponse {
	return &schemas.GatewayResponse{
		ChatResponse: &schemas.GatewayChatResponse{
			Usage: &schemas.GatewayLLMUsage{PromptTokens: 1000, CompletionTokens: 500, TotalTokens: 1500},
			ExtraFields: schemas.GatewayResponseExtraFields{
				RoutingInfo: schemas.RoutingInfo{Provider: schemas.ModelProvider(provider), Model: "gpt-4o"},
				RequestType: schemas.ChatCompletionRequest,
			},
		},
	}
}

func storeWithOpenAIPricing() *Store {
	store := New(nil, &noopLogger{}, Config{})
	in, out := 0.0000025, 0.00001
	store.pricingData["gpt-4o|openai|chat"] = configstoreTables.TableModelPricing{
		Model: "gpt-4o", Provider: "openai", Mode: "chat", InputCostPerToken: &in, OutputCostPerToken: &out,
	}
	return store
}

func resolverFor(m map[string]string) func(string) string {
	return func(p string) string { return m[p] }
}

const openAIExpected = 1000*0.0000025 + 500*0.00001

func TestCustomProviderWithoutResolverHasNoCost(t *testing.T) {
	store := storeWithOpenAIPricing()
	if cost := store.CalculateCost(customProviderResp("my-proxy"), nil); cost != 0 {
		t.Fatalf("without a base-provider resolver a custom provider has no pricing, got %v", cost)
	}
}

func TestCustomProviderFallsBackToBaseProviderPricing(t *testing.T) {
	store := storeWithOpenAIPricing()
	store.SetBaseProviderResolver(resolverFor(map[string]string{"my-proxy": "openai"}))

	if cost := store.CalculateCost(customProviderResp("my-proxy"), nil); math.Abs(cost-openAIExpected) > 1e-9 {
		t.Fatalf("custom provider cost = %v, want %v (priced like its base provider)", cost, openAIExpected)
	}
	// Standard provider is unchanged.
	if cost := store.CalculateCost(customProviderResp("openai"), nil); math.Abs(cost-openAIExpected) > 1e-9 {
		t.Fatalf("openai cost = %v, want %v", cost, openAIExpected)
	}
	// A custom provider whose base has no row for the model is still unpriced.
	if cost := store.CalculateCost(customProviderResp("other"), nil); cost != 0 {
		t.Fatalf("unknown provider must stay unpriced, got %v", cost)
	}
}

func TestCustomProviderOwnRowBeatsBaseProvider(t *testing.T) {
	store := storeWithOpenAIPricing()
	store.SetBaseProviderResolver(resolverFor(map[string]string{"my-proxy": "openai"}))
	in, out := 0.000001, 0.000002
	store.pricingData["gpt-4o|my-proxy|chat"] = configstoreTables.TableModelPricing{
		Model: "gpt-4o", Provider: "my-proxy", Mode: "chat", InputCostPerToken: &in, OutputCostPerToken: &out,
	}
	want := 1000*in + 500*out
	if cost := store.CalculateCost(customProviderResp("my-proxy"), nil); math.Abs(cost-want) > 1e-9 {
		t.Fatalf("own pricing row must win over the base provider, got %v want %v", cost, want)
	}
}

func TestCustomProviderBaseFallbackStillAppliesOverrides(t *testing.T) {
	store := storeWithOpenAIPricing()
	store.SetBaseProviderResolver(resolverFor(map[string]string{"my-proxy": "openai"}))
	patch, _ := sonic.Marshal(map[string]float64{"input_cost_per_token": 0.00001, "output_cost_per_token": 0.00002})
	pid := "my-proxy"
	if err := store.UpsertOverrides(&configstoreTables.TablePricingOverride{
		ID: "o1", Name: "proxy price", ScopeKind: string(ScopeKindProvider), ProviderID: &pid,
		MatchType: string(MatchTypeExact), Pattern: "gpt-4o",
		RequestTypes: []schemas.RequestType{schemas.ChatCompletionRequest}, PricingPatchJSON: string(patch),
	}); err != nil {
		t.Fatal(err)
	}
	want := 1000*0.00001 + 500*0.00002
	if cost := store.CalculateCost(customProviderResp("my-proxy"), nil); math.Abs(cost-want) > 1e-9 {
		t.Fatalf("provider-scoped override on a custom provider: got %v want %v", cost, want)
	}
}

func TestBaseProviderOfIgnoresSelfAndNil(t *testing.T) {
	store := New(nil, &noopLogger{}, Config{})
	if got := store.baseProviderOf("x"); got != "" {
		t.Fatalf("no resolver => empty, got %q", got)
	}
	store.SetBaseProviderResolver(func(p string) string { return p })
	if got := store.baseProviderOf("x"); got != "" {
		t.Fatalf("resolver returning itself => empty (no loop), got %q", got)
	}
}

func TestAttributeStubFallsBackToBaseProviderPricingAndCapabilities(t *testing.T) {
	store := storeWithOpenAIPricing()
	ctxLen := 128000
	baseRow := store.pricingData["gpt-4o|openai|chat"]
	baseRow.ContextLength = &ctxLen
	store.pricingData["gpt-4o|openai|chat"] = baseRow
	store.SetBaseProviderResolver(resolverFor(map[string]string{"my-proxy": "openai"}))

	// Attribute stub row inserted by Model Catalog (no cost rates, no context length).
	store.pricingData["gpt-4o|my-proxy|chat"] = configstoreTables.TableModelPricing{
		Model:                "gpt-4o",
		Provider:             "my-proxy",
		Mode:                 "chat",
		AdditionalAttributes: map[string]string{"description": "proxy gpt-4o"},
	}

	if cost := store.CalculateCost(customProviderResp("my-proxy"), nil); math.Abs(cost-openAIExpected) > 1e-9 {
		t.Fatalf("attribute stub must fall back to base provider pricing, got %v want %v", cost, openAIExpected)
	}

	capEntry := store.GetCapabilityEntry("gpt-4o", "my-proxy")
	if capEntry == nil || capEntry.ContextLength == nil || *capEntry.ContextLength != ctxLen {
		t.Fatalf("expected inherited context_length=%d on custom provider capability entry, got %+v", ctxLen, capEntry)
	}
	if capEntry.AdditionalAttributes["description"] != "proxy gpt-4o" {
		t.Fatalf("expected preserved custom attribute description, got %+v", capEntry.AdditionalAttributes)
	}
}
