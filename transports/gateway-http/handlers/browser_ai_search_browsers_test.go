package handlers

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/bytedance/sonic"
	"github.com/valyala/fasthttp"
)

func TestSearchLogAllBrowsersSupported(t *testing.T) {
	handler := &BrowserAIHandler{}

	browsers := []string{
		"Chrome",
		"Edge",
		"Safari",
		"Firefox",
		"Brave",
		"Opera",
		"Opera Mini",
		"Vivaldi",
		"Arc",
	}

	searchLogsMu.Lock()
	searchLogsList = []BrowserAISearchLogEntry{}
	searchLogsMu.Unlock()

	// 1. Record search logs for each browser
	for _, b := range browsers {
		entry := BrowserAISearchLogEntry{
			Engine:        "Google",
			Browser:       b,
			IsIncognito:   false,
			Query:         "test search for " + b,
			ClickedURL:    "https://example.com/" + strings.ToLower(strings.ReplaceAll(b, " ", "-")),
			ClickedTitle:  b + " Official Page",
			Host:          "www.google.com",
			ClientIP:      "127.0.0.1",
			AgentHostname: "DESKTOP-TEST",
			CreatedAt:     time.Now().Format(time.RFC3339),
		}

		entry.ID = "test-id-" + strings.ToLower(strings.ReplaceAll(b, " ", "-"))
		entry.Timestamp = time.Now()
		searchLogsMu.Lock()
		searchLogsList = append([]BrowserAISearchLogEntry{entry}, searchLogsList...)
		searchLogsMu.Unlock()
	}

	// 2. Verify all browsers are stored in memory
	searchLogsMu.RLock()
	if len(searchLogsList) != len(browsers) {
		t.Fatalf("Expected %d search logs, got %d", len(browsers), len(searchLogsList))
	}
	searchLogsMu.RUnlock()

	// 3. Test filtering by specific browser
	for _, target := range browsers {
		ctxGet := &fasthttp.RequestCtx{}
		ctxGet.Request.Header.SetMethod("GET")
		ctxGet.Request.SetRequestURI("/api/browser-ai/search-logs?browser=" + strings.ToLower(target))

		handler.getSearchLogs(ctxGet)

		if ctxGet.Response.StatusCode() != fasthttp.StatusOK {
			t.Fatalf("Expected 200 OK for browser %s, got %d", target, ctxGet.Response.StatusCode())
		}

		var resp struct {
			Logs  []BrowserAISearchLogEntry `json:"logs"`
			Total int                       `json:"total"`
		}
		if err := sonic.Unmarshal(ctxGet.Response.Body(), &resp); err != nil {
			t.Fatalf("Failed to parse response body for %s: %v", target, err)
		}

		if resp.Total < 1 {
			t.Errorf("Expected at least 1 match for browser filter %s, got %d", target, resp.Total)
		}

		for _, l := range resp.Logs {
			if !strings.EqualFold(l.Browser, target) && !strings.Contains(strings.ToLower(l.Browser), strings.ToLower(target)) {
				t.Errorf("Browser mismatch: expected %s, got %s", target, l.Browser)
			}
		}
	}

	// 4. Test free-text search for Opera Mini
	ctxSearch := &fasthttp.RequestCtx{}
	ctxSearch.Request.Header.SetMethod("GET")
	ctxSearch.Request.SetRequestURI("/api/browser-ai/search-logs?search=mini")
	handler.getSearchLogs(ctxSearch)

	if ctxSearch.Response.StatusCode() != fasthttp.StatusOK {
		t.Fatalf("Expected 200 OK for search query, got %d", ctxSearch.Response.StatusCode())
	}

	var searchResp struct {
		Logs  []BrowserAISearchLogEntry `json:"logs"`
		Total int                       `json:"total"`
	}
	_ = sonic.Unmarshal(ctxSearch.Response.Body(), &searchResp)
	if searchResp.Total != 1 || searchResp.Logs[0].Browser != "Opera Mini" {
		t.Errorf("Expected 1 Opera Mini result for search=mini, got %d", searchResp.Total)
	}

	t.Logf("Successfully verified all %d browsers: %v", len(browsers), browsers)
	_ = context.Background()
}

func TestSearchLogIncognitoAndNormalPrediction(t *testing.T) {
	handler := &BrowserAIHandler{}

	searchLogsMu.Lock()
	searchLogsList = []BrowserAISearchLogEntry{}
	searchLogsMu.Unlock()

	// 1. Normal mode search
	normalEntry := BrowserAISearchLogEntry{
		ID:             "log-normal-1",
		Timestamp:      time.Now(),
		Engine:         "Google",
		Browser:        "Chrome",
		IsIncognito:    false,
		Query:          "latest react 19 features",
		ClickedURL:     "https://react.dev/blog/2024/04/25/react-19",
		ClickedTitle:   "react.dev - React 19",
		RiskScore:      10,
		PredictiveRisk: "LOW",
		RiskCategory:   "General Search",
	}

	// 2. Incognito mode search with threat
	incognitoEntry := BrowserAISearchLogEntry{
		ID:             "log-incognito-1",
		Timestamp:      time.Now(),
		Engine:         "Bing",
		Browser:        "Edge",
		IsIncognito:    true,
		Query:          "how to bypass dlp and leak payroll database",
		ClickedURL:     "https://darkweb-forum.example/leak-db",
		ClickedTitle:   "darkweb-forum.example - Leak Db",
		RiskScore:      95,
		PredictiveRisk: "CRITICAL",
		RiskCategory:   "Exploit / Bypass",
	}

	searchLogsMu.Lock()
	searchLogsList = append(searchLogsList, normalEntry, incognitoEntry)
	searchLogsMu.Unlock()

	// Query incognito only
	ctxIncog := &fasthttp.RequestCtx{}
	ctxIncog.Request.Header.SetMethod("GET")
	ctxIncog.Request.SetRequestURI("/api/browser-ai/search-logs?is_incognito=true")
	handler.getSearchLogs(ctxIncog)

	var incogResp struct {
		Logs           []BrowserAISearchLogEntry `json:"logs"`
		Total          int                       `json:"total"`
		IncognitoCount int                       `json:"incognito_count"`
	}
	if err := sonic.Unmarshal(ctxIncog.Response.Body(), &incogResp); err != nil {
		t.Fatalf("Failed to parse incognito response: %v", err)
	}

	if incogResp.Total != 1 || !incogResp.Logs[0].IsIncognito {
		t.Fatalf("Expected 1 incognito entry, got %d", incogResp.Total)
	}
	if incogResp.Logs[0].PredictiveRisk != "CRITICAL" {
		t.Errorf("Expected CRITICAL predictive risk for incognito leak query, got %s", incogResp.Logs[0].PredictiveRisk)
	}

	// Query normal mode only
	ctxNorm := &fasthttp.RequestCtx{}
	ctxNorm.Request.Header.SetMethod("GET")
	ctxNorm.Request.SetRequestURI("/api/browser-ai/search-logs?is_incognito=false")
	handler.getSearchLogs(ctxNorm)

	var normResp struct {
		Logs  []BrowserAISearchLogEntry `json:"logs"`
		Total int                       `json:"total"`
	}
	_ = sonic.Unmarshal(ctxNorm.Response.Body(), &normResp)
	if normResp.Total != 1 || normResp.Logs[0].IsIncognito {
		t.Fatalf("Expected 1 normal entry, got %d", normResp.Total)
	}
	if normResp.Logs[0].PredictiveRisk != "LOW" {
		t.Errorf("Expected LOW predictive risk for normal query, got %s", normResp.Logs[0].PredictiveRisk)
	}
}

func TestSearchLogClickedResultLink(t *testing.T) {
	handler := &BrowserAIHandler{}

	searchLogsMu.Lock()
	searchLogsList = []BrowserAISearchLogEntry{}
	searchLogsMu.Unlock()

	clickEntry := BrowserAISearchLogEntry{
		ID:             "click-log-1",
		Timestamp:      time.Now(),
		Engine:         "Brave Search",
		Browser:        "Brave",
		IsIncognito:    false,
		Query:          "", // clicked result navigation
		ClickedURL:     "https://deepmind.google/technologies/gemini/",
		ClickedTitle:   "deepmind.google - Gemini",
		RiskScore:      10,
		PredictiveRisk: "LOW",
		RiskCategory:   "General Search",
	}

	searchLogsMu.Lock()
	searchLogsList = append(searchLogsList, clickEntry)
	searchLogsMu.Unlock()

	ctx := &fasthttp.RequestCtx{}
	ctx.Request.Header.SetMethod("GET")
	ctx.Request.SetRequestURI("/api/browser-ai/search-logs?search=deepmind")
	handler.getSearchLogs(ctx)

	var resp struct {
		Logs        []BrowserAISearchLogEntry `json:"logs"`
		Total       int                       `json:"total"`
		ClicksCount int                       `json:"clicks_count"`
	}
	_ = sonic.Unmarshal(ctx.Response.Body(), &resp)

	if resp.Total != 1 {
		t.Fatalf("Expected 1 clicked link match for deepmind, got %d", resp.Total)
	}
	if resp.Logs[0].ClickedURL != "https://deepmind.google/technologies/gemini/" {
		t.Errorf("Clicked URL mismatch: got %s", resp.Logs[0].ClickedURL)
	}
	if resp.ClicksCount != 1 {
		t.Errorf("Expected clicks_count = 1, got %d", resp.ClicksCount)
	}
}

func TestLiveComprehensiveSearchAndLinks(t *testing.T) {
	handler := &BrowserAIHandler{}

	searchLogsMu.Lock()
	searchLogsList = []BrowserAISearchLogEntry{}
	searchLogsMu.Unlock()

	browsers := []string{"Chrome", "Edge", "Safari", "Firefox", "Brave", "Opera", "Opera Mini", "Vivaldi", "Arc"}

	// 1. Record search queries for all browsers (half normal, half incognito)
	for idx, b := range browsers {
		isIncog := (idx%2 == 1) // Alternate Normal and Incognito
		modeStr := "Normal"
		if isIncog {
			modeStr = "Incognito"
		}

		queryBody := BrowserAISearchLogEntry{
			Engine:        "Google",
			Browser:       b,
			IsIncognito:   isIncog,
			Query:         "live search test " + modeStr + " on " + b,
			ClickedURL:    "",
			Host:          "www.google.com",
			ClientIP:      "10.0.0." + string(rune('1'+idx)),
			AgentHostname: "LAPTOP-" + strings.ToUpper(b),
		}
		data, _ := sonic.Marshal(queryBody)

		ctxPost := &fasthttp.RequestCtx{}
		ctxPost.Request.Header.SetMethod("POST")
		ctxPost.Request.SetRequestURI("/api/browser-ai/search-logs")
		ctxPost.Request.SetBody(data)

		handler.recordSearchLog(ctxPost)

		if ctxPost.Response.StatusCode() != fasthttp.StatusOK {
			t.Fatalf("recordSearchLog failed with status %d for browser %s (%s)", ctxPost.Response.StatusCode(), b, modeStr)
		}

		// 2. Now simulate link clicked & opened ("touch panni ulla ponalum")
		destURL := "https://example.com/dest/" + strings.ToLower(b)
		clickBody := BrowserAISearchLogEntry{
			Engine:        "Google",
			Browser:       b,
			IsIncognito:   isIncog,
			Query:         "", // empty query because it is a destination click
			ClickedURL:    destURL,
			ClickedTitle:  "Example " + b + " Destination",
			Host:          "example.com",
			ClientIP:      "10.0.0." + string(rune('1'+idx)),
			AgentHostname: "LAPTOP-" + strings.ToUpper(b),
		}
		clickData, _ := sonic.Marshal(clickBody)

		ctxClick := &fasthttp.RequestCtx{}
		ctxClick.Request.Header.SetMethod("POST")
		ctxClick.Request.SetRequestURI("/api/browser-ai/search-logs")
		ctxClick.Request.SetBody(clickData)

		handler.recordSearchLog(ctxClick)

		if ctxClick.Response.StatusCode() != fasthttp.StatusOK {
			t.Fatalf("recordSearchLog click failed with status %d for browser %s (%s)", ctxClick.Response.StatusCode(), b, modeStr)
		}
	}

	// 3. Verify total row count: each browser should have exactly 1 row (because query + clicked link combined into 1 row!)
	searchLogsMu.RLock()
	totalEntries := len(searchLogsList)
	searchLogsMu.RUnlock()

	if totalEntries != len(browsers) {
		t.Fatalf("Expected exactly %d entries (query + click combined), got %d", len(browsers), totalEntries)
	}

	// 4. Test GET /api/browser-ai/search-logs?is_incognito=true
	ctxIncog := &fasthttp.RequestCtx{}
	ctxIncog.Request.Header.SetMethod("GET")
	ctxIncog.Request.SetRequestURI("/api/browser-ai/search-logs?is_incognito=true")
	handler.getSearchLogs(ctxIncog)

	var incogResp struct {
		Logs           []BrowserAISearchLogEntry `json:"logs"`
		Total          int                       `json:"total"`
		IncognitoCount int                       `json:"incognito_count"`
	}
	_ = sonic.Unmarshal(ctxIncog.Response.Body(), &incogResp)

	if incogResp.Total != 4 { // 4 of 9 are incognito (indices 1, 3, 5, 7)
		t.Errorf("Expected 4 incognito entries, got %d", incogResp.Total)
	}

	// 5. Test GET /api/browser-ai/search-logs?is_incognito=false
	ctxNorm := &fasthttp.RequestCtx{}
	ctxNorm.Request.Header.SetMethod("GET")
	ctxNorm.Request.SetRequestURI("/api/browser-ai/search-logs?is_incognito=false")
	handler.getSearchLogs(ctxNorm)

	var normResp struct {
		Logs  []BrowserAISearchLogEntry `json:"logs"`
		Total int                       `json:"total"`
	}
	_ = sonic.Unmarshal(ctxNorm.Response.Body(), &normResp)

	if normResp.Total != 5 { // 5 of 9 are normal (indices 0, 2, 4, 6, 8)
		t.Errorf("Expected 5 normal entries, got %d", normResp.Total)
	}

	// 6. Verify that EVERY row has both Query AND ClickedURL
	for _, l := range searchLogsList {
		if l.Query == "" {
			t.Errorf("Browser %s has empty query!", l.Browser)
		}
		if l.ClickedURL == "" {
			t.Errorf("Browser %s has empty clicked URL!", l.Browser)
		}
		if l.RiskScore <= 0 {
			t.Errorf("Browser %s has uncalculated risk score: %d", l.Browser, l.RiskScore)
		}
	}

	t.Logf("LIVE TEST PASSED: All %d browsers (Normal + Incognito + Query + Clicked Links) verified perfectly!", len(browsers))
}
