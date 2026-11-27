package governance

import (
	"context"
	"fmt"
	"sync"
	"testing"

	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

// Run with -race: adding rules while requests read the same scope must not race on
// the shared slice (the store must copy-on-write instead of append/sort in place).
func TestUpdateRoutingRuleInMemoryIsCopyOnWrite(t *testing.T) {
	env, err := createCELEnvironment()
	if err != nil {
		t.Fatal(err)
	}
	gs := &LocalGovernanceStore{routingCELEnv: env}
	ctx := context.Background()

	mk := func(i int) *configstoreTables.TableRoutingRule {
		return &configstoreTables.TableRoutingRule{
			ID:       fmt.Sprintf("rule-%d", i),
			Name:     fmt.Sprintf("rule-%d", i),
			Scope:    "global",
			Priority: 100 - i,
		}
	}
	for i := 0; i < 3; i++ {
		if err := gs.UpdateRoutingRuleInMemory(ctx, mk(i)); err != nil {
			t.Fatal(err)
		}
	}

	var wg sync.WaitGroup
	stop := make(chan struct{})
	for r := 0; r < 4; r++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				select {
				case <-stop:
					return
				default:
					for _, rule := range gs.GetScopedRoutingRules(ctx, "global", "") {
						_ = rule.Priority
					}
				}
			}
		}()
	}
	for i := 3; i < 200; i++ {
		if err := gs.UpdateRoutingRuleInMemory(ctx, mk(i)); err != nil {
			t.Fatal(err)
		}
	}
	close(stop)
	wg.Wait()

	rules := gs.GetScopedRoutingRules(ctx, "global", "")
	if len(rules) != 200 {
		t.Fatalf("expected 200 rules, got %d", len(rules))
	}
	for i := 1; i < len(rules); i++ {
		if rules[i-1].Priority > rules[i].Priority {
			t.Fatalf("rules not sorted by priority at %d", i)
		}
	}
}
