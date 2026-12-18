package handlers

import (
	"context"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/core/schemas"
	"github.com/valyala/fasthttp"
)









// isReasoningGuardModel detects o1/o3/R1/reasoner-style models that need more
// completion tokens and often reject response_format=json_object.
func isReasoningGuardModel(model string) bool {
	m := strings.ToLower(strings.TrimSpace(model))
	if m == "" {
		return false
	}
	markers := []string{
		"reasoner", "reasoning", "deepseek-r1", "/r1", "-r1", "r1-",
		"o1-", "o1/", "/o1", "o3-", "o3/", "/o3", "o4-",
		"thinking", "qwq",
	}
	for _, marker := range markers {
		if strings.Contains(m, marker) {
			return true
		}
	}
	return m == "o1" || m == "o3" || m == "r1"
}

// isWeakGuardEvalModel detects free/tiny/code-mini models that frequently
// reject json_object mode or return unusable structured output.
func isWeakGuardEvalModel(model string) bool {
	m := strings.ToLower(strings.TrimSpace(model))
	if m == "" {
		return false
	}
	if strings.Contains(m, ":free") || strings.HasSuffix(m, "/free") || strings.Contains(m, "-free") {
		return true
	}
	markers := []string{
		"north-mini", "mini-code", "code-mini", "tinyllama", "tiny-",
		"gemma-2b", "phi-2", "phi2", "smollm",
	}
	for _, marker := range markers {
		if strings.Contains(m, marker) {
			return true
		}
	}
	return false
}

func evaluatorChoiceText(resp *schemas.GatewayChatResponse) string {
	if resp == nil || len(resp.Choices) == 0 {
		return ""
	}
	choice := resp.Choices[0]
	if choice.Message == nil {
		return ""
	}
	return assistantMessageText(choice.Message)
}

// assistantMessageText pulls usable text from content, then reasoning/refusal.
// DeepSeek-reasoner / R1-style models often leave content empty and put the
// JSON decision only in reasoning / reasoning_content.
func assistantMessageText(msg *schemas.ChatMessage) string {
	if msg == nil {
		return ""
	}
	if msg.Content != nil {
		if msg.Content.ContentStr != nil {
			if s := strings.TrimSpace(*msg.Content.ContentStr); s != "" {
				return s
			}
		}
		var b strings.Builder
		for _, block := range msg.Content.ContentBlocks {
			if block.Text != nil {
				b.WriteString(*block.Text)
			}
			if block.Refusal != nil {
				b.WriteString(*block.Refusal)
			}
		}
		if s := strings.TrimSpace(b.String()); s != "" {
			return s
		}
	}
	if msg.ChatAssistantMessage != nil {
		if msg.Refusal != nil {
			if s := strings.TrimSpace(*msg.Refusal); s != "" {
				return s
			}
		}
		if msg.Reasoning != nil {
			if s := strings.TrimSpace(*msg.Reasoning); s != "" {
				return s
			}
		}
		for _, d := range msg.ReasoningDetails {
			if d.Text != nil {
				if s := strings.TrimSpace(*d.Text); s != "" {
					return s
				}
			}
			if d.Summary != nil {
				if s := strings.TrimSpace(*d.Summary); s != "" {
					return s
				}
			}
		}
	}
	return ""
}


// generateRegexFromPolicy turns a security-policy prompt into a RE2 regex
// using configured Model Providers models.
func (h *BrowserAIHandler) generateRegexFromPolicy(ctx *fasthttp.RequestCtx) {
	var payload struct {
		BotProvider string `json:"bot_provider"`
		BotModel    string `json:"bot_model"`
		BotPrompt   string `json:"bot_prompt"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "invalid JSON payload")
		return
	}
	policy := strings.TrimSpace(payload.BotPrompt)
	if policy == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "bot_prompt is required")
		return
	}
	provider := strings.TrimSpace(payload.BotProvider)
	model := strings.TrimSpace(payload.BotModel)

	isOllama := strings.EqualFold(provider, "ollama") || strings.EqualFold(provider, "local")
	if isOllama {
		ctrl, _ := h.manager.GetControls(ctx)
		if ctrl == nil || !ctrl.EnableOllamaInspection {
			SendError(ctx, fasthttp.StatusBadRequest, "Local Ollama is disabled in Browser Settings. Please enable it in Browser Settings first.")
			return
		}
		provider = "ollama"
		if model == "" {
			_, tModel, _, _ := GetOllamaConfig()
			model = tModel
		}
	} else {
		provider, model = applyGuardBotDefaults(provider, model)
		if provider == "" || model == "" {
			// If no provider selected, check if Ollama is available as default
			baseURL, tModel, _, isConfigured := GetOllamaConfig()
			if isConfigured && baseURL != "" {
				provider = "ollama"
				model = tModel
				isOllama = true
			} else {
				SendError(ctx, fasthttp.StatusBadRequest, "select a configured model provider and model")
				return
			}
		} else {
			providerName, modelName := resolveGuardBotModel(provider, model)
			providerName = h.canonicalGuardBotProvider(providerName)
			provider = string(providerName)
			model = modelName
		}
	}

	// Vision-only models are poor at regex generation — prefer text chat models.
	if !isOllama && isVisionOnlyGuardModelName(model) {
		SendError(ctx, fasthttp.StatusBadRequest, "pick a text model to generate regex — vision models are for images")
		return
	}

	// Never invent regex from hardcoded policy keywords. The selected model (or admin
	// editing Pattern) defines the rule. We ask for name + description + pattern + block message.
	systemPromptPrimary := `You convert a SECURITY_POLICY into one Guard Rule for an enterprise DLP product.

Return ONLY this JSON (no markdown):
{"name":"<short rule name>","description":"<1-2 sentence policy>","pattern":"<RE2 regex>","warning_message":"<short block message for the user>","focus":"<short>","notes":"<short>"}

Field RULES:
- name: 2-6 words, Title Case, no quotes (e.g. "Indian PIN Code").
- description: clear policy of what must not be shared (may refine the SECURITY_POLICY text).
- warning_message: short user-facing block text (e.g. "PIN codes are not allowed in AI chats.").
- pattern: ONE Go RE2 regular expression (see pattern RULES below).

pattern RULES:
- Match the secret or data the policy names, not the words of the policy.
- "pin", "pin code", or "pincode" means a 4 to 6 digit number: \b\d{4,6}\b. Never match the letters pin or code.
- "email" means an email address. "phone" means a phone number. "credit card" means a card number.
- "bank account" means a 9 to 18 digit account number (\b\d{9,18}\b). Never match the words bank or account.
- "aadhaar" means 12 digits. "pan card" means an India PAN (5 letters, 4 digits, 1 letter).
- "ifsc" means an 11-character bank code (\b[A-Z]{4}0[A-Z0-9]{6}\b). "iban" means an IBAN.
- "driver license" means license format (\b[A-Z0-9]{6,12}\b).
- "otp" means 4 to 8 digits (\b\d{4,8}\b). "cvv" means 3 to 4 digits (\b\d{3,4}\b).
- If the policy says N-digit, use \d{N}.
- NEVER return only the policy words joined by |, such as \b(?:pin|code)\b or \b(?:bank|account)\b.
- Must be a real RE2 regex that matches data shapes, tokens, formats, or credentials, not plain English words.
- NEVER invent fake patterns like []word[] or empty [].
- NEVER put English sentences in pattern.
- Prefer \b, \d, character classes, |, (), {n,m}.
- No lookbehind/lookahead, no backreferences (RE2).
- Keep pattern under 180 characters.
- Case is ignored by the engine (?i).`

	systemPromptRetry := `Output ONLY valid JSON:
{"name":"Policy Rule","description":"<policy>","pattern":"<RE2 regex>","warning_message":"This content is blocked by security policy.","focus":"match","notes":"ok"}
pattern must compile in Go regexp. No markdown. No English sentences as pattern.
Derive the pattern only from SECURITY_POLICY. Fill name, description, and warning_message too.`

	userMsg := fmt.Sprintf(
		"SECURITY_POLICY:\n%s\n\nJSON only. Include name, description, pattern (valid RE2), and warning_message.",
		truncateRunes(policy, 8000),
	)
	userMsgRetry := fmt.Sprintf(
		"SECURITY_POLICY:\n%s\n\nReturn JSON with name, description, usable RE2 pattern, and warning_message now.",
		truncateRunes(policy, 4000),
	)

	callModel := func(systemPrompt, user string, preferJSON bool) (string, error) {
		if isOllama {
			baseURL, textModel, _, _ := GetOllamaConfig()
			if model != "" && !strings.Contains(strings.ToLower(model), "default") {
				textModel = model
			}
			return CallOllamaChatAPI(baseURL, textModel, systemPrompt, user, 60*time.Second)
		}
		if strings.TrimSpace(provider) == "" {
			return "", fmt.Errorf("select a configured model provider")
		}
		if h.client == nil {
			return "", fmt.Errorf("gateway client not available for outsource model")
		}
		prov := schemas.ModelProvider(provider)
		gatewayReq := buildGuardOutsourceChatRequest(prov, model, systemPrompt, user, false, preferJSON && !isWeakGuardEvalModel(model) && !isReasoningGuardModel(model))
		if gatewayReq.Params != nil {
			maxTokens := 768 // name + description + pattern + warning_message
			if isReasoningGuardModel(model) {
				maxTokens = 1280
			}
			temp := 0.1
			gatewayReq.Params.Temperature = &temp
			if gatewayReq.Params.ExtraParams == nil {
				gatewayReq.Params.ExtraParams = map[string]interface{}{}
			}
			gatewayReq.Params.ExtraParams["max_tokens"] = maxTokens
			gatewayReq.Params.MaxCompletionTokens = &maxTokens
		}
		deadline := time.Now().Add(75 * time.Second)
		gatewayCtx := schemas.NewGatewayContext(context.Background(), deadline)
		gatewayCtx.SetValue(schemas.GatewayContextKeySkipBudgetAndRateLimits, true)
		gatewayCtx.SetValue(schemas.GatewayContextKeySkipPluginPipeline, true)
		gatewayCtx.SetValue(schemas.GatewayContextKeyPassthroughExtraParams, true)
		resp, gatewayErr := h.client.ChatCompletionRequest(gatewayCtx, gatewayReq)
		if gatewayErr != nil {
			return "", fmt.Errorf("%s", gatewayErrorMessage(gatewayErr))
		}
		return evaluatorChoiceText(resp), nil
	}

	genSource := "outsource"

	tryParse := func(raw string) (generatedRegexFields, bool) {
		raw = stripEvalMarkdown(strings.TrimSpace(raw))
		if raw == "" {
			return generatedRegexFields{}, false
		}
		fields := parseGeneratedRegexPayload(raw)
		fields.Pattern = sanitizeGeneratedRegex(fields.Pattern)
		if !isUsableGeneratedRegex(fields.Pattern) {
			return generatedRegexFields{}, false
		}
		return fields, true
	}

	var (
		raw    string
		genErr error
		fields generatedRegexFields
		ok     bool
	)

	// Attempt 1: primary prompt + JSON mode
	raw, genErr = callModel(systemPromptPrimary, userMsg, true)
	if genErr == nil {
		fields, ok = tryParse(raw)
	}
	// Attempt 2: same prompt without JSON mode (many free/outsource models reject json_object)
	if !ok {
		raw2, err2 := callModel(systemPromptPrimary, userMsg, false)
		if err2 == nil {
			if f, good := tryParse(raw2); good {
				fields, ok = f, true
				raw, genErr = raw2, nil
			} else if genErr == nil {
				genErr = err2
			}
		} else if genErr == nil {
			genErr = err2
		} else {
			genErr = fmt.Errorf("%v; retry: %v", genErr, err2)
		}
	}
	// Attempt 3: simplified retry prompt (helps small local models)
	if !ok {
		raw3, err3 := callModel(systemPromptRetry, userMsgRetry, false)
		if err3 == nil {
			if f, good := tryParse(raw3); good {
				fields, ok = f, true
				raw, genErr = raw3, nil
			} else if genErr == nil && strings.TrimSpace(raw3) != "" {
				genErr = fmt.Errorf("model returned unusable pattern")
			} else if genErr == nil {
				genErr = err3
			}
		} else if genErr == nil {
			genErr = err3
		}
	}
	// Fallback to local Ollama if outsource model failed:
	if !ok && !isOllama {
		baseURL, textModel, _, isConfigured := GetOllamaConfig()
		if isConfigured {
			rawOllama, errOllama := CallOllamaChatAPI(baseURL, textModel, systemPromptPrimary, userMsg, 45*time.Second)
			if errOllama == nil {
				if f, good := tryParse(rawOllama); good {
					fields, ok = f, true
					raw, genErr = rawOllama, nil
					genSource = "ollama-local"
				}
			}
		}
	}
	// No hardcoded rule templates: the pattern must come from the AI model.
	// A model often echoes the description ("pin|code") instead of the data shape;
	// that echo is rejected so the admin is asked to fix it, never replaced by a built-in rule.
	if ok && generatedPatternIsKeywordEcho(fields.Pattern, policy) {
		ok = false
		genErr = fmt.Errorf("model returned a keyword echo instead of a data pattern")
	}

	if !ok {
		msg := "model did not return a usable regex pattern — use AI Prompt evaluate (Download/llama3.2), or edit Pattern manually"
		if genErr != nil {
			msg = "generate-regex failed: " + truncateRunes(genErr.Error(), 180) + " — switch to Download/llama3.2 or a chat model (not free code models)"
		}
		SendError(ctx, fasthttp.StatusBadGateway, msg)
		return
	}
	fields = fillGeneratedRuleFallbacks(policy, fields)
	_ = raw
	SendJSON(ctx, map[string]any{
		"status":          "success",
		"name":            fields.Name,
		"description":     fields.Description,
		"pattern":         fields.Pattern,
		"warning_message": fields.WarningMessage,
		"focus":           fields.Focus,
		"notes":           fields.Notes,
		"model":           model,
		"provider":        provider,
		"source":          genSource,
	})
}

func isVisionOnlyGuardModelName(model string) bool {
	m := strings.ToLower(strings.TrimSpace(model))
	if strings.Contains(m, "gemma4") || strings.Contains(m, "gemma-4") {
		return false
	}
	return strings.Contains(m, "llava") || strings.Contains(m, "vision") || strings.Contains(m, "bakllava")
}

// generatedPatternIsKeywordEcho reports a pattern that only repeats words from the description,
// such as \b(?:pin|code)\b for the description "pin code".
func generatedPatternIsKeywordEcho(pattern, policy string) bool {
	if strings.Contains(pattern, `\d`) || strings.Contains(pattern, "[0-9]") || strings.Contains(pattern, "@") {
		return false
	}
	words := regexp.MustCompile(`[A-Za-z]{2,}`).FindAllString(strings.ToLower(pattern), -1)
	if len(words) == 0 {
		return false
	}
	policyWords := map[string]bool{}
	for _, w := range strings.Fields(strings.ToLower(policy)) {
		w = strings.Trim(w, `"'.,;:()[]`)
		if w != "" {
			policyWords[w] = true
		}
	}
	for _, w := range words {
		if !policyWords[w] {
			return false
		}
	}
	return true
}

func sanitizeGeneratedRegex(pattern string) string {
	pattern = strings.TrimSpace(pattern)
	pattern = strings.Trim(pattern, "`\"'")
	pattern = strings.TrimPrefix(pattern, "(?i)")
	pattern = strings.TrimPrefix(pattern, "(?m)")
	pattern = strings.TrimPrefix(pattern, "(?s)")
	pattern = strings.TrimSpace(pattern)
	// Replace literal backspace \x08 with \b (models emitting \b unmarshaled by JSON as backspace)
	pattern = strings.ReplaceAll(pattern, "\x08", `\b`)
	// Strip JS-style leading/trailing slashes e.g. /pattern/i or /pattern/
	if strings.HasPrefix(pattern, "/") {
		if strings.HasSuffix(pattern, "/i") || strings.HasSuffix(pattern, "/I") {
			pattern = pattern[1 : len(pattern)-2]
		} else if strings.HasSuffix(pattern, "/") && len(pattern) > 2 {
			pattern = pattern[1 : len(pattern)-1]
		}
		pattern = strings.TrimSpace(pattern)
	}
	// Models often emit double-escaped sequences intended as single escapes.
	if strings.Contains(pattern, `\\`) && !strings.Contains(pattern, `\\\\`) {
		if trial := strings.ReplaceAll(pattern, `\\`, `\`); trial != pattern {
			if _, err := regexp.Compile("(?i)" + trial); err == nil {
				pattern = trial
			}
		}
	}
	// Strip unsupported RE2 lookarounds if the rest is usable.
	pattern = stripUnsupportedRE2Lookarounds(pattern)
	return strings.TrimSpace(pattern)
}

func stripUnsupportedRE2Lookarounds(pattern string) string {
	// (?=...), (?!...), (?<=...), (?<!...) are not supported by RE2.
	re := regexp.MustCompile(`\(\?[=!<][^)]*\)`)
	cleaned := re.ReplaceAllString(pattern, "")
	if cleaned == pattern {
		return pattern
	}
	if _, err := regexp.Compile("(?i)" + cleaned); err == nil && isUsableGeneratedRegexLoose(cleaned) {
		return cleaned
	}
	return pattern
}

func isUsableGeneratedRegexLoose(pattern string) bool {
	pattern = strings.TrimSpace(pattern)
	return pattern != "" && len(pattern) >= 2 && len(pattern) <= 400 && !strings.Contains(pattern, "[]")
}

func isUsableGeneratedRegex(pattern string) bool {
	pattern = strings.TrimSpace(pattern)
	if pattern == "" || len(pattern) < 2 || len(pattern) > 400 {
		return false
	}
	// Reject garbage like []direct[]and[]dial[]
	if strings.Contains(pattern, "[]") {
		return false
	}
	if strings.Count(pattern, " ") > 6 && !strings.ContainsAny(pattern, `\[\].*+?{}|()\\`) {
		return false // looks like a sentence, not a regex
	}
	lower := strings.ToLower(pattern)
	for _, bad := range []string{"http://", "https://", "return ", "you should", "the pattern", "this rule", "here is"} {
		if strings.Contains(lower, bad) {
			return false
		}
	}
	// "policy" alone as pattern is junk; containing the word inside a longer regex is rare — allow compile check to decide.
	if lower == "policy" || strings.HasPrefix(lower, "policy ") {
		return false
	}
	if _, err := regexp.Compile("(?i)" + pattern); err != nil {
		return false
	}
	return true
}

// generatedRegexFields is what Generate Regex returns to fill the Guard Rule form.
type generatedRegexFields struct {
	Name           string
	Description    string
	Pattern        string
	WarningMessage string
	Focus          string
	Notes          string
}

func fieldsFromGeneratedObj(obj struct {
	Name           string `json:"name"`
	RuleName       string `json:"rule_name"`
	Title          string `json:"title"`
	Description    string `json:"description"`
	Policy         string `json:"policy"`
	Pattern        string `json:"pattern"`
	Regex          string `json:"regex"`
	WarningMessage string `json:"warning_message"`
	Warning        string `json:"warning"`
	BlockMessage   string `json:"block_message"`
	Focus          string `json:"focus"`
	Notes          string `json:"notes"`
}) generatedRegexFields {
	f := generatedRegexFields{
		Name:           strings.TrimSpace(obj.Name),
		Description:    strings.TrimSpace(obj.Description),
		Pattern:        strings.TrimSpace(obj.Pattern),
		WarningMessage: strings.TrimSpace(obj.WarningMessage),
		Focus:          strings.TrimSpace(obj.Focus),
		Notes:          strings.TrimSpace(obj.Notes),
	}
	if f.Name == "" {
		f.Name = strings.TrimSpace(obj.RuleName)
	}
	if f.Name == "" {
		f.Name = strings.TrimSpace(obj.Title)
	}
	if f.Description == "" {
		f.Description = strings.TrimSpace(obj.Policy)
	}
	if f.Pattern == "" {
		f.Pattern = strings.TrimSpace(obj.Regex)
	}
	if f.WarningMessage == "" {
		f.WarningMessage = strings.TrimSpace(obj.Warning)
	}
	if f.WarningMessage == "" {
		f.WarningMessage = strings.TrimSpace(obj.BlockMessage)
	}
	return f
}

func parseGeneratedRegexPayload(raw string) generatedRegexFields {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return generatedRegexFields{}
	}
	var obj struct {
		Name           string `json:"name"`
		RuleName       string `json:"rule_name"`
		Title          string `json:"title"`
		Description    string `json:"description"`
		Policy         string `json:"policy"`
		Pattern        string `json:"pattern"`
		Regex          string `json:"regex"`
		WarningMessage string `json:"warning_message"`
		Warning        string `json:"warning"`
		BlockMessage   string `json:"block_message"`
		Focus          string `json:"focus"`
		Notes          string `json:"notes"`
	}
	if err := sonic.Unmarshal([]byte(raw), &obj); err == nil {
		f := fieldsFromGeneratedObj(obj)
		if f.Pattern != "" {
			return f
		}
	}
	// Fallback 1: extract JSON block if surrounded by explanatory text
	if start := strings.Index(raw, "{"); start >= 0 {
		if end := strings.LastIndex(raw, "}"); end > start {
			jsonSlice := raw[start : end+1]
			if err := sonic.Unmarshal([]byte(jsonSlice), &obj); err == nil {
				f := fieldsFromGeneratedObj(obj)
				if f.Pattern != "" {
					return f
				}
			}
		}
	}
	// Fallback 2: extract "pattern":"..." or 'pattern': '...'
	re := regexp.MustCompile(`(?i)["']pattern["']\s*:\s*["']((?:\\.|[^"'\\])*)["']`)
	if m := re.FindStringSubmatch(raw); len(m) > 1 {
		pattern := m[1]
		pattern = strings.ReplaceAll(pattern, `\\`, `\`)
		pattern = strings.ReplaceAll(pattern, `\"`, `"`)
		return generatedRegexFields{Pattern: strings.TrimSpace(pattern)}
	}
	re2 := regexp.MustCompile(`(?i)["']regex["']\s*:\s*["']((?:\\.|[^"'\\])*)["']`)
	if m := re2.FindStringSubmatch(raw); len(m) > 1 {
		pattern := m[1]
		pattern = strings.ReplaceAll(pattern, `\\`, `\`)
		return generatedRegexFields{Pattern: strings.TrimSpace(pattern)}
	}
	// Last resort: first non-empty line that looks like a usable regex
	for _, line := range strings.Split(raw, "\n") {
		line = sanitizeGeneratedRegex(line)
		if line == "" || strings.HasPrefix(line, "{") {
			continue
		}
		if isUsableGeneratedRegex(line) {
			return generatedRegexFields{Pattern: line}
		}
	}
	return generatedRegexFields{}
}

// fillGeneratedRuleFallbacks ensures Name / Description / Warning are never blank when pattern is OK.
func fillGeneratedRuleFallbacks(policy string, f generatedRegexFields) generatedRegexFields {
	policy = strings.TrimSpace(policy)
	if f.Focus == "" {
		f.Focus = "policy match"
	}
	if f.Description == "" {
		f.Description = policy
	}
	if f.Name == "" {
		f.Name = shortRuleNameFromPolicy(policy)
	}
	if f.WarningMessage == "" {
		if f.Name != "" {
			f.WarningMessage = fmt.Sprintf("Blocked by policy: %s", f.Name)
		} else {
			f.WarningMessage = "This content is blocked by security policy."
		}
	}
	f.Name = truncateRunes(strings.TrimSpace(f.Name), 80)
	f.Description = truncateRunes(strings.TrimSpace(f.Description), 2000)
	f.WarningMessage = truncateRunes(strings.TrimSpace(f.WarningMessage), 500)
	return f
}

func shortRuleNameFromPolicy(policy string) string {
	line := strings.TrimSpace(policy)
	if line == "" {
		return "Security Policy"
	}
	if i := strings.IndexAny(line, ".\n"); i > 0 {
		line = strings.TrimSpace(line[:i])
	}
	words := strings.Fields(line)
	if len(words) == 0 {
		return "Security Policy"
	}
	if len(words) > 6 {
		words = words[:6]
	}
	for i, w := range words {
		if len(w) == 0 {
			continue
		}
		lower := strings.ToLower(w)
		words[i] = strings.ToUpper(lower[:1]) + lower[1:]
	}
	return strings.Join(words, " ")
}

// canonicalGuardBotProvider maps a provider name typed by an admin (resolveGuardBotModel
// lower-cases it) back to the exact name the provider was configured under. Custom
// providers keep whatever case they were created with (e.g. "MockC"), and provider
// lookups are case-sensitive, so without this the Reply Bot / regex generator could
// never reach them.
func (h *BrowserAIHandler) canonicalGuardBotProvider(name schemas.ModelProvider) schemas.ModelProvider {
	if h == nil || h.client == nil || strings.TrimSpace(string(name)) == "" {
		return name
	}
	configured, err := h.client.GetConfiguredProviders()
	if err != nil {
		return name
	}
	return canonicalizeProviderName(name, configured)
}

// canonicalizeProviderName returns the entry of configured that equals name
// ignoring case, or name unchanged when there is none (an exact match wins).
func canonicalizeProviderName(name schemas.ModelProvider, configured []schemas.ModelProvider) schemas.ModelProvider {
	for _, c := range configured {
		if c == name {
			return c
		}
	}
	for _, c := range configured {
		if strings.EqualFold(string(c), string(name)) {
			return c
		}
	}
	return name
}

func resolveGuardBotModel(provider, model string) (schemas.ModelProvider, string) {
	provider = strings.TrimSpace(provider)
	model = strings.TrimSpace(model)
	pLower := strings.ToLower(provider)
	mLower := strings.ToLower(model)
	if pLower != "" && strings.HasPrefix(mLower, pLower+"/") {
		model = model[len(provider)+1:]
	}
	// Keep the admin-selected provider (e.g. openrouter + cohere/north-mini-code:free).
	// Do not let ParseModelString steal "cohere/..." onto native Cohere.
	return schemas.ModelProvider(pLower), model
}


// buildGuardOutsourceChatRequest builds a chat request that works across OpenAI-native
// and OpenAI-compatible providers (OpenRouter, Groq, DeepSeek, etc.) when the
// configured API key matches the selected provider.
func buildGuardOutsourceChatRequest(provider schemas.ModelProvider, model, systemPrompt, user string, withSystem, withJSON bool) *schemas.GatewayChatRequest {
	// 128 was too low for reasoner models (finish_reason=length + empty content).
	maxTokens := 384
	if isReasoningGuardModel(model) {
		maxTokens = 768
	}
	temp := 0.0
	params := &schemas.ChatParameters{
		Temperature:         &temp,
		MaxCompletionTokens: &maxTokens,
		ExtraParams: map[string]interface{}{
			// Most OpenAI-compatible gateways accept max_tokens; OpenAI also tolerates it.
			"max_tokens": maxTokens,
		},
	}
	p := strings.ToLower(string(provider))
	// Skip json_object for weak/reasoner models, and providers that reject type:json_object (Anthropic, Bedrock).
	supportsJSONMode := p == string(schemas.OpenAI) || p == string(schemas.Azure) || p == "groq" || p == "openrouter" || p == "mistral"
	if withJSON && supportsJSONMode && !isWeakGuardEvalModel(model) && !isReasoningGuardModel(model) {
		rf := any(map[string]any{"type": "json_object"})
		params.ResponseFormat = &rf
	}

	var input []schemas.ChatMessage
	if withSystem && strings.TrimSpace(systemPrompt) != "" {
		input = []schemas.ChatMessage{
			{
				Role: schemas.ChatMessageRoleSystem,
				Content: &schemas.ChatMessageContent{
					ContentStr: schemas.Ptr(systemPrompt),
				},
			},
			{
				Role: schemas.ChatMessageRoleUser,
				Content: &schemas.ChatMessageContent{
					ContentStr: schemas.Ptr(user),
				},
			},
		}
	} else {
		combined := user
		if strings.TrimSpace(systemPrompt) != "" {
			combined = strings.TrimSpace(systemPrompt) + "\n\n" + user
		}
		input = []schemas.ChatMessage{
			{
				Role: schemas.ChatMessageRoleUser,
				Content: &schemas.ChatMessageContent{
					ContentStr: schemas.Ptr(combined),
				},
			},
		}
	}

	return &schemas.GatewayChatRequest{
		Provider: provider,
		Model:    model,
		Input:    input,
		Params:   params,
	}
}


func gatewayErrorMessage(err *schemas.GatewayError) string {
	if err == nil {
		return "unknown evaluator error"
	}
	parts := make([]string, 0, 4)
	if err.Error != nil {
		if err.Error.Type != nil {
			if t := strings.TrimSpace(*err.Error.Type); t != "" {
				parts = append(parts, t)
			}
		}
		if err.Error.Code != nil {
			if c := strings.TrimSpace(*err.Error.Code); c != "" {
				parts = append(parts, "code="+c)
			}
		}
		if m := strings.TrimSpace(err.Error.Message); m != "" {
			parts = append(parts, m)
		}
	}
	if p := strings.TrimSpace(string(err.ExtraFields.Provider)); p != "" {
		parts = append(parts, "provider="+p)
	}
	if m := strings.TrimSpace(err.ExtraFields.OriginalModelRequested); m != "" {
		parts = append(parts, "model="+m)
	}
	if len(parts) > 0 {
		return strings.Join(parts, ": ")
	}
	return "evaluator request failed"
}

func stripEvalMarkdown(raw string) string {
	raw = strings.TrimSpace(raw)
	// If markdown code fence ``` is present anywhere, extract content between first ``` and closing ```
	if start := strings.Index(raw, "```"); start >= 0 {
		rest := raw[start+3:]
		// Trim optional language identifier e.g. "json\n"
		if idx := strings.Index(rest, "\n"); idx >= 0 {
			tag := strings.ToLower(strings.TrimSpace(rest[:idx]))
			if tag == "json" || tag == "regex" || tag == "re2" || tag == "text" || tag == "" {
				rest = rest[idx+1:]
			}
		}
		if end := strings.Index(rest, "```"); end >= 0 {
			return strings.TrimSpace(rest[:end])
		}
		return strings.TrimSpace(rest)
	}
	return raw
}






func (h *BrowserAIHandler) generateReplyBotText(ctx *fasthttp.RequestCtx, provider, model, platform, ruleTriggered, userPrompt, kind string) (string, error) {
	provider, model = applyGuardBotDefaults(provider, model)
	providerName, modelName := resolveGuardBotModel(provider, model)
	providerName = h.canonicalGuardBotProvider(providerName)

	systemPrompt := `You are Gateway Guard, an enterprise security assistant embedded in browser AI chats.
A user tried to send sensitive or policy-violating content to a public AI website.
Write a short, professional in-chat reply (4-8 sentences max) that:
1) Clearly states the request was BLOCKED by security policy
2) Names the violation / rule when provided
3) Explains why pasting API keys, passwords, secrets, or confidential company data into web AI chats is prohibited
4) Tells the user to remove secrets and retry with a safe prompt
Do NOT include the secret itself. Do NOT help bypass the policy. Plain text only — no markdown headings.`

	userMsg := fmt.Sprintf(
		"Platform: %s\nViolation rule: %s\nUser prompt (may contain secrets — do not repeat them):\n%s",
		platform,
		ruleTriggered,
		truncateRunes(userPrompt, browserAIGuardBotMaxPromptRunes),
	)

	if kind != "violation" {
		systemPrompt = `You are Gateway Reply Bot, answering on behalf of an enterprise policy that routes this website's chat through Gateway.
Answer the user's question helpfully and accurately in plain text (no markdown headings).
Keep replies concise (typically under 12 sentences) unless the user asks for detail.
If the question is unsafe or asks for secrets/credentials, refuse briefly and explain.`
		userMsg = fmt.Sprintf("Platform: %s\nUser question:\n%s", platform, truncateRunes(userPrompt, browserAIGuardBotMaxPromptRunes))
	}

	if strings.TrimSpace(string(providerName)) == "" {
		return "", fmt.Errorf("select a configured model provider and model")
	}

	if h.client == nil {
		return "", fmt.Errorf("gateway client not available")
	}

	maxTokens := 350
	temp := 0.3
	if kind != "violation" {
		maxTokens = 900
		temp = 0.5
	}
	gatewayReq := &schemas.GatewayChatRequest{
		Provider: providerName,
		Model:    modelName,
		Input: []schemas.ChatMessage{
			{
				Role: schemas.ChatMessageRoleSystem,
				Content: &schemas.ChatMessageContent{
					ContentStr: schemas.Ptr(systemPrompt),
				},
			},
			{
				Role: schemas.ChatMessageRoleUser,
				Content: &schemas.ChatMessageContent{
					ContentStr: schemas.Ptr(userMsg),
				},
			},
		},
		Params: &schemas.ChatParameters{
			MaxCompletionTokens: &maxTokens,
			Temperature:         &temp,
		},
	}

	deadline := time.Now().Add(18 * time.Second)
	gatewayCtx := schemas.NewGatewayContext(context.Background(), deadline)
	gatewayCtx.SetValue(schemas.GatewayContextKeySkipBudgetAndRateLimits, true)
	gatewayCtx.SetValue(schemas.GatewayContextKeySkipPluginPipeline, true)
	_ = ctx

	resp, gatewayErr := h.client.ChatCompletionRequest(gatewayCtx, gatewayReq)
	if gatewayErr != nil {
		return "", fmt.Errorf("reply bot completion failed: %v", gatewayErr)
	}
	if resp == nil || len(resp.Choices) == 0 || resp.Choices[0].Message == nil || resp.Choices[0].Message.Content == nil {
		return "", fmt.Errorf("empty reply bot response")
	}
	if resp.Choices[0].Message.Content.ContentStr != nil {
		return strings.TrimSpace(*resp.Choices[0].Message.Content.ContentStr), nil
	}
	return "", fmt.Errorf("reply bot returned non-text content")
}

func truncateRunes(s string, max int) string {
	r := []rune(s)
	if len(r) <= max {
		return s
	}
	return string(r[:max]) + "…"
}
