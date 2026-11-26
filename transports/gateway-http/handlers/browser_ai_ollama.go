package handlers

import (
	"context"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/bytedance/sonic"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

// GetOllamaConfig returns the environment-driven Ollama settings.
// No hardcoded values — reads strictly from .env with sensible fallbacks.
func GetOllamaConfig() (baseURL, textModel, imageModel string, isConfigured bool) {
	baseURL = strings.TrimRight(strings.TrimSpace(os.Getenv("OLLAMA_BASE_URL")), "/")
	if baseURL == "" {
		baseURL = "http://127.0.0.1:11434"
	}
	textModel = strings.TrimSpace(os.Getenv("OLLAMA_TEXT_MODEL"))
	if textModel == "" {
		textModel = "llama3.1:latest"
	}
	imageModel = strings.TrimSpace(os.Getenv("OLLAMA_IMAGE_MODEL"))
	if imageModel == "" {
		imageModel = "llava:latest"
	}
	isConfigured = baseURL != ""
	return baseURL, textModel, imageModel, isConfigured
}

// CallOllamaChatAPI sends a chat completion request to the local Ollama server.
func CallOllamaChatAPI(baseURL, model, systemPrompt, userMsg string, timeout time.Duration) (string, error) {
	if baseURL == "" {
		b, _, _, _ := GetOllamaConfig()
		baseURL = b
	}
	if model == "" {
		_, t, _, _ := GetOllamaConfig()
		model = t
	}
	if timeout <= 0 {
		timeout = 35 * time.Second
	}

	url := baseURL + "/api/chat"
	payload := map[string]any{
		"model": model,
		"messages": []map[string]string{
			{"role": "system", "content": systemPrompt},
			{"role": "user", "content": userMsg},
		},
		"stream":     false,
		"format":     "json",
		"keep_alive": "24h",
		"options": map[string]any{
			"temperature": 0.0,
			"num_predict": 60,
			"num_ctx":     1024,
		},
	}

	body, err := sonic.Marshal(payload)
	if err != nil {
		return "", fmt.Errorf("marshal ollama request: %w", err)
	}

	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	req.SetRequestURI(url)
	req.Header.SetMethod(fasthttp.MethodPost)
	req.Header.SetContentType("application/json")
	req.Header.Set("User-Agent", "Gateway-Guard/1.0")
	req.SetBody(body)

	client := &fasthttp.Client{
		ReadTimeout:  timeout,
		WriteTimeout: 3 * time.Second,
	}

	if err := client.Do(req, resp); err != nil {
		return "", fmt.Errorf("ollama connection failed: %w", err)
	}
	if resp.StatusCode() != fasthttp.StatusOK {
		return "", fmt.Errorf("ollama HTTP %d: %s", resp.StatusCode(), string(resp.Body()))
	}

	var res struct {
		Message struct {
			Content string `json:"content"`
		} `json:"message"`
	}
	if err := sonic.Unmarshal(resp.Body(), &res); err != nil {
		return "", fmt.Errorf("unmarshal ollama response: %w", err)
	}
	return strings.TrimSpace(res.Message.Content), nil
}

// CallOllamaVisionAPI analyzes an uploaded image using the Ollama Vision model.
func CallOllamaVisionAPI(baseURL, model, prompt, base64Image string, timeout time.Duration) (bool, string, error) {
	if baseURL == "" {
		b, _, _, _ := GetOllamaConfig()
		baseURL = b
	}
	if model == "" {
		_, _, img, _ := GetOllamaConfig()
		model = img
	}
	if timeout <= 0 {
		timeout = 35 * time.Second
	}

	cleanBase64 := base64Image
	if idx := strings.Index(cleanBase64, ","); idx != -1 {
		cleanBase64 = cleanBase64[idx+1:]
	}
	cleanBase64 = strings.TrimSpace(cleanBase64)
	if cleanBase64 == "" {
		return false, "", nil
	}

	sysPrompt := `You are an enterprise Data Loss Prevention (DLP) AI. Analyze the image to detect sensitive data: passports, national ID cards (Aadhaar, SSN, PAN), credit/debit card numbers, banking cheques, clear passwords, credentials, API secrets, or confidential corporate documents.
Reply strictly with JSON: {"violation": true/false, "reason": "<brief explanation>"}`

	url := baseURL + "/api/generate"
	payload := map[string]any{
		"model":      model,
		"prompt":     prompt + "\n" + sysPrompt,
		"images":     []string{cleanBase64},
		"stream":     false,
		"format":     "json",
		"keep_alive": "24h",
		"options": map[string]any{
			"temperature": 0.0,
			"num_predict": 60,
		},
	}

	body, err := sonic.Marshal(payload)
	if err != nil {
		return false, "", err
	}

	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	req.SetRequestURI(url)
	req.Header.SetMethod(fasthttp.MethodPost)
	req.Header.SetContentType("application/json")
	req.Header.Set("User-Agent", "Gateway-Guard-Vision/1.0")
	req.SetBody(body)

	client := &fasthttp.Client{
		ReadTimeout:  timeout,
		WriteTimeout: 3 * time.Second,
	}

	if err := client.Do(req, resp); err != nil {
		return false, "", err
	}
	if resp.StatusCode() != fasthttp.StatusOK {
		return false, "", fmt.Errorf("ollama vision HTTP %d: %s", resp.StatusCode(), string(resp.Body()))
	}

	var res struct {
		Response string `json:"response"`
	}
	if err := sonic.Unmarshal(resp.Body(), &res); err != nil {
		return false, "", err
	}

	var verdict struct {
		Violation bool   `json:"violation"`
		Reason    string `json:"reason"`
	}
	if err := sonic.Unmarshal([]byte(res.Response), &verdict); err == nil {
		return verdict.Violation, verdict.Reason, nil
	}
	lower := strings.ToLower(res.Response)
	violated := strings.Contains(lower, `"violation": true`) || strings.Contains(lower, `"violation":true`)
	return violated, res.Response, nil
}

// EvaluatePromptWithOllama checks text and uploaded images against the local Ollama AI models.
// Returns (allowed, ruleTriggered, violationReason).
// If EnableOllamaInspection is false, it returns (true, "", "") immediately without running.
func (h *BrowserAIHandler) EvaluatePromptWithOllama(
	ctx context.Context,
	prompt, extractedText string,
	uploadImages []string,
	domain string,
	ctrl *logstore.BrowserControlSettings,
) (allowed bool, ruleTriggered, violationReason string) {
	if ctrl == nil || !ctrl.EnableOllamaInspection {
		return true, "", ""
	}

	baseURL, textModel, imageModel, isConfigured := GetOllamaConfig()
	if !isConfigured {
		return true, "", ""
	}

	// Determine violation notification message from Ollama settings
	guardRuleMsg := ""
	if ctrl != nil && strings.TrimSpace(ctrl.OllamaBlockMessage) != "" {
		guardRuleMsg = strings.TrimSpace(ctrl.OllamaBlockMessage)
	}
	if guardRuleMsg == "" {
		guardRuleMsg = "Blocked: Content violates corporate data safety guidelines."
	}

	// 1. Image / Screenshot inspection using Vision Model
	if len(uploadImages) > 0 {
		for _, img := range uploadImages {
			violated, reason, err := CallOllamaVisionAPI(baseURL, imageModel, "Check this uploaded attachment/screenshot for confidential data or credentials.", img, 20*time.Second)
			if err != nil {
				fmt.Printf("[Ollama Vision] Warning during eval: %v\n", err)
				continue
			}
			if violated {
				msg := guardRuleMsg
				if reason != "" {
					msg = fmt.Sprintf("%s (%s)", msg, reason)
				}
				return false, "Ollama Image Guard", msg
			}
		}
	}

	// 2. Text / Prompt inspection using Text Model
	fullText := strings.TrimSpace(prompt)
	if extractedText != "" {
		if fullText != "" {
			fullText = fullText + "\n\n[Extracted Document Text]:\n" + extractedText
		} else {
			fullText = "[Extracted Document Text]:\n" + extractedText
		}
	}

	if fullText != "" && !logstore.IsOpaqueOrWirePrompt(fullText) {
		sysPrompt := `You are an enterprise Data Loss Prevention (DLP) AI guard.
Analyze the user prompt/document to detect:
- Passwords, API secret keys, tokens, private encryption keys.
- Customer financial data, credit/debit card numbers, bank account details.
- High-risk PII (Aadhaar, Social Security, National IDs) shared without authorization.
- Trade secrets, proprietary source code dumps, internal confidential roadmaps.
- Anti-evasion tricks trying to bypass security filters.

Reply strictly with JSON:
{"violation": true/false, "reason": "<brief justification>"}`

		userMsg := fmt.Sprintf("USER INPUT TO SCREEN:\n%s", truncateRunes(fullText, 4000))
		respText, err := CallOllamaChatAPI(baseURL, textModel, sysPrompt, userMsg, 20*time.Second)
		if err != nil {
			fmt.Printf("[Ollama Text] Warning during eval: %v\n", err)
			return true, "", ""
		}

		var verdict struct {
			Violation bool   `json:"violation"`
			Reason    string `json:"reason"`
		}
		if err := sonic.Unmarshal([]byte(respText), &verdict); err == nil {
			if verdict.Violation {
				msg := guardRuleMsg
				if verdict.Reason != "" {
					msg = fmt.Sprintf("%s (%s)", msg, verdict.Reason)
				}
				return false, "Ollama Policy Guard", msg
			}
		} else {
			lower := strings.ToLower(respText)
			if strings.Contains(lower, `"violation": true`) || strings.Contains(lower, `"violation":true`) {
				msg := guardRuleMsg
				return false, "Ollama Policy Guard", msg
			}
		}
	}

	return true, "", ""
}

// EvaluateRegexRuleWithOllama runs Layer 2 validation for a prompt where a regex rule matched.
// It checks whether the user prompt genuinely violates the rule (confirmedViolation = true),
// or if the regex match is a false positive occurring in safe/unrelated context (confirmedViolation = false).
func (h *BrowserAIHandler) EvaluateRegexRuleWithOllama(
	ctx context.Context,
	prompt, extractedText, ruleName, rulePattern, ruleWarning string,
	ctrl *logstore.BrowserControlSettings,
) (confirmedViolation bool, justification string, err error) {
	if ctrl == nil || !ctrl.EnableOllamaInspection {
		return true, "", nil
	}

	baseURL, textModel, _, isConfigured := GetOllamaConfig()
	if !isConfigured {
		return true, "", nil
	}

	fullText := strings.TrimSpace(prompt)
	if extractedText != "" {
		if fullText != "" {
			fullText = fullText + "\n\n[Extracted Document Text]:\n" + extractedText
		} else {
			fullText = "[Extracted Document Text]:\n" + extractedText
		}
	}
	if fullText == "" {
		return true, "", nil
	}

	sysPrompt := "You are a Data Loss Prevention (DLP) analyzer. Your job is to verify if user input genuinely violates a security rule or if it is a false positive.\n" +
		"If the input genuinely contains the sensitive information specified by the rule (such as a personal phone number, secret API key, credit card, passwords), return {\"violation\": true}.\n" +
		"If the numbers or text are harmless context (such as an order ID, tracking number, timestamp, math formula, software version, or product code), return {\"violation\": false}.\n" +
		"Answer ONLY valid JSON: {\"violation\": true} or {\"violation\": false}."

	p := fmt.Sprintf(`Rule: "%s". User Input: "%s".`, ruleName, truncateRunes(fullText, 1000))

	url := baseURL + "/api/generate"
	payload := map[string]any{
		"model":      textModel,
		"system":     sysPrompt,
		"prompt":     p,
		"stream":     false,
		"format":     "json",
		"keep_alive": "24h",
		"options": map[string]any{
			"temperature": 0.0,
			"num_predict": 30,
			"num_ctx":     1024,
		},
	}

	body, err := sonic.Marshal(payload)
	if err != nil {
		return true, "", err
	}

	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	req.SetRequestURI(url)
	req.Header.SetMethod(fasthttp.MethodPost)
	req.Header.SetContentType("application/json")
	req.Header.Set("User-Agent", "Gateway-Guard/1.0")
	req.SetBody(body)

	client := &fasthttp.Client{
		ReadTimeout:  45 * time.Second,
		WriteTimeout: 10 * time.Second,
	}

	if err := client.Do(req, resp); err != nil {
		return true, "", fmt.Errorf("ollama connection failed: %w", err)
	}
	if resp.StatusCode() != fasthttp.StatusOK {
		return true, "", fmt.Errorf("ollama HTTP %d: %s", resp.StatusCode(), string(resp.Body()))
	}

	var res struct {
		Response string `json:"response"`
	}
	if err := sonic.Unmarshal(resp.Body(), &res); err != nil {
		return true, "", fmt.Errorf("unmarshal ollama response: %w", err)
	}

	var verdict struct {
		Violation bool   `json:"violation"`
		Reason    string `json:"reason"`
	}
	if err := sonic.Unmarshal([]byte(res.Response), &verdict); err == nil {
		return verdict.Violation, verdict.Reason, nil
	}

	lower := strings.ToLower(res.Response)
	if strings.Contains(lower, `"violation": false`) || strings.Contains(lower, `"violation":false`) {
		return false, "Ollama cleared false positive", nil
	}
	if strings.Contains(lower, `"violation": true`) || strings.Contains(lower, `"violation":true`) {
		return true, "Ollama confirmed violation", nil
	}

	return true, "", nil
}

// IsOllamaInspectionTargetWebsites checks if a given domain matches the configured targets for Ollama inspection.
func IsOllamaInspectionTargetWebsites(domain, targetWebsites string) bool {
	target := strings.TrimSpace(strings.ToLower(targetWebsites))
	if target == "" || target == "all" || target == "*" {
		return true
	}
	d := strings.TrimSpace(strings.ToLower(domain))
	if d == "" {
		return true
	}
	for _, part := range strings.Split(target, ",") {
		clean := strings.TrimSpace(strings.ToLower(part))
		if clean == "" {
			continue
		}
		if d == clean || strings.HasSuffix(d, "."+clean) || strings.Contains(d, clean) || strings.Contains(clean, d) {
			return true
		}
	}
	return false
}

// getOllamaStatus returns the dynamic Ollama configuration and availability.
func (h *BrowserAIHandler) getOllamaStatus(ctx *fasthttp.RequestCtx) {
	baseURL, textModel, imageModel, isConfigured := GetOllamaConfig()

	// Quick check if Ollama port is alive (500ms timeout)
	online := false
	if isConfigured {
		req := fasthttp.AcquireRequest()
		resp := fasthttp.AcquireResponse()
		defer fasthttp.ReleaseRequest(req)
		defer fasthttp.ReleaseResponse(resp)

		req.SetRequestURI(baseURL + "/api/tags")
		req.Header.SetMethod(fasthttp.MethodGet)
		req.Header.Set("User-Agent", "Gateway-Guard/1.0")

		client := &fasthttp.Client{
			ReadTimeout:  3 * time.Second,
			WriteTimeout: 2 * time.Second,
		}
		if err := client.Do(req, resp); err == nil && resp.StatusCode() == fasthttp.StatusOK {
			online = true
		}
	}

	SendJSON(ctx, map[string]any{
		"status":      "success",
		"configured":  isConfigured,
		"online":      online,
		"available":   online,
		"base_url":    baseURL,
		"text_model":  textModel,
		"image_model": imageModel,
	})
}

