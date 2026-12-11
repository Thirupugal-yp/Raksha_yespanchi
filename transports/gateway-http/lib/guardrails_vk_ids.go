package lib

import (
	"context"
	"fmt"
	"strings"
)

// NormalizeGuardrailRuleVKs makes every guardrail rule reference Virtual Keys by id. A raw VK
// secret (sk-uf-...) is resolved to the key's id so the secret is never stored or compared.
//
// strict=true (admin saves) rejects a secret that matches no key. strict=false (startup
// migration of old rules) keeps an unresolvable entry so the rule stays scoped (it simply never
// matches) instead of silently widening to "all keys". Returns whether anything changed.
func NormalizeGuardrailRuleVKs(ctx context.Context, cfg *Config, payload *GuardrailsConfig, strict bool) (bool, error) {
	if payload == nil {
		return false, nil
	}
	changed := false
	for i := range payload.GuardrailRules {
		ids := payload.GuardrailRules[i].VirtualKeyIDs
		if len(ids) == 0 {
			continue
		}
		out := make([]string, 0, len(ids))
		seen := make(map[string]bool, len(ids))
		for _, raw := range ids {
			id := strings.TrimSpace(raw)
			if id == "" {
				changed = true
				continue
			}
			if strings.HasPrefix(id, "sk-uf-") {
				resolved := ""
				if cfg != nil && cfg.ConfigStore != nil {
					if vk, err := cfg.ConfigStore.GetVirtualKeyByValue(ctx, id); err == nil && vk != nil {
						resolved = vk.ID
					}
				}
				switch {
				case resolved != "":
					id = resolved
				case strict:
					return false, fmt.Errorf("guardrail rule %q references an unknown virtual key; use a virtual key id", payload.GuardrailRules[i].Name)
				}
			}
			if id != raw {
				changed = true
			}
			if !seen[id] {
				seen[id] = true
				out = append(out, id)
			} else {
				changed = true
			}
		}
		payload.GuardrailRules[i].VirtualKeyIDs = out
	}
	return changed, nil
}

// migrateGuardrailRuleVKSecrets rewrites legacy rules that stored a raw VK secret.
func migrateGuardrailRuleVKSecrets(ctx context.Context, cfg *Config) {
	if cfg == nil || cfg.GuardrailsConfig == nil {
		return
	}
	changed, _ := NormalizeGuardrailRuleVKs(ctx, cfg, cfg.GuardrailsConfig, false)
	if !changed {
		return
	}
	if err := cfg.PersistGuardrailsConfig(cfg.GuardrailsConfig); err != nil {
		logger.Warn("guardrails: failed to persist rules after rewriting virtual key secrets to ids: %v", err)
		return
	}
	logger.Info("guardrails: rewrote virtual key secrets in rules to ids")
}
