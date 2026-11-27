package guardrails

import (
	"fmt"
	"strings"

	"github.com/google/cel-go/cel"
)

// ValidateConfig checks that guardrail providers and rules are wired correctly.
func ValidateConfig(cfg *Config) error {
	if cfg == nil {
		return nil
	}

	enabledProviders := make(map[int]struct{}, len(cfg.GuardrailProviders))
	for _, providerCfg := range cfg.GuardrailProviders {
		switch strings.TrimSpace(providerCfg.ProviderName) {
		case "regex":
			if _, err := NewRegexProvider(providerCfg); err != nil {
				return fmt.Errorf("invalid regex provider config %d: %w", providerCfg.ID, err)
			}
		default:
			return fmt.Errorf("unsupported guardrail provider type %q for provider %d", providerCfg.ProviderName, providerCfg.ID)
		}
		if providerCfg.Enabled {
			enabledProviders[providerCfg.ID] = struct{}{}
		}
	}

	plugin := &GuardrailsPlugin{
		config:      cfg,
		celPrograms: make(map[int]cel.Program),
		providers:   make(map[int]Provider),
	}

	if err := plugin.initializeProviders(); err != nil {
		return err
	}

	for _, rule := range cfg.GuardrailRules {
		switch strings.ToLower(strings.TrimSpace(rule.ApplyTo)) {
		case "input", "output", "both":
		default:
			name := rule.Name
			if name == "" {
				name = fmt.Sprintf("%d", rule.ID)
			}
			return fmt.Errorf("rule %q has invalid apply_to %q (must be input, output, or both)", name, rule.ApplyTo)
		}
		if !rule.Enabled {
			continue
		}
		if len(rule.ProviderConfigIDs) == 0 {
			name := rule.Name
			if name == "" {
				name = fmt.Sprintf("%d", rule.ID)
			}
			return fmt.Errorf("rule %q must link at least one provider", name)
		}
		for _, providerID := range rule.ProviderConfigIDs {
			if _, ok := enabledProviders[providerID]; !ok {
				name := rule.Name
				if name == "" {
					name = fmt.Sprintf("%d", rule.ID)
				}
				return fmt.Errorf("rule %q references unknown or disabled provider id %d", name, providerID)
			}
		}
	}

	return plugin.compileRules()
}
