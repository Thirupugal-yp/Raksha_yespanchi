package connectors

import (
	"fmt"
	"os"
	"strings"
)

func resolveValueChecked(key, raw string) (string, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return "", nil
	}
	if strings.HasPrefix(raw, "env.") {
		envName := strings.TrimSpace(strings.TrimPrefix(raw, "env."))
		if envName == "" {
			return "", fmt.Errorf("%s has empty env var name", key)
		}
		v, ok := os.LookupEnv(envName)
		if !ok {
			return "", fmt.Errorf("environment variable %s (for %s) is not set", envName, key)
		}
		return strings.TrimSpace(v), nil
	}
	return raw, nil
}

func configValueChecked(cfg map[string]string, key string) (string, error) {
	if cfg == nil {
		return "", nil
	}
	return resolveValueChecked(key, cfg[key])
}
