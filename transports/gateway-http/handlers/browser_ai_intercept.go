package handlers

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/framework/featureflags"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

type promptDedupeCacheEntry struct {
	responseBytes []byte
	timestamp     time.Time
	sendID        string
}

const (
	// Same-send browser/proxy packet retry (ChatGPT often re-fires within ~0.5s).
	promptPacketRetryWindow = 500 * time.Millisecond
	// Extension row can land after the proxy already wrote the same send.
	promptCrossSourceWindow = 3 * time.Second
	// Same eval_id / send_id is always the same send.
	promptSameSendWindow = 15 * time.Second
)

var (
	promptDedupeLock sync.RWMutex
	promptDedupeMap  = make(map[string]promptDedupeCacheEntry)
)

func cleanPromptForDedupe(prompt string) string {
	var b strings.Builder
	for _, r := range prompt {
		if (r >= 0x200B && r <= 0x200F) || (r >= 0x202A && r <= 0x202E) || (r >= 0x2060 && r <= 0x206F) || r == 0xFEFF {
			continue
		}
		if r == 0x00A0 {
			b.WriteRune(' ')
			continue
		}
		b.WriteRune(r)
	}
	p := strings.TrimSpace(b.String())
	p = strings.Join(strings.Fields(p), " ")
	if len(p) > 250 {
		p = p[:250]
	}
	return strings.ToLower(p)
}

func getDedupeKeys(agentID, clientIP, platform, prompt string) []string {
	cp := cleanPromptForDedupe(prompt)
	if cp == "" {
		return nil
	}
	h := sha256.Sum256([]byte(cp))
	hashStr := fmt.Sprintf("%x", h[:16])
	plat := strings.ToLower(strings.TrimSpace(platform))
	if strings.Contains(plat, "copilot") {
		plat = "copilot"
	} else if strings.Contains(plat, "chatgpt") || strings.Contains(plat, "openai") {
		plat = "chatgpt"
	} else if strings.Contains(plat, "claude") || strings.Contains(plat, "anthropic") {
		plat = "claude"
	} else if strings.Contains(plat, "gemini") || strings.Contains(plat, "google") {
		plat = "gemini"
	}

	var keys []string
	aid := strings.TrimSpace(agentID)
	cip := strings.TrimSpace(clientIP)
	if aid != "" {
		keys = append(keys, fmt.Sprintf("aid:%s:%s:%s", aid, plat, hashStr))
		keys = append(keys, fmt.Sprintf("aid:%s:%s", aid, hashStr))
	}
	if cip != "" {
		keys = append(keys, fmt.Sprintf("ip:%s:%s:%s", cip, plat, hashStr))
		keys = append(keys, fmt.Sprintf("ip:%s:%s", cip, hashStr))
	}
	keys = append(keys, fmt.Sprintf("p:%s:%s", plat, hashStr))
	return keys
}

func promptSendID(metadata map[string]any) string {
	if metadata == nil {
		return ""
	}
	for _, key := range []string{"eval_id", "send_id"} {
		if s, ok := metadata[key].(string); ok {
			s = strings.TrimSpace(s)
			if s != "" {
				return s
			}
		}
	}
	return ""
}

func promptLogKeys(agentID, clientIP, platform, prompt, sendID string) []string {
	keys := getDedupeKeys(agentID, clientIP, platform, prompt)
	sendID = strings.TrimSpace(sendID)
	if sendID == "" {
		return keys
	}
	idKeys := []string{"eid:" + sendID}
	if aid := strings.TrimSpace(agentID); aid != "" {
		idKeys = append(idKeys, "eid:"+aid+":"+sendID)
	}
	return append(idKeys, keys...)
}

func lookupPromptDedupe(keys []string) (promptDedupeCacheEntry, bool) {
	if len(keys) == 0 {
		return promptDedupeCacheEntry{}, false
	}
	promptDedupeLock.RLock()
	defer promptDedupeLock.RUnlock()
	var best promptDedupeCacheEntry
	found := false
	for _, k := range keys {
		cached, exists := promptDedupeMap[k]
		if !exists {
			continue
		}
		if !found || cached.timestamp.After(best.timestamp) {
			best = cached
			found = true
		}
	}
	return best, found
}

// collapseIncomingPrompt decides whether this intercept is the same send as a recent row.
// A new eval_id / send_id is a new user Send, even when the prompt text is identical.
// promptTwoSourceGap: no person retypes and resends the same prompt this fast.
const promptTwoSourceGap = 2 * time.Second

func collapseIncomingPrompt(keys []string, sendID string) ([]byte, bool) {
	entry, hit := lookupPromptDedupe(keys)
	if !hit || len(entry.responseBytes) == 0 {
		return nil, false
	}
	age := time.Since(entry.timestamp)
	sendID = strings.TrimSpace(sendID)
	if sendID != "" {
		if entry.sendID == sendID && age < promptSameSendWindow {
			return entry.responseBytes, true
		}
		if entry.sendID == "" && age < promptCrossSourceWindow {
			return entry.responseBytes, true
		}
		// Browser extension and proxy each name the same Send with their own ID. The same
		// words from the same desktop within this gap are one Send, not two.
		if age < promptTwoSourceGap {
			return entry.responseBytes, true
		}
		return nil, false
	}
	if age < promptPacketRetryWindow {
		return entry.responseBytes, true
	}
	return nil, false
}

func rememberPromptSendID(keys []string, sendID string) {
	sendID = strings.TrimSpace(sendID)
	if sendID == "" || len(keys) == 0 {
		return
	}
	promptDedupeLock.Lock()
	defer promptDedupeLock.Unlock()
	for _, k := range keys {
		cached, exists := promptDedupeMap[k]
		if !exists || cached.sendID != "" {
			continue
		}
		cached.sendID = sendID
		promptDedupeMap[k] = cached
	}
}

func getFileDedupeKeys(agentID, clientIP, platform, fileName, prompt string) []string {
	fn := strings.ToLower(strings.TrimSpace(fileName))
	cp := cleanPromptForDedupe(prompt)
	combined := fn + ":" + cp
	if combined == ":" {
		return nil
	}
	h := sha256.Sum256([]byte(combined))
	hashStr := fmt.Sprintf("%x", h[:16])
	plat := strings.ToLower(strings.TrimSpace(platform))

	var keys []string
	aid := strings.TrimSpace(agentID)
	cip := strings.TrimSpace(clientIP)
	if aid != "" {
		keys = append(keys, fmt.Sprintf("faid:%s:%s:%s", aid, plat, hashStr))
	}
	if cip != "" {
		keys = append(keys, fmt.Sprintf("fip:%s:%s:%s", cip, plat, hashStr))
	}
	keys = append(keys, fmt.Sprintf("fp:%s:%s", plat, hashStr))
	return keys
}

func checkPromptDedupe(keys []string, maxAge time.Duration) ([]byte, bool) {
	if len(keys) == 0 {
		return nil, false
	}
	promptDedupeLock.RLock()
	defer promptDedupeLock.RUnlock()
	now := time.Now()
	for _, k := range keys {
		if cached, exists := promptDedupeMap[k]; exists && now.Sub(cached.timestamp) < maxAge {
			return cached.responseBytes, true
		}
	}
	return nil, false
}

func savePromptDedupe(keys []string, responseBytes []byte) {
	savePromptDedupeSend(keys, responseBytes, "")
}

func savePromptDedupeSend(keys []string, responseBytes []byte, sendID string) {
	if len(keys) == 0 || len(responseBytes) == 0 {
		return
	}
	promptDedupeLock.Lock()
	defer promptDedupeLock.Unlock()
	now := time.Now()
	if len(promptDedupeMap) > 500 {
		for k, v := range promptDedupeMap {
			if now.Sub(v.timestamp) > 15*time.Second {
				delete(promptDedupeMap, k)
			}
		}
	}
	entry := promptDedupeCacheEntry{
		responseBytes: responseBytes,
		timestamp:     now,
		sendID:        strings.TrimSpace(sendID),
	}
	for _, k := range keys {
		promptDedupeMap[k] = entry
	}
}

var (
	promptInFlightLock sync.Mutex
	promptInFlightMap  = make(map[string]chan struct{})
)

func reservePromptInFlight(keys []string) (waitCh chan struct{}, isFirst bool) {
	if len(keys) == 0 {
		return nil, true
	}
	promptInFlightLock.Lock()
	defer promptInFlightLock.Unlock()

	for _, k := range keys {
		if ch, exists := promptInFlightMap[k]; exists {
			return ch, false
		}
	}

	ch := make(chan struct{})
	for _, k := range keys {
		promptInFlightMap[k] = ch
	}
	return ch, true
}

func releasePromptInFlight(keys []string) {
	if len(keys) == 0 {
		return
	}
	promptInFlightLock.Lock()
	defer promptInFlightLock.Unlock()

	var chToClose chan struct{}
	for _, k := range keys {
		if ch, exists := promptInFlightMap[k]; exists {
			if chToClose == nil {
				chToClose = ch
			}
			delete(promptInFlightMap, k)
		}
	}
	if chToClose != nil {
		close(chToClose)
	}
}

func (h *BrowserAIHandler) intercept(ctx *fasthttp.RequestCtx) {
	if !h.verifyInterceptSecurity(ctx) {
		return
	}
	if !featureflags.ActiveEnabled(featureflags.FlagBrowserPromptGuard) {
		var skipped struct {
			Prompt string `json:"prompt"`
		}
		_ = sonic.Unmarshal(ctx.PostBody(), &skipped)
		writeGuardFeatureOff(ctx, skipped.Prompt)
		return
	}
	h.ensureDB(ctx)

	var payload struct {
		Platform         string         `json:"platform"`
		Prompt           string         `json:"prompt"`
		OriginalPrompt   string         `json:"original_prompt"`
		ClientIP         string         `json:"client_ip"`
		AgentID          string         `json:"agent_id"`
		AgentHostname    string         `json:"agent_hostname"`
		AgentType        string         `json:"agent_type"`
		UploadImages     []string       `json:"upload_images"`
		PromptTokens     int            `json:"prompt_tokens"`
		CompletionTokens int            `json:"completion_tokens"`
		TotalTokens      int            `json:"total_tokens"`
		AudioDurationSec float64        `json:"audio_duration_sec"`
		Cost             float64        `json:"cost"`
		Metadata         map[string]any `json:"metadata"`
	}

	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}

	// Prompt Logs keep the original; masking is applied only to the site-bound forward prompt.
	if op := strings.TrimSpace(payload.OriginalPrompt); op != "" {
		if payload.Metadata == nil {
			payload.Metadata = make(map[string]any)
		}
		payload.Metadata["original_prompt"] = op
		cur := strings.TrimSpace(payload.Prompt)
		upper := strings.ToUpper(cur)
		looksMasked := cur == "[REDACTED]" || strings.HasPrefix(cur, "[REDACTED]") || strings.Contains(upper, "[REDACTED]") ||
			(strings.Count(upper, "X")+strings.Count(cur, "*")) >= 3
		if cur == "" || looksMasked {
			payload.Prompt = op
		}
	} else if payload.Metadata != nil {
		if orig, ok := payload.Metadata["original_prompt"].(string); ok && strings.TrimSpace(orig) != "" {
			cur := strings.TrimSpace(payload.Prompt)
			upper := strings.ToUpper(cur)
			looksMasked := cur == "[REDACTED]" || strings.HasPrefix(cur, "[REDACTED]") || strings.Contains(upper, "[REDACTED]") ||
				(strings.Count(upper, "X")+strings.Count(cur, "*")) >= 3
			if cur == "" || looksMasked {
				payload.Prompt = strings.TrimSpace(orig)
			}
		}
	}

	normPrompt := strings.ToLower(strings.TrimSpace(payload.Prompt))
	reqMetaURL := ""
	if payload.Metadata != nil {
		if u, ok := payload.Metadata["url"].(string); ok {
			reqMetaURL = strings.ToLower(strings.TrimSpace(u))
		}
	}
	isTelemetry := strings.Contains(reqMetaURL, "/uc/") || strings.Contains(reqMetaURL, "/lat/") || strings.Contains(reqMetaURL, "/telemetry") || strings.Contains(reqMetaURL, "/beacon") || strings.Contains(reqMetaURL, "/analytics") || strings.Contains(reqMetaURL, "/ces/")
	// One real Send (it carries the extension's or Guard's send ID) or one captured file is never noise.
	realSend := promptSendID(payload.Metadata) != "" || (metadataBool(payload.Metadata, "upload_scan") && getMetadataString(payload.Metadata, "file_name") != "")
	if realSend {
		isTelemetry, normPrompt = false, ""
	}
	// Text the AI app or browser writes itself (chat-title request, console warning) is never
	// the employee's prompt, even when it rides on a real Send.
	if getMetadataString(payload.Metadata, "file_name") == "" && isAppGeneratedText(payload.Prompt) {
		isTelemetry = true
	}
	if isTelemetry || (!realSend && logstore.IsNonPromptWireRequest(payload.Prompt)) || normPrompt == "set" || normPrompt == "ping" || normPrompt == "pong" || normPrompt == "heartbeat" || normPrompt == "ready" || normPrompt == "ack" || normPrompt == "sync" {
		SendJSON(ctx, map[string]any{
			"status":             "success",
			"allowed":            true,
			"action":             "Allowed",
			"rule_triggered":     "",
			"warning_message":    "",
			"redacted_prompt":    payload.Prompt,
			"forward_prompt":     payload.Prompt,
			"risk_score":         0,
			"predictive_risk":    "LOW",
			"predicted_category": "SAFE",
			"reply_text":         "",
			"reply_bot_provider": "",
			"reply_bot_model":    "",
			"eval_error":         "",
		})
		return
	}

	if len(payload.Prompt) > browserAIMaxPromptChars {
		payload.Prompt = logstore.SafePromptPreview(payload.Prompt, browserAIMaxPromptChars)
	}

	if payload.ClientIP == "" {
		payload.ClientIP = string(ctx.RemoteIP().String())
	}
	if payload.Platform == "" {
		payload.Platform = "Browser AI"
	}
	if payload.Metadata == nil {
		payload.Metadata = make(map[string]any)
	}
	if payload.PromptTokens > 0 {
		payload.Metadata["prompt_tokens"] = payload.PromptTokens
	}
	if payload.CompletionTokens > 0 {
		payload.Metadata["completion_tokens"] = payload.CompletionTokens
	}
	if payload.TotalTokens > 0 {
		payload.Metadata["total_tokens"] = payload.TotalTokens
	}
	if payload.AudioDurationSec > 0 {
		payload.Metadata["audio_duration_sec"] = payload.AudioDurationSec
	}
	if payload.Cost > 0 {
		payload.Metadata["cost"] = payload.Cost
	}
	if strings.TrimSpace(payload.AgentID) != "" {
		payload.Metadata["agent_id"] = strings.TrimSpace(payload.AgentID)
	}
	if strings.TrimSpace(payload.AgentHostname) != "" {
		payload.Metadata["agent_hostname"] = strings.TrimSpace(payload.AgentHostname)
	}
	agentType := strings.TrimSpace(payload.AgentType)
	if agentType == "" {
		if v, ok := payload.Metadata["agent_type"].(string); ok {
			agentType = v
		}
	}
	if agentType != "" {
		payload.Metadata["agent_type"] = logstore.NormalizeBrowserAIAgentType(agentType)
	}

	// Filter out internal application / localhost / private network traffic so ONLY external AI browser traffic is recorded
	metaDomain := strings.ToLower(strings.TrimSpace(getMetadataString(payload.Metadata, "domain")))
	metaURL := strings.ToLower(strings.TrimSpace(getMetadataString(payload.Metadata, "url")))
	if strings.EqualFold(payload.Platform, "localhost") ||
		h.manager.ShouldSkipInternalTraffic(safeCtx(ctx), payload.Platform, metaDomain, metaURL) ||
		strings.Contains(metaURL, "localhost:") || strings.Contains(metaURL, "127.0.0.1:") ||
		strings.Contains(metaURL, "/workspace/") {
		SendJSON(ctx, map[string]any{
			"status":             "success",
			"allowed":            true,
			"action":             "Allowed",
			"rule_triggered":     "",
			"warning_message":    "",
			"redacted_prompt":    payload.Prompt,
			"forward_prompt":     payload.Prompt,
			"risk_score":         0,
			"predictive_risk":    "LOW",
			"predicted_category": "SAFE",
			"reply_text":         "",
			"reply_bot_provider": "",
			"reply_bot_model":    "",
			"eval_error":         "",
		})
		return
	}

	if !realSend && logstore.IsNonPromptWireRequest(payload.Prompt) {
		SendJSON(ctx, map[string]any{
			"status":             "success",
			"allowed":            true,
			"action":             "Allowed",
			"rule_triggered":     "",
			"warning_message":    "",
			"redacted_prompt":    payload.Prompt,
			"forward_prompt":     payload.Prompt,
			"risk_score":         0,
			"predictive_risk":    "LOW",
			"predicted_category": "SAFE",
			"reply_text":         "",
			"reply_bot_provider": "",
			"reply_bot_model":    "",
			"eval_error":         "",
		})
		return
	}

	evalOnly := metadataBool(payload.Metadata, "evaluation_only")
	if evalOnly {
		allowed, action, ruleTriggered, ruleWarning, evalError, securityVerdict := h.evaluateGuardOnly(ctx, payload.AgentID, payload.Prompt, payload.UploadImages)
		maskedPrompt := payload.Prompt
		if ctrl, _ := h.manager.GetControls(ctx); ctrl != nil && ctrl.EnableOllamaInspection && action != "Blocked" &&
			IsOllamaInspectionTargetWebsites(firstNonEmpty(getMetadataString(payload.Metadata, "domain"), payload.Platform), ctrl.OllamaInspectionTargetWebsites) {
			ollRules := h.ollamaRulesForAgent(ctx, payload.AgentID)
			found := h.EvaluatePromptWithOllama(payload.Prompt, "", payload.UploadImages, ollRules, ctrl)
			maskedPrompt = found.Masked
			// Ollama answered: its verdict is final, also when it clears what a pattern matched,
			// for the text it read. A match in text it did not read keeps the regex decision.
			if action != "Allowed" && found.Clears(ruleTriggered, ollRules) {
				action, ruleTriggered, ruleWarning, allowed, securityVerdict = "Allowed", "", "", true, "clear"
			} else if found.Evaluated && found.Rule != nil {
				action, ruleTriggered, ruleWarning = logActionOfRule(found.Rule.Action), found.Rule.Name, strings.TrimSpace(found.Rule.WarningMessage)
				allowed = action != "Blocked"
				securityVerdict = "warning"
				if !allowed {
					securityVerdict = "violation"
				}
			}
		}
		forwardPrompt := maskedPrompt
		if action == "Redacted" {
			redactedPrompt := maskedPrompt
			for _, r := range h.guardRulesForAgent(ctx, payload.AgentID) {
				if logstore.NormalizeGuardRuleAction(r.Action) == "REDACT" {
					if re, err := logstore.CompileGuardRegex(r.Pattern); err == nil {
						redactedPrompt = logstore.MaskGuardMatches(re, redactedPrompt, logstore.MaskSensitiveValue)
					}
				}
			}
			forwardPrompt = redactedPrompt
		} else if action == "Warned" {
			forwardPrompt = logstore.FormatWarningForwardPrompt(payload.Prompt, ruleWarning)
		}
		predictedCat := securityVerdictCategory(securityVerdict)
		predictiveRisk := "LOW"
		riskScore := 10
		if action == "Redacted" {
			predictedCat = "CONFIDENTIAL_DATA_REDACTED"
			evalError = ""
			if securityVerdict == "eval_failed" || securityVerdict == "not_evaluated" {
				securityVerdict = "warning"
			}
			predictiveRisk = "MEDIUM"
			riskScore = 50
		} else if action == "Blocked" {
			predictiveRisk = "CRITICAL"
			riskScore = 90
		} else if action == "Warned" {
			predictiveRisk = "MEDIUM"
			riskScore = 30
		}
		SendJSON(ctx, map[string]any{
			"status":             "success",
			"allowed":            allowed,
			"action":             action,
			"rule_triggered":     ruleTriggered,
			"warning_message":    ruleWarning,
			"forward_prompt":     forwardPrompt,
			"redacted_prompt":    forwardPrompt,
			"eval_error":         evalError,
			"security_verdict":   securityVerdict,
			"security_message":   securityVerdictMessage(securityVerdict, ruleTriggered),
			"predicted_category": predictedCat,
			"predictive_risk":    predictiveRisk,
			"risk_score":         riskScore,
		})
		return
	}

	// File-upload audit logs: proxy already decided allow/block. Do not re-run Guard Rules
	// or Reply Bot on "[FILE UPLOAD] …" — that corrupts Allowed upload rows in Prompt Logs.
	uploadScan := metadataBool(payload.Metadata, "upload_scan")
	pTrimmed := strings.TrimSpace(payload.Prompt)
	if strings.HasPrefix(pTrimmed, "[FILE UPLOAD]") ||
		strings.HasPrefix(pTrimmed, "[VOICE UPLOAD]") ||
		strings.HasPrefix(pTrimmed, "--copy paste") ||
		strings.HasPrefix(pTrimmed, "--drag drop") ||
		strings.HasPrefix(pTrimmed, "--download") ||
		strings.HasPrefix(pTrimmed, "--screenshot") ||
		strings.HasPrefix(pTrimmed, "[DRAG") ||
		strings.HasPrefix(pTrimmed, "[CLIPBOARD") ||
		strings.HasPrefix(pTrimmed, "[DOWNLOAD") ||
		strings.HasPrefix(pTrimmed, "[SCREENSHOT") ||
		strings.HasPrefix(pTrimmed, "[SCREEN CAPTURE") {
		uploadScan = true
	}

	// Multi-key In-Memory Deduplication:
	// If the browser extension already evaluated this prompt at the Send button,
	// and the desktop EXE proxy intercepts the outgoing wire packet shortly after,
	// reuse the previous verdict without writing a duplicate log to logstore!
	var dedupeKeys []string
	if !uploadScan && !evalOnly {
		sendID := promptSendID(payload.Metadata)
		dedupeKeys = promptLogKeys(payload.AgentID, payload.ClientIP, payload.Platform, payload.Prompt, sendID)
		// Same eval_id / send_id, or a same-instant packet retry: reuse the verdict, no 2nd row.
		// A new eval_id is a new user Send — log it even when the prompt text is identical.
		if cachedBytes, hit := collapseIncomingPrompt(dedupeKeys, sendID); hit {
			rememberPromptSendID(dedupeKeys, sendID)
			ctx.SetStatusCode(fasthttp.StatusOK)
			ctx.SetContentType("application/json; charset=utf-8")
			ctx.SetBody(cachedBytes)
			return
		}
		waitKeys := dedupeKeys
		if sendID != "" {
			waitKeys = promptLogKeys(payload.AgentID, payload.ClientIP, payload.Platform, "", sendID)
			if len(waitKeys) == 0 {
				waitKeys = []string{"eid:" + sendID}
			}
		}
		waitCh, isFirst := reservePromptInFlight(waitKeys)
		if !isFirst && waitCh != nil {
			// Ollama authority can take ~75s; a 400ms coalesce miss created a second
			// Allowed row while the first request was still evaluating (Prompt Logs drift).
			waitBudget := 400 * time.Millisecond
			if ctrlWait, _ := h.manager.GetControls(ctx); ctrlWait != nil && ctrlWait.EnableOllamaInspection {
				waitBudget = 95 * time.Second
			}
			select {
			case <-waitCh:
				if cachedBytes, hit := collapseIncomingPrompt(dedupeKeys, sendID); hit {
					rememberPromptSendID(dedupeKeys, sendID)
					ctx.SetStatusCode(fasthttp.StatusOK)
					ctx.SetContentType("application/json; charset=utf-8")
					ctx.SetBody(cachedBytes)
					return
				}
			case <-time.After(waitBudget):
			}
		} else if isFirst {
			defer releasePromptInFlight(waitKeys)
		}
	}

	logEntry, ruleWarning, err := h.manager.InterceptPrompt(ctx, payload.Platform, payload.Prompt, payload.ClientIP, payload.Metadata)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}

	// Fallback attachment storage: if images are present in upload_images and not yet saved as attachment
	if len(payload.UploadImages) > 0 && logEntry.AttachmentStoredName == "" {
		imgB64 := payload.UploadImages[0]
		if idx := strings.Index(imgB64, ","); idx != -1 {
			imgB64 = imgB64[idx+1:]
		}
		// Store only bytes that really are an image. A fixed "image/png" label on non-image
		// bytes made the Prompt Log preview show a broken picture.
		if rawBytes, bErr := base64.StdEncoding.DecodeString(imgB64); bErr == nil && len(rawBytes) >= 32 && looksLikeImageBytes(rawBytes) {
			imgName := getMetadataString(payload.Metadata, "file_name")
			if imgName == "" {
				imgName = "image.png"
			}
			safeName := sanitizeAttachmentFileName(imgName)
			stored, ctype, storeErr := storeBrowserAIAttachment(logEntry.ID, safeName, rawBytes, "")
			if storeErr == nil && stored != "" {
				_ = h.manager.UpdateLogAttachment(ctx, logEntry.ID, safeName, stored, ctype)
				logEntry.AttachmentName = safeName
				logEntry.AttachmentStoredName = stored
				logEntry.AttachmentContentType = ctype
				logEntry.AttachmentSizeBytes = int64(len(rawBytes))
			}
		}
	}

	allowed := logEntry.Action == "Allowed" || logEntry.Action == "Redacted" || logEntry.Action == "Warned"
	isViolationBlock := !allowed

	ctrl, _ := h.manager.GetControls(ctx)
	targetDomain := payload.Platform
	if d, ok := payload.Metadata["domain"].(string); ok && strings.TrimSpace(d) != "" {
		targetDomain = strings.TrimSpace(d)
	}
	ollamaActive := ctrl != nil && ctrl.EnableOllamaInspection && IsOllamaInspectionTargetWebsites(targetDomain, ctrl.OllamaInspectionTargetWebsites)

	// Site / clipboard / download / screenshot controls stay proxy-enforced; Ollama does not override them.
	isGovernanceRestriction := logEntry.PredictedCategory == "SITE_BLOCK" ||
		logEntry.PredictedCategory == "CLIPBOARD_GOVERNANCE" ||
		logEntry.PredictedCategory == "DRAG_DROP_GOVERNANCE" ||
		logEntry.PredictedCategory == "DOWNLOAD_GOVERNANCE" ||
		logEntry.PredictedCategory == "SCREENSHOT_RESTRICTION"

	respLayer := 1
	if ollamaActive {
		respLayer = 2
	}

	if uploadScan {
		SendJSON(ctx, map[string]any{
			"status":             "success",
			"allowed":            allowed,
			"action":             logEntry.Action,
			"rule_triggered":     logEntry.RuleTriggered,
			"warning_message":    ruleWarning,
			"redacted_prompt":    payload.Prompt,
			"forward_prompt":     payload.Prompt,
			"risk_score":         logEntry.RiskScore,
			"predictive_risk":    logEntry.PredictiveRisk,
			"predicted_category": logEntry.PredictedCategory,
			"layer":              respLayer,
			"ollama_active":      ollamaActive,
			"log":                logEntry,
		})
		return
	}

	evalError := ""
	securityVerdict := "not_evaluated" // clear | violation | warning | not_evaluated

	maskedPrompt := payload.Prompt
	alreadyDecided := metadataBool(payload.Metadata, "is_blocked") || metadataBool(payload.Metadata, "is_redacted") || metadataBool(payload.Metadata, "is_warned")

	// Prompt Optimization first (own switch): claim the text model before heavy Ollama inspection
	// so a long inspect cannot starve shorten. Security still inspects the ORIGINAL prompt below;
	// the shortened text is used only when the final action stays Allowed.
	var earlyOpt string
	earlyOptOK := false
	if allowed && !isGovernanceRestriction && !alreadyDecided && ctrl != nil && ctrl.EnablePromptOptimization &&
		logEntry.Action == "Allowed" {
		if opt, ok := OptimizePromptWithOllama(payload.Prompt, h.guardRulesForAgent(ctx, payload.AgentID), ctrl); ok {
			earlyOpt, earlyOptOK = opt, true
		}
	}

	// Ollama ON: the AI looks for the same Guard Rules by name and description, so it also finds
	// values no pattern can (a PIN written in words). Action, message and log stay those of the rule.
	// No answer from the server: the regex decision above stands.
	if ollamaActive && !isGovernanceRestriction && !alreadyDecided {
		ollRules := h.ollamaRulesForAgent(ctx, payload.AgentID)
		found := h.EvaluatePromptWithOllama(payload.Prompt, getMetadataString(payload.Metadata, "extracted_text"), payload.UploadImages, ollRules, ctrl)
		maskedPrompt = found.Masked
		if found.Evaluated {
			securityVerdict = "clear"
		}
		// Ollama answered: its verdict is final. A pattern match it clears goes as Allowed; the log
		// says which rule's pattern matched.
		if logEntry.Action != "Allowed" && logEntry.RuleTriggered != "" && found.Clears(logEntry.RuleTriggered, ollRules) {
			logEntry.Status = fmt.Sprintf("Allowed (pattern of %s matched; Ollama found no match)", logEntry.RuleTriggered)
			logEntry.Action, logEntry.RuleTriggered, ruleWarning = "Allowed", "", ""
			logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory = 10, "LOW", "SAFE"
			allowed, isViolationBlock = true, false
			_ = h.manager.UpdateLogRuleViolation(ctx, logEntry.ID, logEntry.Action, logEntry.Status, logEntry.RuleTriggered, logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory)
		} else if found.Evaluated && found.Rule != nil && (found.Rule.Name != logEntry.RuleTriggered || logActionOfRule(found.Rule.Action) != logEntry.Action) {
			logEntry.Action = logActionOfRule(found.Rule.Action)
			logEntry.Status = fmt.Sprintf("%s (%s)", logEntry.Action, found.Rule.Name)
			logEntry.RuleTriggered = found.Rule.Name
			ruleWarning = strings.TrimSpace(found.Rule.WarningMessage)
			allowed = logEntry.Action != "Blocked"
			isViolationBlock = !allowed
			switch logEntry.Action {
			case "Blocked":
				logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory = 85, "HIGH", "SECURITY_POLICY_VIOLATION"
			case "Redacted":
				logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory = 50, "MEDIUM", "CONFIDENTIAL_DATA_REDACTED"
			default:
				logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory = 30, "MEDIUM", "SUSPICIOUS_CONTENT"
			}
			_ = h.manager.UpdateLogRuleViolation(ctx, logEntry.ID, logEntry.Action, logEntry.Status, logEntry.RuleTriggered, logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory)
		}
		if logEntry.Action == "Blocked" {
			securityVerdict = "violation"
		} else if logEntry.Action != "Allowed" {
			securityVerdict = "warning"
		}
	}

	// What the browser AI receives: REDACT → masked wire text; WARN → warning notice. Logs keep original only.
	// Blocked carries the masked text too: the Guard sends a blocked text fully masked.
	forwardPrompt := payload.Prompt
	if logEntry.Action == "Blocked" {
		forwardPrompt = maskedPrompt
	} else if logEntry.Action == "Redacted" {
		redactedPrompt := maskedPrompt
		for _, r := range h.guardRulesForAgent(ctx, payload.AgentID) {
			if logstore.NormalizeGuardRuleAction(r.Action) == "REDACT" {
				if re, err := logstore.CompileGuardRegex(r.Pattern); err == nil {
					redactedPrompt = logstore.MaskGuardMatches(re, redactedPrompt, logstore.MaskSensitiveValue)
				}
			}
		}
		forwardPrompt = redactedPrompt
	} else if logEntry.Action == "Warned" {
		forwardPrompt = logstore.FormatWarningForwardPrompt(payload.Prompt, ruleWarning)
	}

	// Prompt Optimization (own switch): Allowed reuses early shorten; Redact/Warn shorten after mask/notice.
	// Prompt Logs keep the original. Fail-open never blocks the Send.
	promptOptimized := false
	if allowed && !isGovernanceRestriction && ctrl != nil && ctrl.EnablePromptOptimization &&
		(logEntry.Action == "Allowed" || logEntry.Action == "Redacted" || logEntry.Action == "Warned") {
		opt := ""
		ok := false
		if logEntry.Action == "Allowed" && earlyOptOK {
			opt, ok = earlyOpt, true
		} else {
			base := forwardPrompt
			if logEntry.Action == "Warned" {
				base = payload.Prompt
			}
			opt, ok = OptimizePromptWithOllama(base, h.guardRulesForAgent(ctx, payload.AgentID), ctrl)
		}
		if ok {
			forwardPrompt = opt
			promptOptimized = true
			optPatch := map[string]any{
				"prompt_optimized":  true,
				"optimized_forward": logstore.SafePromptPreview(opt, 500),
			}
			_ = h.manager.MergeLogMetadataJSON(ctx, logEntry.ID, optPatch)
			// Keep in-memory log (intercept response + View Details) in sync with DB.
			meta := map[string]any{}
			if strings.TrimSpace(logEntry.Metadata) != "" {
				_ = sonic.Unmarshal([]byte(logEntry.Metadata), &meta)
				if meta == nil {
					meta = map[string]any{}
				}
			}
			for k, v := range optPatch {
				meta[k] = v
			}
			if b, err := sonic.Marshal(meta); err == nil {
				logEntry.Metadata = string(b)
			}
		}
	}

	replyText := ""
	replyProvider := ""
	replyModel := ""

	domainHint := ""
	if d, ok := payload.Metadata["domain"].(string); ok {
		domainHint = d
	}
	target, _ := h.manager.GetTargetByDomain(ctx, domainHint)
	replyMode := "violations"
	if target != nil {
		replyMode = strings.ToLower(strings.TrimSpace(target.ReplyBotMode))
		if replyMode != "all" {
			replyMode = "violations"
		}
	}
	botReady := target != nil &&
		target.ReplyBotEnabled &&
		strings.TrimSpace(target.ReplyBotProvider) != "" &&
		strings.TrimSpace(target.ReplyBotModel) != ""

	// "all" mode: Answer every prompt with Reply Bot (do not forward to the site AI).
	if allowed && botReady && replyMode == "all" {
		allowed = false
		logEntry.Action = "Bot Answered"
		logEntry.Status = "REPLIED"
	}

	if !allowed {
		if isViolationBlock {
			// Only the admin-authored rule warning — never a built-in template or Reply Bot rewrite.
			replyText = logstore.SecurityReplyForRule(logEntry.RuleTriggered, ruleWarning)
		} else if botReady {
			replyProvider = strings.TrimSpace(target.ReplyBotProvider)
			replyModel = strings.TrimSpace(target.ReplyBotModel)
			if generated, genErr := h.generateReplyBotText(ctx, replyProvider, replyModel, payload.Platform, logEntry.RuleTriggered, payload.Prompt, "answer"); genErr == nil && strings.TrimSpace(generated) != "" {
				replyText = strings.TrimSpace(generated)
			}
		}
		if strings.TrimSpace(replyText) == "" && !isViolationBlock {
			replyText = "Gateway Reply Bot is enabled for this site, but no model response was returned. Please try again or check provider/model settings."
		}
		_ = h.manager.UpdateLogReplyBot(ctx, logEntry.ID, replyProvider, replyModel, replyText)
		logEntry.ReplyBotProvider = replyProvider
		logEntry.ReplyBotModel = replyModel
		logEntry.ReplyBotText = replyText
		logEntry.CompletionTokens = int(float64(len(strings.Fields(replyText))) * 1.3)
		if logEntry.CompletionTokens == 0 && len(replyText) > 0 {
			logEntry.CompletionTokens = 1
		}
		logEntry.TotalTokens = logEntry.PromptTokens + logEntry.CompletionTokens
		logEntry.Cost = logstore.CalculateBrowserAICost(logEntry.Platform, replyModel, logEntry.PromptTokens, logEntry.CompletionTokens, logEntry.AudioDurationSec)
		if logEntry.Action == "Bot Answered" {
			_ = h.manager.UpdateLogActionStatus(ctx, logEntry.ID, logEntry.Action, logEntry.Status)
		}
	}

	if logEntry.Action == "Redacted" {
		evalError = ""
		if logEntry.PredictedCategory == "" {
			logEntry.PredictedCategory = "CONFIDENTIAL_DATA_REDACTED"
		}
		if logEntry.PredictiveRisk == "LOW" || logEntry.PredictiveRisk == "" {
			logEntry.PredictiveRisk = "MEDIUM"
		}
	}

	respMap := map[string]any{
		"status":             "success",
		"allowed":            allowed,
		"action":             logEntry.Action,
		"rule_triggered":     logEntry.RuleTriggered,
		"warning_message":    ruleWarning,
		"redacted_prompt":    forwardPrompt, // proxy injects this into the chat request body
		"forward_prompt":     forwardPrompt,
		"prompt_optimized":   promptOptimized,
		"risk_score":         logEntry.RiskScore,
		"predictive_risk":    logEntry.PredictiveRisk,
		"predicted_category": logEntry.PredictedCategory,
		"layer":              respLayer,
		"ollama_active":      ollamaActive,
		"security_verdict":   securityVerdict,
		"security_message":   securityVerdictMessage(securityVerdict, logEntry.RuleTriggered),
		"reply_text":         replyText,
		"reply_bot_provider": replyProvider,
		"reply_bot_model":    replyModel,
		"eval_error":         evalError,
		"log":                logEntry,
	}

	respBytes, err := sonic.Marshal(respMap)
	if err == nil {
		if len(dedupeKeys) > 0 {
			savePromptDedupeSend(dedupeKeys, respBytes, promptSendID(payload.Metadata))
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/json; charset=utf-8")
		ctx.SetBody(respBytes)
		return
	}
	SendJSON(ctx, respMap)
}

func getMetadataString(metadata map[string]any, key string) string {
	if metadata == nil {
		return ""
	}
	v, ok := metadata[key].(string)
	if !ok {
		return ""
	}
	return strings.TrimSpace(v)
}

func parseUploadImagesMetadata(metadata map[string]any) []string {
	if metadata == nil {
		return nil
	}
	raw, ok := metadata["upload_images"]
	if !ok || raw == nil {
		return nil
	}
	switch v := raw.(type) {
	case []string:
		out := make([]string, 0, len(v))
		for _, s := range v {
			if t := strings.TrimSpace(s); t != "" {
				out = append(out, t)
			}
		}
		return out
	case []any:
		out := make([]string, 0, len(v))
		for _, item := range v {
			if s, ok := item.(string); ok && strings.TrimSpace(s) != "" {
				out = append(out, strings.TrimSpace(s))
			}
		}
		return out
	default:
		return nil
	}
}

func rulePatternMatches(rule logstore.BrowserGuardRule, text string) bool {
	pattern := strings.TrimSpace(rule.Pattern)
	text = strings.TrimSpace(text)
	if pattern == "" || text == "" {
		return false
	}
	re, err := logstore.CompileGuardRegex(pattern)
	if err != nil {
		return false
	}
	if re.MatchString(text) {
		return true
	}
	if strings.Contains(text, " -- ") {
		parts := strings.SplitN(text, " -- ", 2)
		if len(parts) > 1 && strings.TrimSpace(parts[1]) != "" {
			if re.MatchString(strings.TrimSpace(parts[1])) {
				return true
			}
		}
	}
	return false
}

// guardRulesForAgent returns the active rules that apply to the calling agent's
// scope, ordered BLOCK > REDACT > WARN (ALLOW dropped). Unknown caller: all scopes.
func (h *BrowserAIHandler) guardRulesForAgent(ctx *fasthttp.RequestCtx, agentID string) []logstore.BrowserGuardRule {
	all, _ := h.getRulesCached(ctx)
	if strings.TrimSpace(agentID) == "" {
		agentID = string(ctx.Request.Header.Peek("X-Gateway-Agent-Id"))
	}
	active := make([]logstore.BrowserGuardRule, 0, len(all))
	for _, r := range all {
		if r.Active && strings.TrimSpace(r.Pattern) != "" {
			active = append(active, r)
		}
	}
	if h.manager == nil {
		logstore.SortGuardRulesByPriority(active)
		return active
	}
	return h.manager.GuardRulesInScope(safeCtx(ctx), active, agentID)
}

// ollamaRulesForAgent is guardRulesForAgent plus rules without a pattern: the AI needs only name and description.
func (h *BrowserAIHandler) ollamaRulesForAgent(ctx *fasthttp.RequestCtx, agentID string) []logstore.BrowserGuardRule {
	all, _ := h.getRulesCached(ctx)
	if strings.TrimSpace(agentID) == "" {
		agentID = string(ctx.Request.Header.Peek("X-Gateway-Agent-Id"))
	}
	active := make([]logstore.BrowserGuardRule, 0, len(all))
	for _, r := range all {
		if r.Active && strings.TrimSpace(r.Name) != "" {
			active = append(active, r)
		}
	}
	return h.manager.GuardRulesInScope(safeCtx(ctx), active, agentID)
}

func logActionOfRule(ruleAction string) string {
	switch logstore.NormalizeGuardRuleAction(ruleAction) {
	case "REDACT":
		return "Redacted"
	case "WARN":
		return "Warned"
	default:
		return "Blocked"
	}
}

// guardActionOfLog is the rule action behind a log action ("Allowed" ranks below every rule).
func guardActionOfLog(action string) string {
	switch action {
	case "Blocked", "Redacted", "Warned":
		return action
	default:
		return "ALLOW"
	}
}

// evaluateGuardOnly runs regex Guard Rules without persisting a log row (file-scan pre-check).
// Returns evalError/securityVerdict so the proxy never stamps a false "security OK".
func (h *BrowserAIHandler) evaluateGuardOnly(ctx *fasthttp.RequestCtx, agentID, prompt string, uploadImages []string) (allowed bool, action, ruleTriggered, ruleWarning, evalError, securityVerdict string) {
	allowed = true
	action = "Allowed"
	securityVerdict = "not_evaluated"
	prompt = strings.TrimSpace(prompt)

	for _, rule := range h.guardRulesForAgent(ctx, agentID) {
		// Sorted BLOCK > REDACT > WARN: a later (weaker) match never downgrades.
		if action != "Allowed" && logstore.GuardRuleActionRank(rule.Action) <= logstore.GuardRuleActionRank(action) {
			continue
		}
		re, err := logstore.CompileGuardRegex(rule.Pattern)
		if err != nil {
			continue
		}
		matched := re.MatchString(prompt)
		if !matched && strings.Contains(prompt, " -- ") {
			parts := strings.SplitN(prompt, " -- ", 2)
			if len(parts) > 1 && strings.TrimSpace(parts[1]) != "" {
				matched = re.MatchString(strings.TrimSpace(parts[1]))
			}
		}
		if !matched {
			continue
		}
		ruleTriggered = rule.Name
		ruleWarning = strings.TrimSpace(rule.WarningMessage)
		ruleAction := logstore.NormalizeGuardRuleAction(rule.Action)
		if ruleAction == "BLOCK" {
			return false, "Blocked", ruleTriggered, ruleWarning, "", "violation"
		}
		if ruleAction == "REDACT" {
			allowed = true
			action = "Redacted"
			securityVerdict = "warning"
		}
		if ruleAction == "WARN" {
			allowed = true
			action = "Warned"
			securityVerdict = "warning"
		}
	}
	// Regex rules are the only rule engine: no match on real content means clear.
	if action == "Allowed" && prompt != "" {
		securityVerdict = "clear"
	}
	return allowed, action, ruleTriggered, ruleWarning, evalError, securityVerdict
}

func metadataBool(metadata map[string]any, key string) bool {
	if metadata == nil {
		return false
	}
	v, ok := metadata[key]
	if !ok || v == nil {
		return false
	}
	switch t := v.(type) {
	case bool:
		return t
	case string:
		s := strings.ToLower(strings.TrimSpace(t))
		return s == "1" || s == "true" || s == "yes"
	case float64:
		return t != 0
	case int:
		return t != 0
	default:
		return false
	}
}

func securityVerdictCategory(verdict string) string {
	switch verdict {
	case "clear":
		return "GUARD_RULE_CLEAR"
	case "violation":
		return "GUARD_RULE_VIOLATION"
	case "warning":
		return "GUARD_RULE_REDACT"
	default:
		return ""
	}
}

// securityVerdictMessage returns a short human-readable status for the proxy/UI.
func securityVerdictMessage(verdict, ruleTriggered string) string {
	rule := strings.TrimSpace(ruleTriggered)
	switch strings.ToLower(strings.TrimSpace(verdict)) {
	case "clear":
		return "no policy violation detected"
	case "violation":
		if rule != "" {
			return fmt.Sprintf("blocked by rule: %s", rule)
		}
		return "policy violation detected"
	case "warning":
		if rule != "" {
			return fmt.Sprintf("matched rule: %s", rule)
		}
		return "policy match — review before sending"
	case "eval_failed":
		return "security evaluation failed"
	case "not_evaluated":
		return "security evaluation skipped"
	default:
		if rule != "" {
			return rule
		}
		return "security status unknown"
	}
}

// buildGuardEvalContent merges the user prompt with any extracted document text
// so Guard Rules can scan both the chat text and file contents together.
func buildGuardEvalContent(prompt, extractedText string) string {
	fullText := strings.TrimSpace(prompt)
	extracted := strings.TrimSpace(extractedText)
	if extracted == "" {
		return fullText
	}
	if fullText != "" {
		return fullText + "\n\n[Extracted Document Text]:\n" + extracted
	}
	return "[Extracted Document Text]:\n" + extracted
}

func guardActionRank(action string) int {
	switch strings.ToLower(strings.TrimSpace(action)) {
	case "blocked", "block":
		return 3
	case "redacted", "redact", "warned", "warn":
		return 2
	default:
		return 1
	}
}

func markUnscannedFilePrediction(logEntry *logstore.BrowserAILog) {
	if logEntry == nil || logEntry.Action == "Blocked" {
		return
	}
	logEntry.Status = "Allowed (not scanned: no extractable file content)"
	logEntry.RiskScore = 50
	logEntry.PredictiveRisk = "MEDIUM"
	logEntry.PredictedCategory = "UNSCANNED_FILE"
	logEntry.RuleTriggered = ""
}

func applyScanGuardPrediction(logEntry *logstore.BrowserAILog, action, ruleName string) bool {
	if logEntry == nil {
		return false
	}
	switch strings.ToLower(strings.TrimSpace(action)) {
	case "blocked", "block":
		logEntry.Action = "Blocked"
		logEntry.Status = "Blocked (Guard Rule)"
		if ruleName != "" {
			logEntry.Status = fmt.Sprintf("Blocked (%s)", ruleName)
		}
		logEntry.RiskScore = 90
		logEntry.PredictiveRisk = "HIGH"
		logEntry.PredictedCategory = "GUARD_RULE_VIOLATION"
	case "redacted", "redact":
		logEntry.Action = "Redacted"
		logEntry.Status = "Redacted (Guard Rule)"
		if ruleName != "" {
			logEntry.Status = fmt.Sprintf("Redacted (%s)", ruleName)
		}
		logEntry.RiskScore = 65
		logEntry.PredictiveRisk = "MEDIUM"
		logEntry.PredictedCategory = "GUARD_RULE_REDACT"
	case "warned", "warn", "alert":
		logEntry.Action = "Warned"
		logEntry.Status = "Warned (Guard Rule)"
		if ruleName != "" {
			logEntry.Status = fmt.Sprintf("Warned (%s)", ruleName)
		}
		logEntry.RiskScore = 40
		logEntry.PredictiveRisk = "LOW"
		logEntry.PredictedCategory = "GUARD_RULE_WARNING"
	case "held":
		// Sibling FULL STOP — clean file not sent; not a WARN rule match.
		logEntry.Action = "Held"
		logEntry.Status = "Allowed (held - not sent)"
		logEntry.RuleTriggered = ""
		logEntry.RiskScore = 35
		logEntry.PredictiveRisk = "LOW"
		logEntry.PredictedCategory = "FILE_HELD_FULL_STOP"
	case "allowed", "allow":
		logEntry.Action = "Allowed"
		logEntry.Status = "Allowed (Guard Rules: no match)"
		logEntry.RuleTriggered = ""
		logEntry.PredictedCategory = "GUARD_RULE_CLEAR"
	default:
		return false
	}
	if logEntry.Action != "Allowed" && logEntry.Action != "Held" {
		logEntry.RuleTriggered = ruleName
	}
	return true
}

// applyScanGuardFromMetadata uses the proxy's guard scan result (regex + bot already evaluated on Send).
func (h *BrowserAIHandler) applyScanGuardFromMetadata(ctx *fasthttp.RequestCtx, logEntry *logstore.BrowserAILog, metadata map[string]any, ruleWarning *string) bool {
	if logEntry == nil || metadata == nil {
		return false
	}
	decided := metadataBool(metadata, "scan_guard_decided")
	if !decided {
		return false
	}
	// Proxy marked "evaluated" but bot actually failed — do not stamp security OK; re-run below.
	if evalErr := getMetadataString(metadata, "scan_guard_eval_error"); evalErr != "" {
		return false
	}
	action := strings.TrimSpace(getMetadataString(metadata, "scan_guard_action"))
	if action == "" {
		return false
	}
	// Keep stricter InterceptPrompt regex result — never downgrade Blocked/Redacted to Allowed.
	if guardActionRank(logEntry.Action) > guardActionRank(action) {
		return true
	}
	if logEntry.Action == "Blocked" {
		return true
	}
	ruleName := getMetadataString(metadata, "scan_rule_triggered")
	warn := getMetadataString(metadata, "scan_warning_message")

	if !applyScanGuardPrediction(logEntry, action, ruleName) {
		return false
	}
	if warn != "" && ruleWarning != nil {
		*ruleWarning = warn
	}
	_ = h.manager.UpdateLogRuleViolation(ctx, logEntry.ID, logEntry.Action, logEntry.Status, logEntry.RuleTriggered, logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory)
	return true
}

// interceptFile accepts multipart metadata + optional file bytes from Guard/proxy.
// Filename + extracted text are permanent in Prompt Logs.
// File bytes are stored temporarily (~10 minutes) for View/Download, then deleted.
func writeGuardFeatureOff(ctx *fasthttp.RequestCtx, prompt string) {
	SendJSON(ctx, map[string]any{
		"status":           "success",
		"allowed":          true,
		"action":           "Allowed",
		"rule_triggered":   "",
		"warning_message":  "",
		"forward_prompt":   prompt,
		"redacted_prompt":  prompt,
		"feature_disabled": true,
	})
}

func (h *BrowserAIHandler) interceptFile(ctx *fasthttp.RequestCtx) {
	if !h.verifyInterceptSecurity(ctx) {
		return
	}
	if !featureflags.ActiveEnabled(featureflags.FlagBrowserFileScan) {
		writeGuardFeatureOff(ctx, "")
		return
	}
	h.ensureDB(ctx)

	form, err := ctx.MultipartForm()
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "expected multipart form")
		return
	}

	getForm := func(key string) string {
		if form.Value == nil {
			return ""
		}
		vals := form.Value[key]
		if len(vals) == 0 {
			return ""
		}
		return strings.TrimSpace(vals[0])
	}

	platform := getForm("platform")
	prompt := getForm("prompt")
	clientIP := getForm("client_ip")
	agentID := getForm("agent_id")
	agentHostname := getForm("agent_hostname")
	agentType := getForm("agent_type")
	metaRaw := getForm("metadata")
	contentTypeHint := getForm("content_type")

	metadata := map[string]any{}
	if metaRaw != "" {
		_ = sonic.Unmarshal([]byte(metaRaw), &metadata)
	}
	if metadata == nil {
		metadata = map[string]any{}
	}
	if clientIP == "" {
		clientIP = ctx.RemoteIP().String()
	}
	if platform == "" {
		platform = "Browser AI"
	}
	if agentID != "" {
		metadata["agent_id"] = agentID
	}
	if agentHostname != "" {
		metadata["agent_hostname"] = agentHostname
	}
	if agentType == "" {
		if v, ok := metadata["agent_type"].(string); ok {
			agentType = v
		}
	}
	if agentType != "" {
		metadata["agent_type"] = logstore.NormalizeBrowserAIAgentType(agentType)
	}
	metadata["upload_scan"] = true

	fileName := getForm("file_name")
	if fileName != "" {
		metadata["file_name"] = fileName
	}
	if prompt == "" {
		if fileName != "" {
			prompt = fileName
		} else {
			prompt = "file"
		}
	}

	// Optional file part for temp View (does not affect extract/predict — already done on proxy).
	uploadName, uploadBytes, uploadErr := readMultipartUploadFile(form.File)
	if uploadErr != nil {
		// Keep logging even if temp file store is rejected (size etc.)
		uploadBytes = nil
	}
	if fileName == "" && uploadName != "" {
		fileName = uploadName
		metadata["file_name"] = fileName
	}

	formExtractedText := getForm("extracted_text")
	extractedText := strings.TrimSpace(getMetadataString(metadata, "extracted_text"))
	if extractedText == "" && formExtractedText != "" {
		extractedText = strings.TrimSpace(formExtractedText)
	}
	if extractedText == "" && len(uploadBytes) > 0 {
		extractedText = extractFileTextFallback(uploadBytes, fileName)
	}
	if extractedText != "" {
		metadata["extracted_text"] = extractedText
	}

	fileMetaDomain := strings.ToLower(strings.TrimSpace(getMetadataString(metadata, "domain")))
	fileMetaURL := strings.ToLower(strings.TrimSpace(getMetadataString(metadata, "url")))
	if strings.EqualFold(platform, "localhost") ||
		h.manager.ShouldSkipInternalTraffic(safeCtx(ctx), platform, fileMetaDomain, fileMetaURL) ||
		strings.Contains(fileMetaURL, "localhost:") || strings.Contains(fileMetaURL, "127.0.0.1:") ||
		strings.Contains(fileMetaURL, "/workspace/") {
		SendJSON(ctx, map[string]any{
			"status":          "success",
			"allowed":         true,
			"action":          "Allowed",
			"rule_triggered":  "",
			"warning_message": "",
		})
		return
	}

	// Files of one Send share its ID and may share a name ("image.png" x 3): the file's own ID wins.
	fileSendID, _ := metadata["file_row_id"].(string)
	if fileSendID = strings.TrimSpace(fileSendID); fileSendID == "" {
		if fileSendID = promptSendID(metadata); fileSendID != "" {
			if n, ok := metadata["multi_file_index"]; ok {
				fileSendID = fmt.Sprintf("%s#%v", fileSendID, n)
			}
		}
	}
	fileDedupeKeys := getFileDedupeKeys(agentID, clientIP, platform, fileName, prompt)
	if fileSendID != "" {
		fileDedupeKeys = append([]string{"feid:" + fileSendID + ":" + strings.ToLower(strings.TrimSpace(fileName))}, fileDedupeKeys...)
	}
	// Same send_id, or a same-instant packet retry. A new send_id logs again.
	if cachedBytes, hit := collapseIncomingPrompt(fileDedupeKeys, fileSendID); hit {
		rememberPromptSendID(fileDedupeKeys, fileSendID)
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/json; charset=utf-8")
		ctx.SetBody(cachedBytes)
		return
	}
	waitChF, isFirstF := reservePromptInFlight(fileDedupeKeys)
	if !isFirstF && waitChF != nil {
		select {
		case <-waitChF:
			if cachedBytes, hit := collapseIncomingPrompt(fileDedupeKeys, fileSendID); hit {
				rememberPromptSendID(fileDedupeKeys, fileSendID)
				ctx.SetStatusCode(fasthttp.StatusOK)
				ctx.SetContentType("application/json; charset=utf-8")
				ctx.SetBody(cachedBytes)
				return
			}
		case <-time.After(400 * time.Millisecond):
		}
	} else if isFirstF {
		defer releasePromptInFlight(fileDedupeKeys)
	}

	logEntry, ruleWarning, err := h.manager.InterceptPrompt(ctx, platform, prompt, clientIP, metadata)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	uploadImages := parseUploadImagesMetadata(metadata)
	if len(uploadImages) == 0 && len(uploadBytes) > 0 {
		lowerFn := strings.ToLower(fileName)
		isImg := strings.HasPrefix(contentTypeHint, "image/") ||
			strings.HasSuffix(lowerFn, ".png") ||
			strings.HasSuffix(lowerFn, ".jpg") ||
			strings.HasSuffix(lowerFn, ".jpeg") ||
			strings.HasSuffix(lowerFn, ".webp") ||
			strings.HasSuffix(lowerFn, ".bmp") ||
			strings.HasSuffix(lowerFn, ".gif")
		if isImg {
			mime := contentTypeHint
			if !strings.HasPrefix(mime, "image/") {
				ext := strings.TrimPrefix(filepath.Ext(lowerFn), ".")
				if ext == "jpg" {
					ext = "jpeg"
				}
				if ext == "" {
					ext = "png"
				}
				mime = "image/" + ext
			}
			b64 := base64.StdEncoding.EncodeToString(uploadBytes)
			uploadImages = []string{"data:" + mime + ";base64," + b64}
		}
	}
	scanApplied := h.applyScanGuardFromMetadata(ctx, logEntry, metadata, &ruleWarning)
	evalContent := buildGuardEvalContent(prompt, extractedText)

	// Evaluate Regex & Mathematical Checksum Guard Rules on extracted file content
	if logEntry.Action != "Blocked" && extractedText != "" {
		for _, rule := range h.guardRulesForAgent(ctx, agentID) {
			if rulePatternMatches(rule, evalContent) {
				ruleAction := logstore.NormalizeGuardRuleAction(rule.Action)
				logEntry.RuleTriggered = rule.Name
				ruleWarning = rule.WarningMessage
				sevScore, sevLabel := logstore.GuardSeverityScore(rule.Severity)
				if ruleAction == "BLOCK" {
					logEntry.Action = "Blocked"
					logEntry.Status = fmt.Sprintf("Blocked (%s)", rule.Name)
					logEntry.RiskScore = sevScore
					if logEntry.RiskScore < 70 {
						logEntry.RiskScore = 85
					}
					logEntry.PredictiveRisk = sevLabel
					if logEntry.PredictiveRisk == "LOW" || logEntry.PredictiveRisk == "MEDIUM" {
						logEntry.PredictiveRisk = "HIGH"
					}
					logEntry.PredictedCategory = "SECURITY_POLICY_VIOLATION"
					break
				} else if ruleAction == "REDACT" {
					logEntry.Action = "Redacted"
					logEntry.Status = fmt.Sprintf("Redacted (%s)", rule.Name)
					logEntry.RiskScore = sevScore
					if logEntry.RiskScore > 70 {
						logEntry.RiskScore = 60
					}
					if logEntry.RiskScore < 40 {
						logEntry.RiskScore = 45
					}
					logEntry.PredictiveRisk = "MEDIUM"
					logEntry.PredictedCategory = "SUSPICIOUS_CONTENT"
					break
				} else if ruleAction == "WARN" {
					logEntry.Action = "Warned"
					logEntry.Status = fmt.Sprintf("Warned (%s)", rule.Name)
					logEntry.RiskScore = sevScore
					logEntry.PredictiveRisk = "LOW"
					logEntry.PredictedCategory = "SUSPICIOUS_CONTENT"
					break
				}
			}
		}
	}

	// Accurate Token & Cost Calculation for File Uploads
	if extractedText != "" {
		fileToks := logstore.CountAccurateTokens(extractedText)
		if fileToks > 0 {
			totalToks := logEntry.PromptTokens + fileToks
			logEntry.PromptTokens = totalToks
			logEntry.EstTokens = totalToks
			logEntry.TotalTokens = totalToks + logEntry.CompletionTokens
			logEntry.Cost = logstore.CalculateBrowserAICost(logEntry.Platform, "", totalToks, logEntry.CompletionTokens, logEntry.AudioDurationSec)
			_ = h.manager.UpdateLogTokensAndCost(ctx, logEntry.ID, totalToks, logEntry.CompletionTokens, logEntry.TotalTokens, logEntry.AudioDurationSec, logEntry.Cost)
		}
	}
	_ = h.manager.UpdateLogRuleViolation(ctx, logEntry.ID, logEntry.Action, logEntry.Status, logEntry.RuleTriggered, logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory)

	if !scanApplied && logEntry.Action == "Allowed" && extractedText == "" && len(uploadImages) == 0 {
		markUnscannedFilePrediction(logEntry)
		_ = h.manager.UpdateLogRuleViolation(ctx, logEntry.ID, logEntry.Action, logEntry.Status, logEntry.RuleTriggered, logEntry.RiskScore, logEntry.PredictiveRisk, logEntry.PredictedCategory)
	}

	safeName := sanitizeAttachmentFileName(fileName)
	if safeName != "" {
		logEntry.AttachmentName = safeName
		// Permanent filename on the log (even if temp file store is skipped).
		_ = h.manager.UpdateLogAttachment(ctx, logEntry.ID, safeName, "", contentTypeHint)
	}

	if len(uploadBytes) > 0 {
		stored, ctype, storeErr := storeBrowserAIAttachment(logEntry.ID, safeName, uploadBytes, contentTypeHint)
		if storeErr == nil && stored != "" {
			ttl, _ := getBrowserAIAttachmentTTL(h.manager)
			exp := time.Now().Add(ttl)
			rel := "attachments/" + stored
			if ctype == "application/pdf" || strings.HasSuffix(strings.ToLower(stored), ".pdf") {
				rel = "pdf/" + stored
			}
			if err := h.manager.UpdateLogAttachmentMeta(ctx, logEntry.ID, safeName, stored, ctype, int64(len(uploadBytes)), rel, &exp); err == nil {
				logEntry.AttachmentStoredName = stored
				logEntry.AttachmentContentType = ctype
				logEntry.AttachmentName = safeName
				logEntry.AttachmentSizeBytes = int64(len(uploadBytes))
				logEntry.AttachmentPath = rel
				logEntry.AttachmentExpiresAt = &exp
			}
		}
	}

	// Opportunistic cleanup of expired temp files
	go purgeExpiredBrowserAIAttachments(h.manager)

	respMap := map[string]any{
		"status":          "success",
		"allowed":         logEntry.Action == "Allowed" || logEntry.Action == "Warned" || logEntry.Action == "Redacted",
		"action":          logEntry.Action,
		"rule_triggered":  logEntry.RuleTriggered,
		"warning_message": ruleWarning,
		"log":             logEntry,
	}
	if respBytes, err := sonic.Marshal(respMap); err == nil {
		if len(fileDedupeKeys) > 0 {
			savePromptDedupeSend(fileDedupeKeys, respBytes, fileSendID)
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/json; charset=utf-8")
		ctx.SetBody(respBytes)
		return
	}
	SendJSON(ctx, respMap)
}

func (h *BrowserAIHandler) getAttachment(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id := ctx.UserValue("id")
	idStr, _ := id.(string)
	idStr = strings.TrimSpace(idStr)
	if idStr == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "missing attachment id")
		return
	}
	logEntry, err := h.manager.GetLogByID(ctx, idStr)
	if err != nil || logEntry == nil {
		SendError(ctx, fasthttp.StatusNotFound, "attachment not found")
		return
	}
	name := strings.TrimSpace(logEntry.AttachmentName)
	if name == "" {
		name = "attachment"
	}
	stored := strings.TrimSpace(logEntry.AttachmentStoredName)
	ttl, retStr := getBrowserAIAttachmentTTL(h.manager)
	expiredMsg := fmt.Sprintf("file expired (retention period %s); log and filename remain", retStr)
	if stored == "" {
		SendError(ctx, fasthttp.StatusGone, expiredMsg)
		return
	}
	path, err := resolveBrowserAIAttachmentPath(stored)
	if err != nil {
		// The database copy is written in the background, so another node may not see it yet.
		// Drop the link only once the retention window is over.
		if time.Since(logEntry.Timestamp) < ttl {
			SendError(ctx, fasthttp.StatusNotFound, "file copy is not available on this server yet; try again shortly")
			return
		}
		_ = h.manager.ClearLogAttachmentFile(ctx, logEntry.ID)
		SendError(ctx, fasthttp.StatusGone, expiredMsg)
		return
	}
	if browserAIAttachmentExpired(path, ttl) {
		_ = os.Remove(path)
		_ = h.manager.ClearLogAttachmentFile(ctx, logEntry.ID)
		SendError(ctx, fasthttp.StatusGone, expiredMsg)
		return
	}
	data, err := os.ReadFile(path)
	if err != nil {
		_ = h.manager.ClearLogAttachmentFile(ctx, logEntry.ID)
		SendError(ctx, fasthttp.StatusGone, expiredMsg)
		return
	}
	ctype := sniffAttachmentContentType(data, name, logEntry.AttachmentContentType)
	if len(data) >= 5 && string(data[:5]) == "%PDF-" {
		ctype = "application/pdf"
	} else if len(data) > 0 && (data[0] == '{' || data[0] == '[') && !plainTextExt(name) {
		ctype = "application/json; charset=utf-8"
	}
	if ctype == "" {
		ctype = "application/octet-stream"
	}
	download := string(ctx.QueryArgs().Peek("download")) == "1" ||
		strings.EqualFold(string(ctx.QueryArgs().Peek("download")), "true")

	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetContentType(ctype)
	ctx.Response.Header.Set("Cache-Control", "private, max-age=60")
	if download {
		ctx.Response.Header.Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s"`, strings.ReplaceAll(name, `"`, "")))
	} else {
		ctx.Response.Header.Set("Content-Disposition", fmt.Sprintf(`inline; filename="%s"`, strings.ReplaceAll(name, `"`, "")))
	}
	ctx.SetBody(data)
}

var xmlTagRegex = regexp.MustCompile(`<[^>]+>`)

func stripXMLTags(xmlStr string) string {
	cleaned := xmlTagRegex.ReplaceAllString(xmlStr, " ")
	return strings.Join(strings.Fields(cleaned), " ")
}

// extractFileTextFallback pulls clean text or printable ASCII/UTF-16 strings from raw upload bytes
// so Guard Rules always evaluate file contents even if proxy or agent did not pre-extract.
func extractFileTextFallback(data []byte, filename string) string {
	if len(data) == 0 {
		return ""
	}
	lowerFn := strings.ToLower(filename)

	// Encrypted OLE Office (password-protected .docx/.xlsx stored as CFB)
	if len(data) >= 512 && bytes.HasPrefix(data, []byte{0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1}) {
		head := data
		if len(head) > 8192 {
			head = head[:8192]
		}
		if bytes.Contains(head, []byte("EncryptedPackage")) ||
			bytes.Contains(head, []byte("EncryptionInfo")) ||
			bytes.Contains(head, []byte("E\x00n\x00c\x00r\x00y\x00p\x00t\x00e\x00d\x00P\x00a\x00c\x00k\x00a\x00g\x00e")) {
			return "[ENCRYPTED_FILE: Password-Protected Office Document]"
		}
	}

	// PDF: harvest literal strings when proxy/agent skipped extract
	if bytes.HasPrefix(data, []byte("%PDF")) || strings.HasSuffix(lowerFn, ".pdf") {
		if pdfTxt := extractPDFLiteralStringsFallback(data); len(pdfTxt) > 10 {
			return pdfTxt
		}
	}

	// 0. Office OpenXML (.docx, .xlsx, .pptx) — body + headers/footers/notes/sharedStrings
	if bytes.HasPrefix(data, []byte("PK\x03\x04")) || strings.HasSuffix(lowerFn, ".docx") || strings.HasSuffix(lowerFn, ".xlsx") || strings.HasSuffix(lowerFn, ".pptx") ||
		strings.HasSuffix(lowerFn, ".docm") || strings.HasSuffix(lowerFn, ".xlsm") || strings.HasSuffix(lowerFn, ".pptm") {
		if zr, zErr := zip.NewReader(bytes.NewReader(data), int64(len(data))); zErr == nil {
			var docText strings.Builder
			for _, zf := range zr.File {
				zName := strings.ToLower(zf.Name)
				keep := false
				switch {
				case strings.HasPrefix(zName, "word/") && strings.HasSuffix(zName, ".xml"):
					keep = true
				case strings.HasPrefix(zName, "xl/") && strings.HasSuffix(zName, ".xml"):
					keep = true
				case strings.HasPrefix(zName, "ppt/slides/") && strings.HasSuffix(zName, ".xml"):
					keep = true
				case strings.HasPrefix(zName, "ppt/notesslides/") && strings.HasSuffix(zName, ".xml"):
					keep = true
				case strings.Contains(zName, "sharedstrings.xml"):
					keep = true
				case (strings.HasPrefix(zName, "ppt/charts/") || strings.HasPrefix(zName, "word/charts/") || strings.HasPrefix(zName, "xl/charts/")) && strings.HasSuffix(zName, ".xml"):
					keep = true
				}
				if !keep {
					continue
				}
				if rc, err := zf.Open(); err == nil {
					content, _ := io.ReadAll(io.LimitReader(rc, 4*1024*1024))
					_ = rc.Close()
					clean := stripXMLTags(string(content))
					if clean != "" {
						if docText.Len() > 0 {
							docText.WriteString(" ")
						}
						docText.WriteString(clean)
						if docText.Len() > 80000 {
							break
						}
					}
				}
			}
			resDoc := strings.TrimSpace(docText.String())
			if len(resDoc) > 10 {
				return resDoc
			}
		}
	}
	// 1. Plain text / UTF-8 decode
	if utf8.Valid(data) {
		printable := true
		for _, r := range string(data) {
			if r < 32 && r != '\n' && r != '\r' && r != '\t' {
				printable = false
				break
			}
		}
		if printable {
			s := strings.TrimSpace(string(data))
			if len(s) > 3 {
				if len(s) > 80000 {
					return s[:80000]
				}
				return s
			}
		}
	}
	// 1b. UTF-16LE BOM plain text
	if len(data) >= 4 && data[0] == 0xff && data[1] == 0xfe {
		u16 := decodeUTF16LEPrintable(data[2:], 80000)
		if len(u16) > 3 {
			return u16
		}
	}
	// 2. Extract ASCII strings (for .exe, .bin, .so, etc.)
	var sb strings.Builder
	var current strings.Builder
	for _, b := range data {
		if b >= 32 && b <= 126 {
			current.WriteByte(b)
		} else {
			if current.Len() >= 4 {
				if sb.Len() > 0 {
					sb.WriteByte(' ')
				}
				sb.WriteString(current.String())
				if sb.Len() > 80000 {
					break
				}
			}
			current.Reset()
		}
	}
	if current.Len() >= 4 && sb.Len() < 80000 {
		if sb.Len() > 0 {
			sb.WriteByte(' ')
		}
		sb.WriteString(current.String())
	}

	// 3. Extract UTF-16LE strings (common in Windows .exe binaries)
	if sb.Len() < 40000 && len(data) >= 8 {
		u16 := decodeUTF16LEPrintable(data, 80000-sb.Len())
		if len(u16) >= 4 {
			if sb.Len() > 0 {
				sb.WriteByte(' ')
			}
			sb.WriteString(u16)
		}
	}

	res := strings.TrimSpace(sb.String())
	if len(res) > 3 {
		return res
	}
	return ""
}

func decodeUTF16LEPrintable(data []byte, limit int) string {
	if limit <= 0 || len(data) < 2 {
		return ""
	}
	var out strings.Builder
	var cur strings.Builder
	flush := func() {
		if cur.Len() >= 4 {
			if out.Len() > 0 {
				out.WriteByte(' ')
			}
			out.WriteString(cur.String())
		}
		cur.Reset()
	}
	for i := 0; i+1 < len(data); i += 2 {
		if data[i] >= 32 && data[i] <= 126 && data[i+1] == 0 {
			cur.WriteByte(data[i])
			continue
		}
		flush()
		if out.Len() >= limit {
			break
		}
	}
	flush()
	return strings.TrimSpace(out.String())
}

func extractPDFLiteralStringsFallback(data []byte) string {
	if len(data) == 0 {
		return ""
	}
	var out strings.Builder
	for i := 0; i < len(data); i++ {
		if data[i] != '(' {
			continue
		}
		j := i + 1
		var cur strings.Builder
		for j < len(data) && j-i < 4000 {
			c := data[j]
			if c == ')' && j > i && data[j-1] != '\\' {
				break
			}
			if c >= 32 && c <= 126 {
				cur.WriteByte(c)
			} else if c == '\n' || c == '\r' || c == '\t' {
				cur.WriteByte(' ')
			}
			j++
		}
		s := strings.TrimSpace(cur.String())
		if len(s) >= 4 {
			if out.Len() > 0 {
				out.WriteByte('\n')
			}
			out.WriteString(s)
			if out.Len() > 80000 {
				break
			}
		}
		i = j
	}
	return strings.TrimSpace(out.String())
}

// looksLikeImageBytes reports whether data starts with a known image container signature.
func looksLikeImageBytes(data []byte) bool {
	if len(data) < 12 {
		return false
	}
	switch {
	case data[0] == 0xff && data[1] == 0xd8 && data[2] == 0xff:
		return true // JPEG
	case len(data) >= 8 && string(data[:8]) == "\x89PNG\r\n\x1a\n":
		return true // PNG
	case string(data[:6]) == "GIF87a" || string(data[:6]) == "GIF89a":
		return true // GIF
	case string(data[:4]) == "RIFF" && string(data[8:12]) == "WEBP":
		return true // WebP
	case data[0] == 'B' && data[1] == 'M':
		return len(data) >= 26 // BMP
	case string(data[:4]) == "II*\x00" || string(data[:4]) == "MM\x00*":
		return true // TIFF
	case len(data) >= 12 && string(data[4:8]) == "ftyp":
		brand := string(data[8:12])
		switch brand {
		case "heic", "heix", "mif1", "msf1", "avif", "avis", "heim", "heis":
			return true // HEIC / AVIF
		}
	}
	return false
}


// appGeneratedTextRes match text an AI app or the browser produces on its own: the hidden
// "make a title for this chat" request desktop apps send, and browser console warnings.
var appGeneratedTextRes = []*regexp.Regexp{
	regexp.MustCompile(`(?i)^\s*You are a helpful assistant\.\s*You will be presented with (?:a|the) user(?:'s)? (?:prompt|message|request)`),
	regexp.MustCompile(`(?i)^\s*(?:Generate|Write|Create|Provide) a (?:short|concise|brief) (?:title|name) for (?:this|the following) (?:conversation|chat|task|prompt)`),
	regexp.MustCompile(`(?i)^\s*(?:\[Violation\]\s*)?Potential permissions policy violation:`),
	regexp.MustCompile(`(?i)^\s*Permissions policy violation:\s*\S+ is not allowed in this document\.?\s*$`),
}

func isAppGeneratedText(prompt string) bool {
	head := prompt
	if len(head) > 600 {
		head = head[:600]
	}
	for _, rx := range appGeneratedTextRes {
		if rx.MatchString(head) {
			return true
		}
	}
	return false
}
