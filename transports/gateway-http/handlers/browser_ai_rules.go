package handlers

import (
	"fmt"
	"regexp"
	"strings"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

func (h *BrowserAIHandler) getRules(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	// Hot path for Guard polls — use short TTL cache (same as intercept).
	rules, err := h.getRulesCached(safeCtx(ctx))
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	forAgent := strings.EqualFold(string(ctx.QueryArgs().Peek("for")), "agent")
	if forAgent {
		agentEmail := string(ctx.QueryArgs().Peek("email"))
		agentUser := string(ctx.QueryArgs().Peek("username"))
		agentUPN := string(ctx.QueryArgs().Peek("upn"))
		agentID := string(ctx.QueryArgs().Peek("agent_id"))
		if agentID == "" {
			agentID = string(ctx.Request.Header.Peek("X-Gateway-Agent-Id"))
		}
		agentEmail, agentUser, agentUPN = h.manager.ResolveAgentScopeIdentity(safeCtx(ctx), agentID, agentEmail, agentUser, agentUPN)
		org := h.manager.ResolveAgentOrgContext(safeCtx(ctx), agentEmail, agentUser, agentUPN)
		active := make([]logstore.BrowserGuardRule, 0, len(rules))
		for _, r := range rules {
			if !r.Active {
				continue
			}
			if !logstore.ScopeAppliesToAgent(r.ScopeType, r.ScopeID, r.ScopeLabel, agentEmail, agentUser, agentUPN, org) {
				continue
			}
			active = append(active, r)
		}
		active = logstore.MergeAgentRules(active)
		out := make([]map[string]any, 0, len(active))
		for _, r := range active {
			// Lite payload: pattern + action for local regex.
			row := map[string]any{
				"id":              r.ID,
				"name":            r.Name,
				"description":     r.Description,
				"rule_type":       "regex",
				"pattern":         r.Pattern,
				"action":          r.Action,
				"severity":        r.Severity,
				"warning_message": r.WarningMessage,
				"active":          true,
				"scope_type":      r.ScopeType,
				"scope_id":        r.ScopeID,
			}
			out = append(out, row)
		}
		ctrl, _ := h.manager.GetControlsForAgent(safeCtx(ctx), agentEmail, agentUser, agentUPN, org)
		resp := map[string]any{"rules": out}
		if ctrl != nil {
			resp["enabled"] = ctrl.Enabled
			resp["block_upload"] = ctrl.BlockUpload
			resp["upload_warning"] = ctrl.UploadWarning
			resp["upload_target_websites"] = ctrl.UploadTargetWebsites
			resp["file_extension_mode"] = ctrl.FileExtensionMode
			resp["restricted_file_extensions"] = ctrl.RestrictedFileExtensions
			resp["allowed_file_extensions"] = ctrl.AllowedFileExtensions
			resp["block_file_extension"] = ctrl.BlockFileExtension
			resp["file_extension_block_message"] = ctrl.FileExtensionBlockMessage
			resp["file_extension_target_websites"] = ctrl.FileExtensionTargetWebsites
			resp["block_clipboard"] = ctrl.BlockClipboard
			resp["block_drag_drop"] = ctrl.BlockDragDrop
			resp["block_download"] = ctrl.BlockDownload
			resp["governance_target_websites"] = ctrl.GovernanceTargetWebsites
			resp["governance_block_message"] = ctrl.GovernanceBlockMessage
			resp["clipboard_target_websites"] = ctrl.ClipboardTargetWebsites
			resp["drag_drop_target_websites"] = ctrl.DragDropTargetWebsites
			resp["download_target_websites"] = ctrl.DownloadTargetWebsites
			resp["clipboard_block_message"] = ctrl.ClipboardBlockMessage
			resp["drag_drop_block_message"] = ctrl.DragDropBlockMessage
			resp["download_block_message"] = ctrl.DownloadBlockMessage
			resp["block_screenshot"] = ctrl.BlockScreenshot
			resp["screenshot_block_message"] = ctrl.ScreenshotBlockMessage
			resp["screenshot_target_websites"] = ctrl.ScreenshotTargetWebsites
			resp["enable_ollama_inspection"] = ctrl.EnableOllamaInspection
			resp["ollama_inspection_target_websites"] = ctrl.OllamaInspectionTargetWebsites
			resp["ollama_block_message"] = ctrl.OllamaBlockMessage
			resp["enable_prompt_optimization"] = ctrl.EnablePromptOptimization
			resp["enforce_corporate_domains"] = ctrl.EnforceCorporateDomains
			resp["corporate_email_domains"] = ctrl.CorporateEmailDomains
			resp["allowed_workspace_ids"] = ctrl.AllowedWorkspaceIDs
			resp["corporate_target_websites"] = ctrl.CorporateTargetWebsites
			resp["corporate_block_message"] = ctrl.CorporateBlockMessage
		}
		SendJSON(ctx, resp)
		return
	}
	scopeType := string(ctx.QueryArgs().Peek("scope_type"))
	if scopeType != "" {
		ids := h.expandScopeFilterIDs(ctx, scopeType, strings.Split(string(ctx.QueryArgs().Peek("scope_ids")), ","))
		filtered := make([]logstore.BrowserGuardRule, 0, len(rules))
		for _, r := range rules {
			if logstore.MatchGovernanceScopeFilter(r.ScopeType, r.ScopeID, scopeType, ids) {
				filtered = append(filtered, r)
			}
		}
		rules = filtered
	}
	SendJSON(ctx, map[string]any{"rules": rules})
}

func (h *BrowserAIHandler) createRule(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	// Bulk import payload {"rules":[...],"overwrite":bool} on POST /rules — same handler as /rules/import.
	// Lets import work even when a reverse proxy or older route table only exposes POST /rules.
	var peek map[string]any
	if err := sonic.Unmarshal(ctx.PostBody(), &peek); err == nil {
		if _, ok := peek["rules"]; ok {
			h.importRules(ctx)
			return
		}
	}
	var rule logstore.BrowserGuardRule
	if err := sonic.Unmarshal(ctx.PostBody(), &rule); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	if strings.TrimSpace(rule.Name) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Rule name is required")
		return
	}
	// Guard Rules are regex only.
	rule.RuleType = "regex"
	if strings.TrimSpace(rule.Pattern) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Regex pattern is required")
		return
	}
	if err := validateGuardRegexPattern(rule.Pattern); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	if err := h.manager.CreateRule(ctx, &rule); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	h.invalidateRulesCache()
	SendJSON(ctx, map[string]any{"status": "success", "rule": rule})
}

func isReservedBrowserAIRulePathID(id string) bool {
	switch strings.ToLower(strings.TrimSpace(id)) {
	case "import", "generate-regex":
		return true
	default:
		return false
	}
}

func (h *BrowserAIHandler) updateRule(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing rule ID")
		return
	}
	if isReservedBrowserAIRulePathID(id) {
		SendError(ctx, fasthttp.StatusMethodNotAllowed, "Use POST /api/browser-ai/rules/import for bulk import")
		return
	}
	var updates map[string]any
	if err := sonic.Unmarshal(ctx.PostBody(), &updates); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}

	// Guard Rules are regex only: ignore legacy AI Guard Bot fields.
	for _, k := range []string{"bot_prompt", "bot_provider", "bot_model", "bot_reference_image", "bot_reference_image_type"} {
		delete(updates, k)
	}
	if _, ok := updates["rule_type"]; ok {
		updates["rule_type"] = "regex"
	}

	if raw, ok := updates["pattern"]; ok {
		pattern, _ := raw.(string)
		if strings.TrimSpace(pattern) == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "Regex pattern is required for Regex rule")
			return
		}
		if err := validateGuardRegexPattern(pattern); err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, err.Error())
			return
		}
	}

	if err := h.manager.UpdateRule(ctx, id, updates); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	h.invalidateRulesCache()
	SendJSON(ctx, map[string]any{"status": "success"})
}

// validateGuardRegexPattern rejects patterns the gateway (Go RE2) cannot compile, and
// RE2-only constructs the browser proxy's Python engine reads differently, so a saved
// rule behaves the same at the gateway, in the proxy and in the extension.
func validateGuardRegexPattern(pattern string) error {
	if _, err := logstore.CompileGuardRegex(pattern); err != nil {
		return fmt.Errorf("invalid regex (RE2 syntax — lookahead/lookbehind and backreferences are not supported): %v", err)
	}
	for _, construct := range []string{`\p{`, `\P{`, `[[:`} {
		if strings.Contains(pattern, construct) {
			return fmt.Errorf("pattern uses %q, which the browser proxy cannot evaluate; use explicit character classes such as [A-Za-z] or [0-9]", construct)
		}
	}
	return nil
}

func (h *BrowserAIHandler) deleteRule(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	id, ok := ctx.UserValue("id").(string)
	if !ok || id == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing rule ID")
		return
	}
	if isReservedBrowserAIRulePathID(id) {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid rule ID")
		return
	}
	if err := h.manager.DeleteRule(ctx, id); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	h.invalidateRulesCache()
	SendJSON(ctx, map[string]any{"status": "success"})
}

type importRulesPayload struct {
	Rules      []importRuleItem `json:"rules"`
	Overwrite  bool             `json:"overwrite"`
	ScopeType  string           `json:"scope_type,omitempty"`
	ScopeID    string           `json:"scope_id,omitempty"`
	ScopeLabel string           `json:"scope_label,omitempty"`
}

// importRuleItem accepts spreadsheet / API rows. Active defaults to true when omitted.
type importRuleItem struct {
	Name           string `json:"name"`
	RuleType       string `json:"rule_type"`
	Pattern        string `json:"pattern"`
	Severity       string `json:"severity"`
	Action         string `json:"action"`
	WarningMessage string `json:"warning_message"`
	Description    string `json:"description"`
	Active         *bool  `json:"active"`
}

func normalizeImportedRulePattern(raw string) string {
	p := strings.TrimSpace(raw)
	if p == "" {
		return ""
	}
	if strings.HasPrefix(p, "\\b") || strings.HasPrefix(p, "^") || strings.HasPrefix(p, "(?") {
		return p
	}
	// Real regexes (quantifiers like {3,5}, classes, alternation of tokens) must not be
	// split on , or | into escaped literals. $ ^ . are excluded: they appear in keywords.
	if strings.ContainsAny(p, `\[]{}()*+?`) {
		if _, err := regexp.Compile(p); err == nil {
			return p
		}
	}
	if strings.ContainsAny(p, ",\n\r;|") {
		parts := strings.FieldsFunc(p, func(r rune) bool {
			return r == ',' || r == '\n' || r == '\r' || r == ';' || r == '|'
		})
		isWordChar := func(c rune) bool {
			return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'
		}
		var clean []string
		var bounded []string
		allWordBounded := true
		for _, part := range parts {
			t := strings.TrimSpace(part)
			if t == "" {
				continue
			}
			runes := []rune(t)
			escaped := regexp.QuoteMeta(t)
			clean = append(clean, escaped)
			hasWordStart := isWordChar(runes[0])
			hasWordEnd := isWordChar(runes[len(runes)-1])
			if !hasWordStart || !hasWordEnd {
				allWordBounded = false
			}
			prefix := ""
			suffix := ""
			if hasWordStart {
				prefix = `\b`
			}
			if hasWordEnd {
				suffix = `\b`
			}
			bounded = append(bounded, prefix+escaped+suffix)
		}
		if len(clean) > 1 {
			if allWordBounded {
				return `\b(?:` + strings.Join(clean, "|") + `)\b`
			}
			return `(?:` + strings.Join(bounded, "|") + `)`
		} else if len(clean) == 1 {
			return bounded[0]
		}
	}
	return p
}

func (h *BrowserAIHandler) importRules(ctx *fasthttp.RequestCtx) {
	h.ensureDB(ctx)
	var payload importRulesPayload
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	if len(payload.Rules) == 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "No rules provided for import")
		return
	}
	if err := logstore.ValidateGovernanceScope(payload.ScopeType, payload.ScopeID); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	importScopeType, importScopeID := logstore.NormalizeGovernanceScope(payload.ScopeType, payload.ScopeID)
	importScopeLabel := strings.TrimSpace(payload.ScopeLabel)
	if importScopeType == logstore.ScopeCommon {
		importScopeLabel = "Common"
	} else if importScopeLabel == "" {
		importScopeLabel = importScopeID
	}

	existingRules, err := h.manager.GetRules(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	existingByName := make(map[string]logstore.BrowserGuardRule, len(existingRules))
	existingByPattern := make(map[string]logstore.BrowserGuardRule, len(existingRules))
	for _, r := range existingRules {
		st, sid := logstore.NormalizeGovernanceScope(r.ScopeType, r.ScopeID)
		if st != importScopeType || sid != importScopeID {
			continue
		}
		existingByName[strings.ToLower(strings.TrimSpace(r.Name))] = r
		if strings.TrimSpace(r.Pattern) != "" {
			existingByPattern[strings.TrimSpace(r.Pattern)] = r
		}
	}

	imported := 0
	updated := 0
	skipped := 0
	alreadyExists := 0
	duplicates := 0
	failed := 0
	var errorDetails []string
	seenNames := map[string]bool{}
	seenPatterns := map[string]bool{}

	for i := range payload.Rules {
		item := payload.Rules[i]
		name := strings.TrimSpace(item.Name)
		if name == "" {
			skipped++
			errorDetails = append(errorDetails, fmt.Sprintf("Row %d: Missing rule name", i+1))
			continue
		}

		action := logstore.NormalizeGuardRuleAction(item.Action)
		if action == "" {
			action = "BLOCK"
		}

		sev := logstore.NormalizeGuardRuleSeverity(item.Severity)

		rt := "regex"

		pattern := normalizeImportedRulePattern(item.Pattern)
		warning := strings.TrimSpace(item.WarningMessage)
		description := strings.TrimSpace(item.Description)
		if warning == "" && description != "" {
			warning = description
		}

		active := true
		if item.Active != nil {
			active = *item.Active
		}

		if pattern == "" {
			skipped++
			errorDetails = append(errorDetails, fmt.Sprintf("Row %d (%s): Missing regex pattern", i+1, name))
			continue
		}
		if compileErr := validateGuardRegexPattern(pattern); compileErr != nil {
			skipped++
			errorDetails = append(errorDetails, fmt.Sprintf("Row %d (%s): %v", i+1, name, compileErr))
			continue
		}

		nameKey := strings.ToLower(name)
		if seenNames[nameKey] || seenPatterns[pattern] {
			skipped++
			duplicates++
			errorDetails = append(errorDetails, fmt.Sprintf("Row %d (%s): Duplicate rule in the file (same name or pattern) — skipped", i+1, name))
			continue
		}
		seenNames[nameKey] = true
		seenPatterns[pattern] = true

		if same, exists := existingByPattern[pattern]; exists && !strings.EqualFold(strings.TrimSpace(same.Name), name) {
			skipped++
			alreadyExists++
			errorDetails = append(errorDetails, fmt.Sprintf("Row %d (%s): Same pattern already exists as rule '%s' — skipped", i+1, name, same.Name))
			continue
		}

		if existing, exists := existingByName[nameKey]; exists {
			if payload.Overwrite {
				updateFields := map[string]any{
					"name":            name,
					"rule_type":       rt,
					"pattern":         pattern,
					"action":          action,
					"severity":        sev,
					"warning_message": warning,
					"description":     description,
					"active":          active,
					"scope_type":      importScopeType,
					"scope_id":        importScopeID,
					"scope_label":     importScopeLabel,
				}
				if err := h.manager.UpdateRule(ctx, existing.ID, updateFields); err != nil {
					failed++
					errorDetails = append(errorDetails, fmt.Sprintf("Failed to update '%s': %v", name, err))
					continue
				}
				delete(existingByPattern, strings.TrimSpace(existing.Pattern))
				existing.Pattern = pattern
				existingByPattern[pattern] = existing
				updated++
			} else {
				skipped++
				alreadyExists++
			}
			continue
		}

		rule := logstore.BrowserGuardRule{
			Name:           name,
			RuleType:       rt,
			Pattern:        pattern,
			Action:         action,
			Severity:       sev,
			WarningMessage: warning,
			Description:    description,
			Active:         active,
			ScopeType:      importScopeType,
			ScopeID:        importScopeID,
			ScopeLabel:     importScopeLabel,
		}
		if err := h.manager.CreateRule(ctx, &rule); err != nil {
			failed++
			errorDetails = append(errorDetails, fmt.Sprintf("Failed to create '%s': %v", name, err))
			continue
		}
		existingByName[nameKey] = rule
		existingByPattern[pattern] = rule
		imported++
	}

	h.invalidateRulesCache()
	SendJSON(ctx, map[string]any{
		"status":             "success",
		"imported":           imported,
		"updated":            updated,
		"skipped":            skipped,
		"already_exists":     alreadyExists,
		"duplicates_in_file": duplicates,
		"failed":             failed,
		"errors":             errorDetails,
		"total":              len(payload.Rules),
	})
}
