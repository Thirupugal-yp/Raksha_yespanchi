package handlers

import (
	"context"
	"fmt"
	"strings"

	"github.com/gateway/gateway/transports/gateway-http/lib"
)

// normalizeGuardrailRuleVKs makes every rule reference Virtual Keys by id. A raw VK secret
// (sk-uf-...) entered by an admin is resolved to the key's id so the secret is never persisted
// in the guardrails config, and an unknown secret is rejected instead of silently never matching.
func normalizeGuardrailRuleVKs(ctx context.Context, cfg *lib.Config, payload *lib.GuardrailsConfig) error {
	if payload == nil {
		return nil
	}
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
				continue
			}
			if strings.HasPrefix(id, "sk-uf-") {
				if cfg == nil || cfg.ConfigStore == nil {
					return fmt.Errorf("guardrail rule %q references a virtual key by secret; use its id", payload.GuardrailRules[i].Name)
				}
				vk, err := cfg.ConfigStore.GetVirtualKeyByValue(ctx, id)
				if err != nil || vk == nil {
					return fmt.Errorf("guardrail rule %q references an unknown virtual key; use a virtual key id", payload.GuardrailRules[i].Name)
				}
				id = vk.ID
			}
			if !seen[id] {
				seen[id] = true
				out = append(out, id)
			}
		}
		payload.GuardrailRules[i].VirtualKeyIDs = out
	}
	return nil
}
