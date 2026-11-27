package keyselectors

import (
	"math"
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestWeightedRandomEmptyKeysReturnsError(t *testing.T) {
	_, err := WeightedRandom(nil, nil, "openai", "gpt-4o")
	if err == nil {
		t.Fatal("expected error for empty key list")
	}
	_, err = WeightedRandom(nil, []schemas.Key{}, "openai", "gpt-4o")
	if err == nil {
		t.Fatal("expected error for empty key list")
	}
}

func TestWeightedRandomNeverPanicsOnBadWeights(t *testing.T) {
	cases := map[string][]schemas.Key{
		"single negative":      {{ID: "a", Weight: -5}},
		"negative and zero":    {{ID: "a", Weight: -5}, {ID: "b", Weight: 0}},
		"negative and valid":   {{ID: "a", Weight: -5}, {ID: "b", Weight: 1}},
		"all zero":             {{ID: "a", Weight: 0}, {ID: "b", Weight: 0}},
		"nan":                  {{ID: "a", Weight: math.NaN()}, {ID: "b", Weight: 1}},
		"inf":                  {{ID: "a", Weight: math.Inf(1)}, {ID: "b", Weight: 1}},
		"negative inf":         {{ID: "a", Weight: math.Inf(-1)}},
		"tiny positive (<.01)": {{ID: "a", Weight: 0.001}},
	}
	for name, keys := range cases {
		t.Run(name, func(t *testing.T) {
			for i := 0; i < 200; i++ {
				got, err := WeightedRandom(nil, keys, "openai", "gpt-4o")
				if err != nil {
					t.Fatalf("unexpected error: %v", err)
				}
				found := false
				for _, k := range keys {
					if k.ID == got.ID {
						found = true
					}
				}
				if !found {
					t.Fatalf("returned key %q is not one of the candidates", got.ID)
				}
			}
		})
	}
}

func TestWeightedRandomIgnoresNegativeWeightKey(t *testing.T) {
	keys := []schemas.Key{{ID: "bad", Weight: -5}, {ID: "good", Weight: 1}}
	for i := 0; i < 500; i++ {
		got, _ := WeightedRandom(nil, keys, "openai", "gpt-4o")
		if got.ID != "good" {
			t.Fatalf("negative-weight key must never be selected when a positive-weight key exists, got %q", got.ID)
		}
	}
}

func TestWeightedRandomRespectsWeights(t *testing.T) {
	keys := []schemas.Key{{ID: "a", Weight: 1}, {ID: "b", Weight: 3}}
	counts := map[string]int{}
	const n = 8000
	for i := 0; i < n; i++ {
		got, _ := WeightedRandom(nil, keys, "openai", "gpt-4o")
		counts[got.ID]++
	}
	ratio := float64(counts["b"]) / float64(n)
	if ratio < 0.70 || ratio > 0.80 {
		t.Fatalf("expected ~75%% for weight-3 key, got %.3f (%v)", ratio, counts)
	}
}
