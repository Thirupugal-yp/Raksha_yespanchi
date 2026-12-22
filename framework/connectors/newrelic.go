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

var newRelicHTTPClient = &http.Client{Timeout: exportTimeout}

func exportNewRelic(ctx context.Context, cfg Settings, trace *schemas.Trace) error {
	return sendNewRelic(ctx, cfg, traceEvent(trace))
}

func testNewRelic(ctx context.Context, cfg Settings) error {
	return sendNewRelic(ctx, cfg, map[string]any{
		"message": "gateway connector test",
		"source":  "gateway",
	})
}

func sendNewRelic(ctx context.Context, cfg Settings, attributes map[string]any) error {
	apiKey, err := configValueChecked(cfg.Config, "api_key")
	if err != nil {
		return err
	}
	if apiKey == "" {
		return fmt.Errorf("new relic api_key is required")
	}
	accountID, err := configValueChecked(cfg.Config, "account_id")
	if err != nil {
		return err
	}
	if accountID == "" {
		return fmt.Errorf("new relic account_id is required")
	}
	region, err := configValueChecked(cfg.Config, "region")
	if err != nil {
		return err
	}
	var host string
	switch strings.ToUpper(region) {
	case "", "US":
		host = "log-api.newrelic.com"
	case "EU":
		host = "log-api.eu.newrelic.com"
	default:
		return fmt.Errorf("invalid new relic region %q: must be US or EU", region)
	}
	service, err := configValueChecked(cfg.Config, "service")
	if err != nil {
		return err
	}
	if service == "" {
		service = "gateway"
	}
	payload, err := sonic.Marshal([]map[string]any{{
		"common": map[string]any{
			"attributes": map[string]any{
				"account_id": accountID,
				"service":    service,
				"source":     "gateway",
			},
		},
		"logs": []map[string]any{{
			"timestamp":  time.Now().UnixMilli(),
			"message":    "gateway inference trace",
			"attributes": attributes,
		}},
	}})
	if err != nil {
		return err
	}
	url := fmt.Sprintf("https://%s/log/v1", host)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Api-Key", apiKey)
	resp, err := newRelicHTTPClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("new relic returned %d: %s", resp.StatusCode, strings.TrimSpace(string(body)))
	}
	return nil
}
