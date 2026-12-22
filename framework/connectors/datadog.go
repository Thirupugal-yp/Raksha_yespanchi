package connectors

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/core/schemas"
)

var datadogHTTPClient = &http.Client{Timeout: exportTimeout}

func exportDatadog(ctx context.Context, cfg Settings, trace *schemas.Trace) error {
	return sendDatadog(ctx, cfg, func(service string) any {
		return []map[string]any{{
			"ddsource":   "gateway",
			"service":    service,
			"message":    "gateway inference trace",
			"status":     "info",
			"trace_id":   trace.TraceID,
			"attributes": traceEvent(trace),
		}}
	})
}

func testDatadog(ctx context.Context, cfg Settings) error {
	testCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	return sendDatadog(testCtx, cfg, func(service string) any {
		return []map[string]any{{
			"ddsource": "gateway",
			"service":  service,
			"message":  "gateway connector test",
			"status":   "info",
		}}
	})
}

func sendDatadog(ctx context.Context, cfg Settings, buildPayload func(service string) any) error {
	apiKey, err := configValueChecked(cfg.Config, "api_key")
	if err != nil {
		return err
	}
	if apiKey == "" {
		return fmt.Errorf("datadog api_key is required")
	}
	site, err := configValueChecked(cfg.Config, "site")
	if err != nil {
		return err
	}
	site = strings.TrimPrefix(site, "https://")
	site = strings.TrimPrefix(site, "http://")
	site = strings.TrimRight(site, "/")
	if site == "" {
		site = "datadoghq.com"
	}
	service, err := configValueChecked(cfg.Config, "service")
	if err != nil {
		return err
	}
	if service == "" {
		service = "gateway"
	}
	payload, err := sonic.Marshal(buildPayload(service))
	if err != nil {
		return err
	}
	url := fmt.Sprintf("https://http-intake.logs.%s/api/v2/logs", site)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("DD-API-KEY", apiKey)
	resp, err := datadogHTTPClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("datadog intake returned %d: %s", resp.StatusCode, strings.TrimSpace(string(body)))
	}
	return nil
}
