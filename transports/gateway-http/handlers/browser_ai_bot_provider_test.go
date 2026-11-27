package handlers

import (
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestCanonicalizeProviderName(t *testing.T) {
	configured := []schemas.ModelProvider{"openai", "MockC", "mockc2"}
	cases := []struct{ in, want string }{
		{"mockc", "MockC"},     // lower-cased by resolveGuardBotModel -> configured spelling
		{"MOCKC", "MockC"},     // any case
		{"MockC", "MockC"},     // exact
		{"openai", "openai"},   // standard provider unchanged
		{"unknown", "unknown"}, // not configured: unchanged
		{"mockc2", "mockc2"},
	}
	for _, c := range cases {
		if got := canonicalizeProviderName(schemas.ModelProvider(c.in), configured); string(got) != c.want {
			t.Errorf("canonicalizeProviderName(%q) = %q, want %q", c.in, got, c.want)
		}
	}
}

func TestCanonicalizeProviderNamePrefersExactMatch(t *testing.T) {
	configured := []schemas.ModelProvider{"Foo", "foo"}
	if got := canonicalizeProviderName("foo", configured); got != "foo" {
		t.Fatalf("exact match must win, got %q", got)
	}
}

func TestValidateProviderKeyWeight(t *testing.T) {
	for _, w := range []float64{0, 0.5, 1, 10} {
		if err := validateProviderKeyWeight(w); err != nil {
			t.Errorf("weight %v should be valid: %v", w, err)
		}
	}
	for _, w := range []float64{-1, -0.0001, -5} {
		if err := validateProviderKeyWeight(w); err == nil {
			t.Errorf("weight %v should be rejected", w)
		}
	}
}
