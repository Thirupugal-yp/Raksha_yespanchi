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
	// editing Pattern) defines the rule. We only ask for valid RE2 JSON.
	systemPromptPrimary := `You convert a SECURITY_POLICY into ONE Go RE2 regular expression.

Return ONLY this JSON (no markdown):
{"pattern":"<regex>","focus":"<short>","notes":"<short>"}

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

	systemPromptRetry := `Output ONLY valid JSON: {"pattern":"<RE2 regex>","focus":"match","notes":"ok"}
pattern must compile in Go regexp. No markdown. No English sentences as pattern.
Derive the pattern only from SECURITY_POLICY.`

	userMsg := fmt.Sprintf(
		"SECURITY_POLICY:\n%s\n\nJSON only. pattern = valid RE2 derived from this policy.",
		truncateRunes(policy, 8000),
	)
	userMsgRetry := fmt.Sprintf(
		"SECURITY_POLICY:\n%s\n\nReturn JSON with a usable RE2 pattern now.",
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
			maxTokens := 512
			if isReasoningGuardModel(model) {
				maxTokens = 1024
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

	tryParse := func(raw string) (pattern, focus, notes string, ok bool) {
		raw = stripEvalMarkdown(strings.TrimSpace(raw))
		if raw == "" {
			return "", "", "", false
		}
		pattern, focus, notes = parseGeneratedRegexPayload(raw)
		pattern = sanitizeGeneratedRegex(pattern)
		if !isUsableGeneratedRegex(pattern) {
			return "", "", "", false
		}
		return pattern, focus, notes, true
	}

	var (
		raw    string
		genErr error
		pat    string
		focus  string
		notes  string
		ok     bool
	)

	// Attempt 1: primary prompt + JSON mode
	raw, genErr = callModel(systemPromptPrimary, userMsg, true)
	if genErr == nil {
		pat, focus, notes, ok = tryParse(raw)
	}
	// Attempt 2: same prompt without JSON mode (many free/outsource models reject json_object)
	if !ok {
		raw2, err2 := callModel(systemPromptPrimary, userMsg, false)
		if err2 == nil {
			if p, f, n, good := tryParse(raw2); good {
				pat, focus, notes, ok = p, f, n, true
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
			if p, f, n, good := tryParse(raw3); good {
				pat, focus, notes, ok = p, f, n, true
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
				if p, f, n, good := tryParse(rawOllama); good {
					pat, focus, notes, ok = p, f, n, true
					raw, genErr = rawOllama, nil
					genSource = "ollama-local"
				}
			}
		}
	}
	if !ok {
		if fallbackPat, fallbackFocus, fallbackNotes := heuristicRegexFromPolicy(policy); fallbackPat != "" {
			pat, focus, notes, ok = fallbackPat, fallbackFocus, fallbackNotes, true
			genSource = "policy-pattern-engine"
		}
	}
	// A model often echoes the description ("pin|code") instead of the data shape.
	// When a known secret type has a real pattern, that pattern replaces the echo.
	if ok && generatedPatternIsKeywordEcho(pat, policy) {
		if fallbackPat, fallbackFocus, fallbackNotes := heuristicRegexFromPolicy(policy); fallbackPat != "" && !generatedPatternIsKeywordEcho(fallbackPat, policy) {
			pat, focus, notes = fallbackPat, fallbackFocus, fallbackNotes
			genSource = "policy-pattern-engine"
		}
	}

	if !ok {
		msg := "model did not return a usable regex pattern — use AI Prompt evaluate (Download/llama3.2), or edit Pattern manually"
		if genErr != nil {
			msg = "generate-regex failed: " + truncateRunes(genErr.Error(), 180) + " — switch to Download/llama3.2 or a chat model (not free code models)"
		}
		SendError(ctx, fasthttp.StatusBadGateway, msg)
		return
	}
	if focus == "" {
		focus = "policy match"
	}
	_ = raw
	SendJSON(ctx, map[string]any{
		"status":   "success",
		"pattern":  pat,
		"focus":    focus,
		"notes":    notes,
		"model":    model,
		"provider": provider,
		"source":   genSource,
	})
}

func isVisionOnlyGuardModelName(model string) bool {
	m := strings.ToLower(strings.TrimSpace(model))
	if strings.Contains(m, "gemma4") || strings.Contains(m, "gemma-4") {
		return false
	}
	return strings.Contains(m, "llava") || strings.Contains(m, "vision") || strings.Contains(m, "bakllava")
}

// isPinCodePolicy is a numeric PIN (ATM PIN, India PIN code), not a postal code that can contain letters.
func isPinCodePolicy(p string) bool {
	if strings.Contains(p, "post code") || strings.Contains(p, "postal") || strings.Contains(p, "zip") {
		return false
	}
	return strings.Contains(p, "pincode") || strings.Contains(p, "pin code") || strings.Contains(p, "pin number") || regexp.MustCompile(`\bpin\b`).MatchString(p)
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

func heuristicRegexFromPolicy(policy string) (pattern, focus, notes string) {
	p := strings.ToLower(strings.TrimSpace(policy))
	if p == "" {
		return "", "", ""
	}

	// 1. Credit Card / PCI
	if strings.Contains(p, "credit card") || strings.Contains(p, "debit card") || strings.Contains(p, "card number") || strings.Contains(p, "pci") || strings.Contains(p, "visa") || strings.Contains(p, "mastercard") {
		return `\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14}|3[47][0-9]{13}|6(?:011|5[0-9]{2})[0-9]{12})\b`, "credit card number", "standard PCI card pattern"
	}

	// 2. Phone / Mobile Number
	if strings.Contains(p, "phone") || strings.Contains(p, "mobile") || strings.Contains(p, "contact number") || strings.Contains(p, "cell") {
		return `\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b`, "phone number", "international/domestic phone pattern"
	}

	// 3. Email
	if strings.Contains(p, "email") || strings.Contains(p, "mail address") {
		return `\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b`, "email address", "RFC email address pattern"
	}

	// 4. Aadhaar
	if strings.Contains(p, "aadhaar") || strings.Contains(p, "aadhar") {
		return `\b[2-9]{1}[0-9]{3}\s?[0-9]{4}\s?[0-9]{4}\b`, "aadhaar number", "India UIDAI Aadhaar 12-digit format"
	}

	// 5. PAN card
	if strings.Contains(p, "pan card") || strings.Contains(p, "pan number") || (strings.Contains(p, "pan") && strings.Contains(p, "india")) {
		return `\b[A-Z]{5}[0-9]{4}[A-Z]\b`, "PAN card", "India Income Tax PAN format"
	}

	// 6. Social Security / SSN
	if strings.Contains(p, "ssn") || strings.Contains(p, "social security") {
		return `\b\d{3}-\d{2}-\d{4}\b`, "SSN", "US Social Security Number format"
	}

	// 7. API Keys / Secrets / Tokens / Passwords
	if strings.Contains(p, "api key") || strings.Contains(p, "secret key") || strings.Contains(p, "token") || strings.Contains(p, "bearer") || strings.Contains(p, "password") || strings.Contains(p, "credential") || strings.Contains(p, "aws") {
		return `\b(?:api[_-]?key|secret[_-]?token|bearer\s+[a-zA-Z0-9_\-\.]{16,}|ghp_[a-zA-Z0-9]{36}|AKIA[0-9A-Z]{16})\b`, "API key / credentials", "high-entropy secret keys and tokens"
	}

	// 8. Salary / Compensation / Payroll
	if strings.Contains(p, "salary") || strings.Contains(p, "payroll") || strings.Contains(p, "compensation") || strings.Contains(p, "ctc") || strings.Contains(p, "bonus") || strings.Contains(p, "wage") {
		return `\b(?:salary|payroll|bonus|compensation|ctc)\b`, "compensation terms", "salary and HR compensation keywords"
	}

	// 9. Confidential / Internal / Proprietary
	if strings.Contains(p, "confidential") || strings.Contains(p, "proprietary") || strings.Contains(p, "classified") || strings.Contains(p, "restricted") || strings.Contains(p, "nda") {
		return `\b(?:confidential|proprietary|strictly\s+confidential|internal\s+use\s+only|nda)\b`, "confidentiality marker", "corporate confidential markers"
	}

	// PIN / PIN code: a numeric code. Do not match the words "pin" or "code".
	if isPinCodePolicy(p) {
		return `\b\d{4,6}\b`, "PIN", "4 to 6 digit PIN"
	}

	// Postal code / ZIP. UK postcodes include letters; a PIN does not.
	if strings.Contains(p, "post code") || strings.Contains(p, "postal") || strings.Contains(p, "zip") {
		return `\b(?:\d{6}|\d{5}(?:-\d{4})?|[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b`, "postal code", "postal code and ZIP pattern"
	}

	// Digits of specific length (e.g. 4-digit, 8-digit, 10-digit)
	digitMatch := regexp.MustCompile(`\b(\d{1,2})[- ]?digit\b`).FindStringSubmatch(p)
	if len(digitMatch) > 1 {
		num := digitMatch[1]
		return `\b\d{` + num + `}\b`, num + "-digit number", num + "-digit number pattern"
	}

	// IP address
	if strings.Contains(p, "ip address") || strings.Contains(p, "ipv4") || strings.Contains(p, "ip ") {
		return `\b(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\b`, "IPv4 address", "IPv4 address pattern"
	}

	// Passport
	if strings.Contains(p, "passport") {
		return `\b[A-Z]{1,2}[0-9]{7,9}\b`, "passport number", "international passport pattern"
	}

	// JWT / Bearer
	if strings.Contains(p, "jwt") || strings.Contains(p, "json web token") {
		return `\beyJ[a-zA-Z0-9_-]{10,}\.eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}\b`, "JWT token", "JSON Web Token pattern"
	}

	// Private keys
	if strings.Contains(p, "private key") || strings.Contains(p, "pem") || strings.Contains(p, "rsa key") {
		return `-----BEGIN [A-Z ]*PRIVATE KEY-----`, "private key", "PEM private key format"
	}

	// Bank Account Number / Account Number
	if strings.Contains(p, "bank account") || strings.Contains(p, "account number") || strings.Contains(p, "bank acct") {
		return `\b\d{9,18}\b`, "bank account number", "standard 9-18 digit account number"
	}

	// IFSC Code
	if strings.Contains(p, "ifsc") {
		return `\b[A-Z]{4}0[A-Z0-9]{6}\b`, "IFSC code", "India Bank IFSC 11-character code"
	}

	// IBAN
	if strings.Contains(p, "iban") {
		return `\b[A-Z]{2}\d{2}[A-Z0-9]{4}\d{7}([A-Z0-9]?){0,16}\b`, "IBAN", "International Bank Account Number"
	}

	// SWIFT / BIC
	if strings.Contains(p, "swift") || strings.Contains(p, "bic") {
		return `\b[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?\b`, "SWIFT/BIC code", "ISO 9362 SWIFT/BIC code"
	}

	// Driver License
	if strings.Contains(p, "driver license") || strings.Contains(p, "driving license") || strings.Contains(p, "driver's license") {
		return `\b[A-Z]{1,3}[-\s]?\d{4,14}\b`, "driver license", "driver license number pattern"
	}

	// OTP / Verification Code
	if strings.Contains(p, "otp") || strings.Contains(p, "one time password") || strings.Contains(p, "verification code") {
		return `\b\d{4,8}\b`, "one-time passcode", "4 to 8 digit OTP/passcode"
	}

	// CVV / CVC
	if strings.Contains(p, "cvv") || strings.Contains(p, "cvc") || strings.Contains(p, "security code") {
		return `\b\d{3,4}\b`, "CVV/CVC code", "3 to 4 digit card security code"
	}

	// MAC Address
	if strings.Contains(p, "mac address") || strings.Contains(p, "ethernet address") {
		return `\b(?:[0-9A-Fa-f]{2}[:-]){5}(?:[0-9A-Fa-f]{2})\b`, "MAC address", "hardware MAC address pattern"
	}

	// UUID / GUID
	if strings.Contains(p, "uuid") || strings.Contains(p, "guid") {
		return `\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b`, "UUID / GUID", "standard UUID format"
	}

	// Date of Birth / DOB
	if strings.Contains(p, "date of birth") || strings.Contains(p, "dob") || strings.Contains(p, "birth date") {
		return `\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})\b`, "date of birth", "date of birth pattern"
	}

	// Tax ID / EIN / ITIN
	if strings.Contains(p, "tax id") || strings.Contains(p, "ein") || strings.Contains(p, "itin") {
		return `\b(?:\d{2}-\d{7}|\d{3}-\d{2}-\d{4})\b`, "tax identification number", "US EIN / ITIN / Tax ID pattern"
	}

	// Medical Record / MRN
	if strings.Contains(p, "medical record") || strings.Contains(p, "mrn") || strings.Contains(p, "patient id") {
		return `\b(?:mrn|patient|med)[:\s#]*\d{6,10}\b`, "medical record number", "MRN / health record pattern"
	}

	// Cloud API tokens
	if strings.Contains(p, "github token") || strings.Contains(p, "slack token") || strings.Contains(p, "aws key") {
		return `\b(?:AKIA[0-9A-Z]{16}|gh[pousr]_[0-9a-zA-Z]{36}|xox[baprs]-[0-9a-zA-Z]{10,48})\b`, "API credentials", "high-entropy developer token"
	}

	// 10. Extract keywords or quoted phrases
	terms := make([]string, 0)
	quotes := regexp.MustCompile(`["']([^"']+)["']`).FindAllStringSubmatch(policy, -1)
	for _, m := range quotes {
		if len(m) > 1 && strings.TrimSpace(m[1]) != "" {
			terms = append(terms, regexp.QuoteMeta(strings.TrimSpace(m[1])))
		}
	}
	if len(terms) == 0 {
		parts := strings.Split(policy, ",")
		if len(parts) > 1 {
			for _, part := range parts {
				cleaned := strings.TrimSpace(part)
				if cleaned != "" && len(cleaned) < 50 && !strings.Contains(cleaned, "\n") {
					terms = append(terms, regexp.QuoteMeta(cleaned))
				}
			}
		}
	}
	if len(terms) > 0 {
		cand := `\b(?:` + strings.Join(terms, "|") + `)\b`
		if _, err := regexp.Compile("(?i)" + cand); err == nil {
			return cand, "policy terms", "extracted terms from policy"
		}
	}

	// If policy describes a numeric code, identifier, or key, do NOT fall back to echoing English words!
	isNumericOrIdentifierPolicy := strings.Contains(p, "number") || strings.Contains(p, "code") || strings.Contains(p, "account") || strings.Contains(p, "card") || strings.Contains(p, "license") || strings.Contains(p, "digit")
	if isNumericOrIdentifierPolicy {
		return `\b\d{4,18}\b`, "numeric identifier", "numeric pattern"
	}

	// Bank Routing Number / Sort Code / Cheque / Letter of Credit / CIF
	if strings.Contains(p, "routing number") || strings.Contains(p, "aba number") {
		return `\b\d{9}\b`, "routing number", "ABA 9-digit routing transit number"
	}
	if strings.Contains(p, "sort code") {
		return `\b\d{2}[-\s]?\d{2}[-\s]?\d{2}\b`, "sort code", "bank sort code pattern"
	}
	if strings.Contains(p, "cheque") || strings.Contains(p, "check number") {
		return `\b(?:cheque|check)[:\s#]*\d{6}\b`, "cheque number", "standard 6-digit cheque number"
	}
	if strings.Contains(p, "letter of credit") || (strings.Contains(p, "credit") && strings.Contains(p, "letter")) {
		return `\b(?:lc|letter\s+of\s+credit)[:\s#]*[A-Z0-9]{8,20}\b`, "letter of credit", "commercial letter of credit identifier"
	}
	if strings.Contains(p, "cif") || strings.Contains(p, "customer id") || strings.Contains(p, "client id") {
		return `\b(?:cif|cust|client)[:\s#]*\d{6,12}\b`, "customer identifier", "customer information file / client ID"
	}

	// Structural letter patterns (uppercase, lowercase, alphanumeric, alphabetic words)
	if strings.Contains(p, "capital letter") || strings.Contains(p, "uppercase") {
		return `\b[A-Z]{3,}\b`, "uppercase letters", "sequence of 3 or more uppercase letters"
	}
	if strings.Contains(p, "lowercase letter") || strings.Contains(p, "lowercase") {
		return `\b[a-z]{4,}\b`, "lowercase letters", "sequence of 4 or more lowercase letters"
	}
	if strings.Contains(p, "alphanumeric") || (strings.Contains(p, "letter") && (strings.Contains(p, "digit") || strings.Contains(p, "number"))) {
		return `\b[A-Za-z0-9]{6,}\b`, "alphanumeric sequence", "alphanumeric code or identifier"
	}
	if strings.Contains(p, "letter only") || strings.Contains(p, "alphabetic") {
		return `\b[A-Za-z]{4,}\b`, "alphabetic text", "alphabetic sequence"
	}

	cleanPolicy := regexp.MustCompile(`[^a-zA-Z0-9_\s]`).ReplaceAllString(p, "")
	cleanWords := strings.Fields(cleanPolicy)
	var filtered []string
	stopWords := map[string]bool{
		"block": true, "prevent": true, "disallow": true, "filter": true, "reject": true,
		"catch": true, "find": true, "detect": true, "the": true, "a": true, "an": true,
		"in": true, "on": true, "at": true, "to": true, "for": true, "from": true, "into": true,
		"any": true, "all": true, "user": true, "prompt": true, "chats": true, "chat": true,
		"rule": true, "policy": true, "should": true, "must": true, "cannot": true,
		"and": true, "with": true, "or": true, "example": true, "like": true, "such": true,
		"as": true, "that": true, "this": true, "these": true, "those": true, "have": true,
		"has": true, "code": true, "codes": true, "number": true, "numbers": true,
		"words": true, "text": true, "contains": true, "containing": true, "send": true,
		"sent": true, "stop": true, "stopping": true, "pin": true, "pins": true, "digit": true,
		"letter": true, "letters": true, "alphabet": true, "alphabets": true, "word": true,
		"string": true, "strings": true, "content": true, "messages": true, "message": true,
		"data": true, "information": true, "info": true, "detail": true, "details": true,
		"value": true, "values": true, "type": true, "types": true, "pattern": true,
		"patterns": true, "regex": true, "expression": true, "expressions": true,
	}
	for _, w := range cleanWords {
		if len(w) >= 3 && !stopWords[w] {
			filtered = append(filtered, regexp.QuoteMeta(w))
		}
	}
	if len(filtered) > 0 {
		cand := `\b(?:` + strings.Join(filtered, "|") + `)\b`
		if _, err := regexp.Compile("(?i)" + cand); err == nil {
			return cand, "policy keywords", "generated from policy description"
		}
	}

	// Final fallback for letter-related policies
	if strings.Contains(p, "letter") {
		return `\b[A-Za-z]{4,}\b`, "letter sequence", "alphabetic sequence pattern"
	}

	return "", "", ""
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

func parseGeneratedRegexPayload(raw string) (pattern, focus, notes string) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return "", "", ""
	}
	var obj struct {
		Pattern string `json:"pattern"`
		Focus   string `json:"focus"`
		Notes   string `json:"notes"`
		Regex   string `json:"regex"`
	}
	if err := sonic.Unmarshal([]byte(raw), &obj); err == nil {
		pattern = strings.TrimSpace(obj.Pattern)
		if pattern == "" {
			pattern = strings.TrimSpace(obj.Regex)
		}
		if pattern != "" {
			return pattern, strings.TrimSpace(obj.Focus), strings.TrimSpace(obj.Notes)
		}
	}
	// Fallback 1: extract JSON block if surrounded by explanatory text
	if start := strings.Index(raw, "{"); start >= 0 {
		if end := strings.LastIndex(raw, "}"); end > start {
			jsonSlice := raw[start : end+1]
			if err := sonic.Unmarshal([]byte(jsonSlice), &obj); err == nil {
				pattern = strings.TrimSpace(obj.Pattern)
				if pattern == "" {
					pattern = strings.TrimSpace(obj.Regex)
				}
				if pattern != "" {
					return pattern, strings.TrimSpace(obj.Focus), strings.TrimSpace(obj.Notes)
				}
			}
		}
	}
	// Fallback 2: extract "pattern":"..." or 'pattern': '...'
	re := regexp.MustCompile(`(?i)["']pattern["']\s*:\s*["']((?:\\.|[^"'\\])*)["']`)
	if m := re.FindStringSubmatch(raw); len(m) > 1 {
		pattern = m[1]
		pattern = strings.ReplaceAll(pattern, `\\`, `\`)
		pattern = strings.ReplaceAll(pattern, `\"`, `"`)
		return strings.TrimSpace(pattern), "", ""
	}
	re2 := regexp.MustCompile(`(?i)["']regex["']\s*:\s*["']((?:\\.|[^"'\\])*)["']`)
	if m := re2.FindStringSubmatch(raw); len(m) > 1 {
		pattern = m[1]
		pattern = strings.ReplaceAll(pattern, `\\`, `\`)
		return strings.TrimSpace(pattern), "", ""
	}
	// Last resort: first non-empty line that looks like a usable regex
	for _, line := range strings.Split(raw, "\n") {
		line = sanitizeGeneratedRegex(line)
		if line == "" || strings.HasPrefix(line, "{") {
			continue
		}
		if isUsableGeneratedRegex(line) {
			return line, "", ""
		}
	}
	return "", "", ""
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
