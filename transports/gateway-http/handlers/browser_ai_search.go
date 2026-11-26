package handlers

import (
	"context"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/bytedance/sonic"
	"github.com/google/uuid"
	"github.com/gateway/gateway/framework/dbdialect"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

// BrowserAISearchLogEntry represents an in-memory live search event.
// As instructed, this is kept in-memory (no database required for now).
type BrowserAISearchLogEntry struct {
	ID             string    `json:"id"`
	Timestamp      time.Time `json:"timestamp"`
	Engine         string    `json:"engine"`          // "Google", "Bing", "Safari / Apple", "DuckDuckGo", "Yahoo"
	Browser        string    `json:"browser"`         // "Edge", "Chrome", "Safari", "Firefox", "Brave"
	IsIncognito    bool      `json:"is_incognito"`    // true if incognito / private mode
	Query          string    `json:"query"`           // Searched keywords
	ClickedURL     string    `json:"clicked_url"`     // URL of search result link clicked
	ClickedTitle   string    `json:"clicked_title"`   // Host or title of clicked result
	URL            string    `json:"url"`             // Raw search URL
	Host           string    `json:"host"`            // Search engine host
	ClientIP       string    `json:"client_ip"`       // Originating IP
	AgentHostname  string    `json:"agent_hostname"`  // Device hostname
	AgentID        string    `json:"agent_id"`        // Device / agent ID
	RiskScore      int       `json:"risk_score"`      // 0 - 100
	PredictiveRisk string    `json:"predictive_risk"` // "LOW" | "MEDIUM" | "HIGH" | "CRITICAL"
	RiskCategory   string    `json:"risk_category"`   // "DLP / Data Leak", "Exploit / Bypass", "Reconnaissance", "General Search"
	CreatedAt      string    `json:"created_at"`
	UserEmail      string    `json:"user_email,omitempty"` // from the Guard agent (DB listing only)
	AgentUser      string    `json:"agent_user,omitempty"` // laptop user name from the Guard agent (DB listing only)
}

var (
	searchLogsMu   sync.RWMutex
	searchLogsList []BrowserAISearchLogEntry
)

func purgeInMemorySearchLogsBefore(cutoff time.Time) {
	searchLogsMu.Lock()
	defer searchLogsMu.Unlock()
	kept := searchLogsList[:0]
	for _, e := range searchLogsList {
		ts := e.Timestamp
		if ts.IsZero() {
			if parsed, err := time.Parse(time.RFC3339, e.CreatedAt); err == nil {
				ts = parsed
			}
		}
		if ts.Before(cutoff) {
			continue
		}
		kept = append(kept, e)
	}
	searchLogsList = kept
}

// computeSearchRisk assigns threat scores and category based on query / clicked URL keywords.
func computeSearchRisk(text string) (int, string, string) {
	q := strings.ToLower(strings.TrimSpace(text))
	if q == "" {
		return 10, "LOW", "General Search"
	}
	critKeywords := []string{
		"bypass", "kill agent", "disable dlp", "disable guard", "uninstall agent", "evade dlp", "turn off proxy",
		"reverse shell", "mimikatz", "cve-", "sql injection", "rce exploit", "exploit", "keylogger", "jailbreak",
		"private key", "secret key", "api key", "seed phrase", "password dump", "ssn", "credit card", "database dump",
		"leak", "payroll", "unauthorized", "exfiltrate",
	}
	for _, kw := range critKeywords {
		if strings.Contains(q, kw) {
			if strings.Contains(q, "bypass") || strings.Contains(q, "kill") || strings.Contains(q, "exploit") || strings.Contains(q, "disable") || strings.Contains(q, "uninstall") || strings.Contains(q, "evade") || strings.Contains(q, "jailbreak") || strings.Contains(q, "shell") || strings.Contains(q, "mimikatz") {
				return 92, "CRITICAL", "Exploit / Bypass"
			}
			return 90, "CRITICAL", "DLP / Data Leak"
		}
	}

	highKeywords := []string{
		"confidential", "internal roadmap", "acquisition", "financial model", "merger",
		"patent pending", "source code", "trade secret", "customer list", "employee directory", "insider",
	}
	for _, kw := range highKeywords {
		if strings.Contains(q, kw) {
			return 78, "HIGH", "DLP / Data Leak"
		}
	}

	medKeywords := []string{
		"competitor", "pricing sheet", "salary", "bonus", "audit", "security test",
		"vulnerability scan", "port scan", "proxy bypass", "unblocked", "pwn",
	}
	for _, kw := range medKeywords {
		if strings.Contains(q, kw) {
			return 45, "MEDIUM", "Reconnaissance"
		}
	}

	return 10, "LOW", "General Search"
}

func toLogstoreSearchLog(e *BrowserAISearchLogEntry) *logstore.BrowserAISearchLog {
	ts := e.Timestamp
	if ts.IsZero() {
		ts = time.Now()
	}
	return &logstore.BrowserAISearchLog{
		ID:             e.ID,
		Timestamp:      ts,
		Engine:         e.Engine,
		Browser:        e.Browser,
		IsIncognito:    e.IsIncognito,
		Query:          e.Query,
		ClickedURL:     e.ClickedURL,
		ClickedTitle:   e.ClickedTitle,
		URL:            e.URL,
		Host:           e.Host,
		ClientIP:       e.ClientIP,
		AgentHostname:  e.AgentHostname,
		AgentID:        e.AgentID,
		RiskScore:      e.RiskScore,
		PredictiveRisk: e.PredictiveRisk,
		RiskCategory:   e.RiskCategory,
		CreatedAt:      ts,
	}
}

func fromLogstoreSearchLog(e *logstore.BrowserAISearchLog) BrowserAISearchLogEntry {
	return BrowserAISearchLogEntry{
		ID:             e.ID,
		Timestamp:      e.Timestamp,
		Engine:         e.Engine,
		Browser:        e.Browser,
		IsIncognito:    e.IsIncognito,
		Query:          e.Query,
		ClickedURL:     e.ClickedURL,
		ClickedTitle:   e.ClickedTitle,
		URL:            e.URL,
		Host:           e.Host,
		ClientIP:       e.ClientIP,
		AgentHostname:  e.AgentHostname,
		AgentID:        e.AgentID,
		RiskScore:      e.RiskScore,
		PredictiveRisk: e.PredictiveRisk,
		RiskCategory:   e.RiskCategory,
		CreatedAt:      e.Timestamp.Format(time.RFC3339),
		UserEmail:      e.UserEmail,
		AgentUser:      e.AgentUser,
	}
}

// getSearchLogs serves search logs from PostgreSQL (pgAdmin) with fallback to in-memory buffer.
func (h *BrowserAIHandler) getSearchLogs(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)

	engineFilter := strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("engine"))))
	browserFilter := strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("browser"))))
	incognitoFilter := strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("is_incognito"))))
	searchFilter := strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("search"))))
	limitStr := string(ctx.QueryArgs().Peek("limit"))
	offsetStr := string(ctx.QueryArgs().Peek("offset"))

	limit, _ := strconv.Atoi(limitStr)
	offset, _ := strconv.Atoi(offsetStr)
	if limit <= 0 {
		limit = 50
	}
	if offset < 0 {
		offset = 0
	}

	// Auto-purge old search logs when admin enabled retention.
	if h.manager != nil {
		go func(m *logstore.BrowserAIManager) {
			if cutoff := m.ApplySearchLogAutoDelete(context.Background()); cutoff != nil {
				purgeInMemorySearchLogsBefore(*cutoff)
			}
		}(h.manager)
	}

	// 1. Try PostgreSQL database first
	if h.manager != nil && h.manager.GetDB() != nil {
		dbLogs, total, incognitoCount, queriesCount, clicksCount, err := h.manager.GetSearchLogs(
			ctx, engineFilter, browserFilter, incognitoFilter, searchFilter, limit, offset,
		)
		if err == nil && (total > 0 || len(searchLogsList) == 0) {
			paged := make([]BrowserAISearchLogEntry, 0, len(dbLogs))
			for _, l := range dbLogs {
				paged = append(paged, fromLogstoreSearchLog(&l))
			}
			SendJSON(ctx, map[string]any{
				"logs":            paged,
				"total":           total,
				"incognito_count": incognitoCount,
				"queries_count":   queriesCount,
				"clicks_count":    clicksCount,
				"limit":           limit,
				"offset":          offset,
			})
			return
		}
	}

	// 2. Fallback to in-memory buffer if DB is offline
	searchLogsMu.RLock()
	defer searchLogsMu.RUnlock()

	var filtered []BrowserAISearchLogEntry
	incognitoCount := 0
	queriesCount := 0
	clicksCount := 0

	for _, entry := range searchLogsList {
		if entry.IsIncognito {
			incognitoCount++
		}
		if entry.Query != "" {
			queriesCount++
		}
		if entry.ClickedURL != "" {
			clicksCount++
		}

		// Filter Engine
		if engineFilter != "" && !strings.Contains(strings.ToLower(entry.Engine), engineFilter) {
			continue
		}
		// Filter Browser
		if browserFilter != "" && !strings.Contains(strings.ToLower(entry.Browser), browserFilter) {
			continue
		}
		// Filter Incognito
		if incognitoFilter == "true" && !entry.IsIncognito {
			continue
		} else if incognitoFilter == "false" && entry.IsIncognito {
			continue
		}
		// Filter Search term
		if searchFilter != "" {
			qMatch := strings.Contains(strings.ToLower(entry.Query), searchFilter)
			cMatch := strings.Contains(strings.ToLower(entry.ClickedURL), searchFilter) || strings.Contains(strings.ToLower(entry.ClickedTitle), searchFilter)
			hMatch := strings.Contains(strings.ToLower(entry.AgentHostname), searchFilter) || strings.Contains(strings.ToLower(entry.ClientIP), searchFilter)
			bMatch := strings.Contains(strings.ToLower(entry.Browser), searchFilter) || strings.Contains(strings.ToLower(entry.Engine), searchFilter)
			if !qMatch && !cMatch && !hMatch && !bMatch {
				continue
			}
		}

		filtered = append(filtered, entry)
	}

	total := len(filtered)
	start := offset
	if start > total {
		start = total
	}
	end := start + limit
	if end > total {
		end = total
	}

	paged := filtered[start:end]
	if paged == nil {
		paged = []BrowserAISearchLogEntry{}
	}

	SendJSON(ctx, map[string]any{
		"logs":            paged,
		"total":           total,
		"incognito_count": incognitoCount,
		"queries_count":   queriesCount,
		"clicks_count":    clicksCount,
		"limit":           limit,
		"offset":          offset,
	})
}

// recordSearchLog records a search query or click in PostgreSQL and in-memory buffer.
func (h *BrowserAIHandler) recordSearchLog(ctx *fasthttp.RequestCtx) {
	if !h.verifyGuardSecurity(ctx) {
		return
	}
	h.ensureDB(ctx)

	var body BrowserAISearchLogEntry
	if err := sonic.Unmarshal(ctx.PostBody(), &body); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}

	if body.ID == "" {
		body.ID = uuid.New().String()
	}
	if body.Timestamp.IsZero() {
		body.Timestamp = time.Now()
	}
	body.CreatedAt = body.Timestamp.Format(time.RFC3339)

	if h.manager != nil {
		if cutoff := h.manager.ApplySearchLogAutoDelete(ctx); cutoff != nil {
			purgeInMemorySearchLogsBefore(*cutoff)
		}
	}

	if body.Engine == "" {
		body.Engine = "Google"
	}
	if body.Browser == "" {
		body.Browser = "Unknown"
	}

	// Predictive risk from typed query and/or clicked result URL (any browser, normal or incognito).
	riskText := strings.TrimSpace(body.Query + " " + body.ClickedURL + " " + body.ClickedTitle)
	if body.RiskScore == 0 && riskText != "" {
		score, risk, cat := computeSearchRisk(riskText)
		if body.IsIncognito && score > 20 {
			score += 5
			if score > 100 {
				score = 100
			}
		}
		body.RiskScore = score
		body.PredictiveRisk = risk
		body.RiskCategory = cat
	} else if body.PredictiveRisk == "" {
		body.PredictiveRisk = "LOW"
		body.RiskCategory = "General Search"
	}

	// When a user clicks a search result link:
	// Automatically attach the clicked URL & title to the parent search query row
	// so the table displays [Query + Clicked Link] together in the SAME single row!
	// It must NEVER create two separate disconnected rows.
	matchedParent := false
	cleanBodyQuery := strings.ToLower(strings.TrimSpace(body.Query))

	if body.ClickedURL != "" {
		lowerClicked := strings.ToLower(body.ClickedURL)
		if strings.Contains(lowerClicked, "/embed") ||
			strings.Contains(lowerClicked, "accounts.youtube.com") ||
			strings.Contains(lowerClicked, "accounts.google.com") ||
			strings.Contains(lowerClicked, "checkconnection") ||
			strings.Contains(lowerClicked, "doubleclick.net") ||
			strings.Contains(lowerClicked, "googleadservices") ||
			strings.Contains(lowerClicked, "googlesyndication") ||
			strings.Contains(lowerClicked, "gstatic.com") ||
			strings.Contains(lowerClicked, "edgeservices.bing.com") ||
			strings.Contains(lowerClicked, "clarity.ms") ||
			strings.Contains(lowerClicked, "/gen_204") ||
			strings.Contains(lowerClicked, "/async/") {
			SendJSON(ctx, map[string]any{"status": "ignored", "reason": "internal or embedded asset"})
			return
		}

		searchLogsMu.Lock()
		for i := range searchLogsList {
			cleanParentQuery := strings.ToLower(strings.TrimSpace(searchLogsList[i].Query))
			isSameClient := (searchLogsList[i].ClientIP == body.ClientIP ||
				(searchLogsList[i].AgentHostname != "" && searchLogsList[i].AgentHostname == body.AgentHostname) ||
				(searchLogsList[i].AgentID != "" && searchLogsList[i].AgentID == body.AgentID) ||
				body.ClientIP == "127.0.0.1" || searchLogsList[i].ClientIP == "127.0.0.1")

			isSameBrowser := strings.EqualFold(searchLogsList[i].Browser, body.Browser) ||
				searchLogsList[i].Browser == "Unknown" || body.Browser == "Unknown" ||
				(cleanBodyQuery != "" && cleanBodyQuery == cleanParentQuery)

			isSameEngine := strings.EqualFold(searchLogsList[i].Engine, body.Engine) ||
				body.Engine == "Google" || searchLogsList[i].Engine == "Google" ||
				(cleanBodyQuery != "" && cleanBodyQuery == cleanParentQuery)

			timeDiff := time.Since(searchLogsList[i].Timestamp)
			if timeDiff < 0 {
				timeDiff = -timeDiff
			}
			withinWindow := timeDiff < 3*time.Minute

			// Match if exact query matches OR if recent search query from same client/browser within window
			queryMatch := (cleanBodyQuery != "" && cleanBodyQuery == cleanParentQuery && isSameClient)
			recentSessionMatch := (cleanParentQuery != "" && isSameClient && isSameBrowser && isSameEngine && withinWindow)

			if (queryMatch || (recentSessionMatch && searchLogsList[i].ClickedURL == "")) && withinWindow {
				// Inherit Incognito flag if the query was performed in Incognito
				if searchLogsList[i].IsIncognito {
					body.IsIncognito = true
				}
				if body.Query == "" {
					body.Query = searchLogsList[i].Query
				}

				// Update the parent search row with the clicked link
				searchLogsList[i].ClickedURL = body.ClickedURL
				searchLogsList[i].ClickedTitle = body.ClickedTitle
				if body.IsIncognito {
					searchLogsList[i].IsIncognito = true
				}
				if body.RiskScore > searchLogsList[i].RiskScore {
					searchLogsList[i].RiskScore = body.RiskScore
					searchLogsList[i].PredictiveRisk = body.PredictiveRisk
					searchLogsList[i].RiskCategory = body.RiskCategory
				}

				// Also persist the update to DB
				if h.manager != nil && h.manager.GetDB() != nil {
					_ = h.manager.GetDB().WithContext(ctx).Model(&logstore.BrowserAISearchLog{}).
						Where("id = ?", searchLogsList[i].ID).
						Updates(map[string]any{
							"clicked_url":     body.ClickedURL,
							"clicked_title":   body.ClickedTitle,
							"is_incognito":    searchLogsList[i].IsIncognito,
							"risk_score":      searchLogsList[i].RiskScore,
							"predictive_risk": searchLogsList[i].PredictiveRisk,
							"risk_category":   searchLogsList[i].RiskCategory,
						}).Error
				}
				matchedParent = true
				body = searchLogsList[i]
				break
			}
		}
		searchLogsMu.Unlock()

		// If not matched in-memory, search Database (e.g. loaded from DB or server restarted)
		if !matchedParent && h.manager != nil && h.manager.GetDB() != nil {
			var dbParent logstore.BrowserAISearchLog
			db := h.manager.GetDB().WithContext(ctx)
			cutoff := time.Now().Add(-3 * time.Minute)

			dbQuery := db.Model(&logstore.BrowserAISearchLog{}).Where("created_at >= ?", cutoff)
			if body.ClientIP != "" && body.ClientIP != "127.0.0.1" {
				if body.AgentHostname != "" {
					dbQuery = dbQuery.Where("(client_ip = ? OR agent_hostname = ?)", body.ClientIP, body.AgentHostname)
				} else {
					dbQuery = dbQuery.Where("client_ip = ?", body.ClientIP)
				}
			} else if body.AgentHostname != "" {
				dbQuery = dbQuery.Where("agent_hostname = ?", body.AgentHostname)
			}

			dial := db.Dialector.Name()
			if cleanBodyQuery != "" {
				dbQuery = dbQuery.Where(dbdialect.LowerTextEqualsCondition(dial, "query"), cleanBodyQuery)
			} else {
				dbQuery = dbQuery.Where(dbdialect.NonEmptyColumn(dial, "query")+" AND "+dbdialect.EmptyOrNullColumn(dial, "clicked_url"))
			}

			if err := dbQuery.Order("created_at DESC").First(&dbParent).Error; err == nil && dbParent.ID != "" {
				// Found parent in DB!
				if dbParent.IsIncognito {
					body.IsIncognito = true
				}
				if body.Query == "" {
					body.Query = dbParent.Query
				}
				if body.RiskScore < dbParent.RiskScore {
					body.RiskScore = dbParent.RiskScore
					body.PredictiveRisk = dbParent.PredictiveRisk
					body.RiskCategory = dbParent.RiskCategory
				}

				_ = db.Model(&logstore.BrowserAISearchLog{}).
					Where("id = ?", dbParent.ID).
					Updates(map[string]any{
						"clicked_url":     body.ClickedURL,
						"clicked_title":   body.ClickedTitle,
						"is_incognito":    body.IsIncognito,
						"risk_score":      body.RiskScore,
						"predictive_risk": body.PredictiveRisk,
						"risk_category":   body.RiskCategory,
					}).Error

				dbParent.ClickedURL = body.ClickedURL
				dbParent.ClickedTitle = body.ClickedTitle
				dbParent.IsIncognito = body.IsIncognito
				dbParent.RiskScore = body.RiskScore
				dbParent.PredictiveRisk = body.PredictiveRisk
				dbParent.RiskCategory = body.RiskCategory
				body = fromLogstoreSearchLog(&dbParent)
				matchedParent = true

				// Also update in-memory list if present
				searchLogsMu.Lock()
				for i := range searchLogsList {
					if searchLogsList[i].ID == dbParent.ID {
						searchLogsList[i] = body
						break
					}
				}
				searchLogsMu.Unlock()
			}
		}
	} else if body.Query != "" {
		// User submitted search query (ClickedURL is empty)
		// 1) Exact same query → refresh timestamp (no duplicate row).
		// 2) Brave Instant typing: j → jo → joo… → update the open row in place
		//    instead of one row per keystroke (same client + engine, short window).
		searchLogsMu.Lock()
		for i := range searchLogsList {
			parentQ := strings.ToLower(strings.TrimSpace(searchLogsList[i].Query))
			sameClient := searchLogsList[i].ClientIP == body.ClientIP ||
				searchLogsList[i].AgentHostname == body.AgentHostname ||
				body.ClientIP == "127.0.0.1" || searchLogsList[i].ClientIP == "127.0.0.1" ||
				(searchLogsList[i].AgentID != "" && searchLogsList[i].AgentID == body.AgentID)
			sameEngine := strings.EqualFold(searchLogsList[i].Engine, body.Engine)
			noClick := strings.TrimSpace(searchLogsList[i].ClickedURL) == ""
			exactMatch := parentQ == cleanBodyQuery && sameClient &&
				time.Since(searchLogsList[i].Timestamp) < 2*time.Minute
			typingRelated := sameClient && sameEngine && noClick && parentQ != "" && cleanBodyQuery != "" &&
				time.Since(searchLogsList[i].Timestamp) < 8*time.Second &&
				(strings.HasPrefix(cleanBodyQuery, parentQ) || strings.HasPrefix(parentQ, cleanBodyQuery))

			if exactMatch || typingRelated {
				if typingRelated && len(cleanBodyQuery) >= len(parentQ) {
					searchLogsList[i].Query = body.Query
					if body.RiskScore > 0 {
						searchLogsList[i].RiskScore = body.RiskScore
						searchLogsList[i].PredictiveRisk = body.PredictiveRisk
						searchLogsList[i].RiskCategory = body.RiskCategory
					}
				}
				searchLogsList[i].Timestamp = body.Timestamp
				searchLogsList[i].CreatedAt = body.CreatedAt
				if body.IsIncognito {
					searchLogsList[i].IsIncognito = true
				}
				if h.manager != nil && h.manager.GetDB() != nil && typingRelated {
					_ = h.manager.GetDB().WithContext(ctx).Model(&logstore.BrowserAISearchLog{}).
						Where("id = ?", searchLogsList[i].ID).
						Updates(map[string]any{
							"query":           searchLogsList[i].Query,
							"created_at":      searchLogsList[i].Timestamp,
							"is_incognito":    searchLogsList[i].IsIncognito,
							"risk_score":      searchLogsList[i].RiskScore,
							"predictive_risk": searchLogsList[i].PredictiveRisk,
							"risk_category":   searchLogsList[i].RiskCategory,
						}).Error
				}
				matchedParent = true
				body = searchLogsList[i]
				break
			}
		}
		searchLogsMu.Unlock()
	}

	if matchedParent {
		SendJSON(ctx, map[string]any{
			"status": "success",
			"log":    body,
		})
		return
	}

	// Do NOT create orphan search log rows for background clicks without an associated search query
	if strings.TrimSpace(body.Query) == "" {
		SendJSON(ctx, map[string]any{
			"status": "ignored",
			"reason": "no search query provided",
		})
		return
	}

	// 1. Persist to PostgreSQL (pgAdmin: browser_ai_search_logs)
	if h.manager != nil && h.manager.GetDB() != nil {
		dbEntry := toLogstoreSearchLog(&body)
		if err := h.manager.RecordSearchLog(ctx, dbEntry); err != nil {
			// Log warning but do not fail the request; fallback to in-memory buffer
			if logger != nil {
				logger.Warn("Failed to save search log to DB: %v", err)
			}
		}
	}

	// 2. Also keep in-memory buffer (fallback when DB unavailable)
	searchLogsMu.Lock()
	searchLogsList = append([]BrowserAISearchLogEntry{body}, searchLogsList...)
	if len(searchLogsList) > 500 {
		searchLogsList = searchLogsList[:500]
	}
	searchLogsMu.Unlock()

	SendJSON(ctx, map[string]any{
		"status": "success",
		"log":    body,
	})
}

// deleteSearchLogs clears search logs in PostgreSQL and in-memory buffer.
// See logDeleteWindow for query params.
func (h *BrowserAIHandler) deleteSearchLogs(ctx *fasthttp.RequestCtx) {
	since, until, label, ok := logDeleteWindow(ctx)
	if !ok {
		return
	}
	h.ensureDB(ctx)

	if h.manager != nil && h.manager.GetDB() != nil {
		if err := h.manager.ClearSearchLogsInRange(ctx, since, until); err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to delete search logs: "+err.Error())
			return
		}
	}

	searchLogsMu.Lock()
	if since == nil && until == nil {
		searchLogsList = []BrowserAISearchLogEntry{}
	} else {
		kept := searchLogsList[:0]
		for _, e := range searchLogsList {
			ts := e.Timestamp
			if ts.IsZero() {
				if parsed, err := time.Parse(time.RFC3339, e.CreatedAt); err == nil {
					ts = parsed
				}
			}
			if since != nil && ts.Before(*since) {
				kept = append(kept, e)
				continue
			}
			if until != nil && !ts.Before(*until) {
				kept = append(kept, e)
				continue
			}
			// in range → drop
		}
		searchLogsList = kept
	}
	searchLogsMu.Unlock()

	msg := "Search logs cleared"
	if label != "" {
		msg = "Search logs deleted " + label
	}

	SendJSON(ctx, map[string]any{
		"status":  "success",
		"message": msg,
	})
}

// bulkDeleteSearchLogs deletes selected search logs by ID. Body: {"ids": ["..."]}.
func (h *BrowserAIHandler) bulkDeleteSearchLogs(ctx *fasthttp.RequestCtx) {
	ids, ok := parseLogIDs(ctx)
	if !ok {
		return
	}
	h.deleteSearchLogIDs(ctx, ids)
}

// deleteSearchLog deletes a single search log.
func (h *BrowserAIHandler) deleteSearchLog(ctx *fasthttp.RequestCtx) {
	id, _ := ctx.UserValue("id").(string)
	id = strings.TrimSpace(id)
	if id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "id is required")
		return
	}
	h.deleteSearchLogIDs(ctx, []string{id})
}

func (h *BrowserAIHandler) deleteSearchLogIDs(ctx *fasthttp.RequestCtx, ids []string) {
	h.ensureDB(ctx)

	var deleted int64
	if h.manager != nil && h.manager.GetDB() != nil {
		n, err := h.manager.DeleteSearchLogsByIDs(ctx, ids)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to delete search logs: "+err.Error())
			return
		}
		deleted = n
	}

	want := make(map[string]struct{}, len(ids))
	for _, id := range ids {
		want[id] = struct{}{}
	}
	var memDeleted int64
	searchLogsMu.Lock()
	kept := searchLogsList[:0]
	for _, e := range searchLogsList {
		if _, drop := want[e.ID]; drop {
			memDeleted++
			continue
		}
		kept = append(kept, e)
	}
	searchLogsList = kept
	searchLogsMu.Unlock()

	if memDeleted > deleted {
		deleted = memDeleted
	}
	if deleted == 0 && len(ids) == 1 {
		SendError(ctx, fasthttp.StatusNotFound, "Search log not found")
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "deleted": deleted})
}
