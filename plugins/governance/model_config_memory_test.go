package governance

import (
	"context"
	"testing"
	"time"

	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

func TestUpdateModelConfigInMemoryPrunesStaleStateAndDetachesInputs(t *testing.T) {
	ctx := context.Background()
	gs := &LocalGovernanceStore{}

	providerA := "openai"
	mc := &configstoreTables.TableModelConfig{
		ID:        "mc-1",
		ModelName: "gpt-4o",
		Provider:  &providerA,
		Scope:     configstoreTables.ModelConfigScopeGlobal,
		Budgets: []configstoreTables.TableBudget{
			{ID: "b-keep", MaxLimit: 100, ResetDuration: "1M", LastReset: time.Now()},
			{ID: "b-drop", MaxLimit: 20, ResetDuration: "1d", LastReset: time.Now()},
		},
		RateLimitID: strPtr("rl-1"),
		RateLimit: &configstoreTables.TableRateLimit{
			ID:                   "rl-1",
			TokenMaxLimit:        i64(1000),
			TokenResetDuration:   strPtr("1h"),
			RequestMaxLimit:      i64(10),
			RequestResetDuration: strPtr("1m"),
		},
	}

	gs.UpdateModelConfigInMemory(ctx, mc)
	// Simulate accumulated live usage on the kept budget and rate limit.
	gs.budgets.Store("b-keep", &configstoreTables.TableBudget{
		ID:            "b-keep",
		MaxLimit:      100,
		ResetDuration: "1M",
		CurrentUsage:  42.5,
		LastReset:     time.Now(),
	})

	// Update: rename model, clear provider, drop b-drop, and remove rate limit.
	updatedInput := &configstoreTables.TableModelConfig{
		ID:        "mc-1",
		ModelName: "gpt-4.1",
		Provider:  nil,
		Scope:     configstoreTables.ModelConfigScopeGlobal,
		Budgets: []configstoreTables.TableBudget{
			{ID: "b-keep", MaxLimit: 150, ResetDuration: "1M", CurrentUsage: 0, LastReset: time.Now()},
		},
	}

	out := gs.UpdateModelConfigInMemory(ctx, updatedInput)
	if out == nil || len(out.Budgets) != 1 || out.Budgets[0].CurrentUsage != 42.5 {
		t.Fatalf("expected live usage 42.5 preserved on returned clone, got %+v", out)
	}
	if updatedInput.Budgets[0].CurrentUsage != 0 {
		t.Fatalf("expected input slice not to be mutated in place, got CurrentUsage=%v", updatedInput.Budgets[0].CurrentUsage)
	}

	// Dropped budget & rate limit must be pruned from live lookup maps.
	if _, exists := gs.budgets.Load("b-drop"); exists {
		t.Fatal("expected dropped budget b-drop to be deleted from gs.budgets")
	}
	if _, exists := gs.rateLimits.Load("rl-1"); exists {
		t.Fatal("expected removed rate limit rl-1 to be deleted from gs.rateLimits")
	}

	// Old map key (gpt-4o:openai) must be removed and new key (gpt-4.1) present.
	if _, exists := gs.modelConfigs.Load(modelConfigStoreKey(configstoreTables.ModelConfigScopeGlobal, "", "gpt-4o", &providerA)); exists {
		t.Fatal("expected old key gpt-4o:openai to be removed on rename/provider change")
	}
	val, exists := gs.modelConfigs.Load(modelConfigStoreKey(configstoreTables.ModelConfigScopeGlobal, "", "gpt-4.1", nil))
	if !exists || val == nil {
		t.Fatal("expected updated model config under new key gpt-4.1")
	}
}

func i64(v int64) *int64 { return &v }
