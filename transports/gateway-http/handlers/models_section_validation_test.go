package handlers

import (
	"context"
	"encoding/json"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"testing"

	"github.com/gateway/gateway/framework/modelcatalog/datasheet"
)

func policyFromJSON(t *testing.T, providerF, modelF string) circuitBreakerPolicyPayload {
	t.Helper()
	var p circuitBreakerPolicyPayload
	body := `{"name":"p","primary_provider":"openai","primary_model":"gpt-4o",` +
		`"fallback_provider":"` + providerF + `","fallback_model":"` + modelF + `",` +
		`"condition":{"operator":"OR","signals":[{"source":"header","header_name":"x-limit","header_contains":"1"}]}}`
	if err := json.Unmarshal([]byte(body), &p); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestValidateCircuitBreakerPolicyRejectsSelfFallback(t *testing.T) {
	ok := policyFromJSON(t, "anthropic", "claude")
	if msg := validateCircuitBreakerPolicy(&ok); msg != "" {
		t.Fatalf("valid policy rejected: %s", msg)
	}
	sameModelOtherProvider := policyFromJSON(t, "azure", "gpt-4o")
	if msg := validateCircuitBreakerPolicy(&sameModelOtherProvider); msg != "" {
		t.Fatalf("same model on a different provider is a valid fallback: %s", msg)
	}
	sameProviderOtherModel := policyFromJSON(t, "openai", "gpt-4o-mini")
	if msg := validateCircuitBreakerPolicy(&sameProviderOtherModel); msg != "" {
		t.Fatalf("same provider with a different model is a valid fallback: %s", msg)
	}
	self := policyFromJSON(t, "OpenAI", "GPT-4o")
	if msg := validateCircuitBreakerPolicy(&self); msg == "" {
		t.Fatal("falling back to the primary itself must be rejected")
	}
}

func TestIsRoutingPriorityConflict(t *testing.T) {
	if !isRoutingPriorityConflict(errors.New("routing rule with priority 5 already exists for scope 'global'")) {
		t.Fatal("expected conflict")
	}
	if isRoutingPriorityConflict(errors.New("connection refused")) || isRoutingPriorityConflict(nil) {
		t.Fatal("unrelated errors must not be treated as conflicts")
	}
}

func TestCheckURLAccessibilityMatchesLoaderForFileURLs(t *testing.T) {
	dir := t.TempDir()
	f := filepath.Join(dir, "pricing.json")
	if err := os.WriteFile(f, []byte("{}"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := checkURLAccessibility("file://" + f); err != nil {
		t.Fatalf("absolute file URL should pass: %v", err)
	}
	if err := checkURLAccessibility("file://" + filepath.Join(dir, "missing.json")); err == nil {
		t.Fatal("missing file must fail")
	}
	// The loader also falls back to configs/<basename>; the API must accept the same.
	cwd, _ := os.Getwd()
	defer os.Chdir(cwd)
	if err := os.Mkdir(filepath.Join(dir, "configs"), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "configs", "pricing.json"), []byte("{}"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chdir(dir); err != nil {
		t.Fatal(err)
	}
	if err := checkURLAccessibility("file:///definitely/not/here/pricing.json"); err != nil {
		t.Fatalf("configs/<basename> fallback should be accepted like the loader: %v", err)
	}
	if err := checkURLAccessibility("file:///definitely/not/here/other.json"); err == nil {
		t.Fatal("no fallback match must still fail")
	}
	os.Chdir(cwd)
	// Whatever path the loader will read is the path the API must validate.
	u, _ := url.Parse("file://" + f)
	if datasheet.FilePathFromURL(u) != f {
		t.Fatalf("loader path %q != %q", datasheet.FilePathFromURL(u), f)
	}
}

func TestUpsertModelPricingAttributesSeedsStubWithAttributes(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()

	attrs := map[string]string{
		"description": "Sarvam 105B Flagship",
		"tier":        "flagship",
	}
	rows, err := store.UpsertModelPricingAttributes(ctx, "sarvam-105b", "servam", attrs)
	if err != nil {
		t.Fatalf("UpsertModelPricingAttributes: %v", err)
	}
	if rows == 0 {
		t.Fatal("expected rows > 0 when seeding stub pricing row")
	}

	prices, err := store.GetModelPrices(ctx)
	if err != nil {
		t.Fatalf("GetModelPrices: %v", err)
	}
	if len(prices) != 1 {
		t.Fatalf("expected 1 pricing row, got %d", len(prices))
	}
	got := prices[0].AdditionalAttributes
	if got["description"] != "Sarvam 105B Flagship" || got["tier"] != "flagship" {
		t.Fatalf("expected seeded stub attributes to round-trip, got %+v", got)
	}
}
