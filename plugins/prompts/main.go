// Package prompts implements the Gateway LLM plugin that resolves stored prompt templates
// from the config store and prepends their messages to chat and Responses API requests.
// HTTP clients select a prompt via x-uf-prompt-id / x-uf-prompt-version headers; optional
// custom PromptResolver implementations can override how ID and version are chosen.
package prompts

import (
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"sync"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

const (
	// PluginName is the canonical name registered for the prompts plugin.
	PluginName = "prompts"

	// PromptIDHeader and PromptVersionHeader are request headers copied into GatewayContext
	// in HTTPTransportPreHook so PreLLMHook and custom resolvers can read them.
	PromptIDHeader      = "x-uf-prompt-id"
	PromptVersionHeader = "x-uf-prompt-version"
	// PromptEnvironmentHeader selects a Prompt Repository deployment by environment name
	// (e.g. production / staging). With x-uf-prompt-id it picks that prompt's deployed
	// version; without it, the most recently updated enabled deployment for the environment.
	PromptEnvironmentHeader = "x-uf-prompt-environment"
	// SkillIDHeader injects a Skills Repository skill_md_body as a system message.
	SkillIDHeader = "x-uf-skill-id"
	// PromptInjectHeader set to "false" tags the request with the prompt (logs, guardrails)
	// without prepending its template — for clients such as the playground that already
	// send the full conversation.
	PromptInjectHeader = "x-uf-prompt-inject"

	// PromptIDKey and PromptVersionKey are context keys for the resolved header values.
	PromptIDKey          schemas.GatewayContextKey = PromptIDHeader
	PromptVersionKey     schemas.GatewayContextKey = PromptVersionHeader
	PromptEnvironmentKey schemas.GatewayContextKey = PromptEnvironmentHeader
	SkillIDKey           schemas.GatewayContextKey = SkillIDHeader
	PromptInjectKey      schemas.GatewayContextKey = PromptInjectHeader
)

// InMemoryStore is the data source for prompts and all versions. Implementations typically
// wrap the framework config store; the plugin keeps an in-memory index built by loadCache.
type InMemoryStore interface {
	GetPrompts(ctx context.Context, folderID *string) ([]configstoreTables.TablePrompt, error)
	GetAllPromptVersions(ctx context.Context) ([]configstoreTables.TablePromptVersion, error)
}

// PromptDeploymentStore optionally lists environment deployments so the default resolver
// can map x-uf-prompt-environment → prompt id + version when no explicit prompt id is set.
type PromptDeploymentStore interface {
	ListPromptDeployments(ctx context.Context, promptID string) ([]configstoreTables.TablePromptDeployment, error)
}

// SkillBodyStore optionally loads Skills Repository bodies for x-uf-skill-id injection.
type SkillBodyStore interface {
	GetSkillLean(ctx context.Context, id string) (*configstoreTables.TableSkill, error)
	GetSkillByName(ctx context.Context, name string) (*configstoreTables.TableSkill, error)
}

// VirtualKeyLookupStore optionally resolves prompt-pinned virtual key IDs into their secret values.
type VirtualKeyLookupStore interface {
	GetVirtualKey(ctx context.Context, id string) (*configstoreTables.TableVirtualKey, error)
}

// PromptResolver decides which prompt and version to inject for a given request.
// Returning an empty promptID means no injection for this request.
type PromptResolver interface {
	Resolve(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) (promptID string, versionNumber int, err error)
}

// headerResolver is the default OSS resolver: it reads prompt ID and version from context
// keys populated from HTTP headers in HTTPTransportPreHook (x-uf-prompt-id, x-uf-prompt-version).
type headerResolver struct {
	logger schemas.Logger
}

// Resolve returns the prompt ID and version number from context. An empty promptID means
// no prompt injection for this request. Version 0 means “use latest” when passed to resolveVersion.
func (r *headerResolver) Resolve(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) (string, int, error) {
	promptID := gateway.GetStringFromContext(ctx, PromptIDKey)
	versionNumber, err := parseNumberFromContext(ctx, PromptVersionKey)
	if err != nil {
		return "", 0, fmt.Errorf("failed to parse version number: %w", err)
	}
	if promptID != "" {
		return promptID, versionNumber, nil
	}

	// Fall back to reading prompt_id and prompt_version from body (ExtraParams)
	if req != nil && req.ChatRequest != nil && req.ChatRequest.Params != nil && req.ChatRequest.Params.ExtraParams != nil {
		extra := req.ChatRequest.Params.ExtraParams
		if rawID, ok := extra["prompt_id"]; ok {
			if idStr, ok := rawID.(string); ok && strings.TrimSpace(idStr) != "" {
				promptID = strings.TrimSpace(idStr)
				delete(extra, "prompt_id")
			}
		}
		if promptID != "" && versionNumber == 0 {
			if rawVer, ok := extra["prompt_version"]; ok {
				if vNum, ok := schemas.SafeExtractInt(rawVer); ok {
					versionNumber = vNum
					delete(extra, "prompt_version")
				}
			}
		}
	} else if req != nil && req.ResponsesRequest != nil && req.ResponsesRequest.Params != nil && req.ResponsesRequest.Params.ExtraParams != nil {
		extra := req.ResponsesRequest.Params.ExtraParams
		if rawID, ok := extra["prompt_id"]; ok {
			if idStr, ok := rawID.(string); ok && strings.TrimSpace(idStr) != "" {
				promptID = strings.TrimSpace(idStr)
				delete(extra, "prompt_id")
			}
		}
		if promptID != "" && versionNumber == 0 {
			if rawVer, ok := extra["prompt_version"]; ok {
				if vNum, ok := schemas.SafeExtractInt(rawVer); ok {
					versionNumber = vNum
					delete(extra, "prompt_version")
				}
			}
		}
	}
	return promptID, versionNumber, nil
}

// deploymentAwareResolver prefers explicit prompt headers, then falls back to an enabled
// Prompt Repository deployment for x-uf-prompt-environment (x-uf-dim-environment only
// when a prompt id was given).
type deploymentAwareResolver struct {
	headers     *headerResolver
	deployments PromptDeploymentStore
	logger      schemas.Logger
}

func (r *deploymentAwareResolver) Resolve(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) (string, int, error) {
	promptID, versionNumber, err := r.headers.Resolve(ctx, req)
	if err != nil {
		return "", 0, err
	}
	// An explicit version always wins.
	if promptID != "" && versionNumber > 0 {
		return promptID, versionNumber, nil
	}

	env := strings.TrimSpace(gateway.GetStringFromContext(ctx, PromptEnvironmentKey))
	if env == "" && promptID != "" {
		// The generic environment dimension only picks a version for a prompt the caller named;
		// it never injects a prompt into traffic that did not ask for one.
		if dims, ok := ctx.Value(schemas.GatewayContextKeyDimensions).(map[string]string); ok {
			env = strings.TrimSpace(dims["environment"])
		}
	}
	if env == "" || r.deployments == nil {
		return promptID, versionNumber, nil
	}

	rows, err := r.deployments.ListPromptDeployments(ctx, promptID)
	if err != nil {
		return "", 0, fmt.Errorf("list prompt deployments: %w", err)
	}
	var best *configstoreTables.TablePromptDeployment
	for i := range rows {
		row := &rows[i]
		if !row.Enabled || row.PromptID == "" {
			continue
		}
		if promptID != "" && row.PromptID != promptID {
			continue
		}
		if !strings.EqualFold(strings.TrimSpace(row.Environment), env) {
			continue
		}
		if best == nil || row.UpdatedAt.After(best.UpdatedAt) {
			best = row
		}
	}
	if best == nil {
		return promptID, versionNumber, nil
	}
	return best.PromptID, best.VersionNumber, nil
}

// Plugin implements schemas.LLMPlugin (and HTTP transport hooks) for server-side prompt injection.
// It loads prompts and versions into memory, resolves which version to use per request, merges
// the version’s model parameters with the client request (request wins), and prepends template
// messages before chat or Responses input.
//
// Fields:
//   - store: backing persistence for prompts and versions
//   - logger: Gateway logger for non-fatal merge/param warnings
//   - resolver: chooses prompt ID and version; defaults to headerResolver
//   - mu: protects promptsByID and versionsByPromptAndNumber
//   - promptsByID: prompt ID → prompt row (includes LatestVersion when using “latest”)
//   - versionsByPromptAndNumber: prompt ID → version number → version row
type Plugin struct {
	store    InMemoryStore
	logger   schemas.Logger
	resolver PromptResolver

	mu                        sync.RWMutex
	promptsByID               map[string]*configstoreTables.TablePrompt
	versionsByPromptAndNumber map[string]map[int]*configstoreTables.TablePromptVersion
}

// Init constructs a Plugin using the default header-based resolver (x-uf-prompt-id /
// x-uf-prompt-version), with optional environment deployment resolution when the store
// implements PromptDeploymentStore.
//
// Parameters:
//   - ctx: used for the initial loadCache call
//   - store: required config store backend for prompts
//   - logger: used by the default resolver and param merge paths
//
// Returns:
//   - schemas.LLMPlugin: the initialized plugin
//   - error: if the store is missing or the initial cache load fails
func Init(ctx context.Context, store InMemoryStore, logger schemas.Logger) (schemas.LLMPlugin, error) {
	headers := &headerResolver{logger: logger}
	var resolver PromptResolver = headers
	if ds, ok := store.(PromptDeploymentStore); ok {
		resolver = &deploymentAwareResolver{headers: headers, deployments: ds, logger: logger}
	}
	return InitWithResolver(ctx, store, resolver, logger)
}

// InitWithResolver constructs a Plugin with an explicit PromptResolver (nil falls back to headerResolver).
//
// Parameters:
//   - ctx: used for the initial loadCache call
//   - store: required config store backend for prompts
//   - resolver: custom resolution logic; if nil, headerResolver is used
//   - logger: passed to the default resolver when it is constructed internally
//
// Returns:
//   - *Plugin: the initialized plugin (concrete type for Reload and handler integration)
//   - error: if the store is missing or the initial cache load fails
func InitWithResolver(ctx context.Context, store InMemoryStore, resolver PromptResolver, logger schemas.Logger) (*Plugin, error) {
	if store == nil {
		return nil, fmt.Errorf("config store is required for prompts plugin")
	}
	if resolver == nil {
		resolver = &headerResolver{logger: logger}
	}
	p := &Plugin{
		store:                     store,
		logger:                    logger,
		resolver:                  resolver,
		promptsByID:               make(map[string]*configstoreTables.TablePrompt),
		versionsByPromptAndNumber: make(map[string]map[int]*configstoreTables.TablePromptVersion),
	}
	if err := p.loadCache(ctx); err != nil {
		return nil, fmt.Errorf("failed to load prompts into memory: %w", err)
	}
	return p, nil
}

// loadCache rebuilds the in-memory maps with exactly two DB queries:
// one for all prompts (with their latest version), one for all versions.
func (p *Plugin) loadCache(ctx context.Context) error {
	prompts, err := p.store.GetPrompts(ctx, nil)
	if err != nil {
		return err
	}

	versions, err := p.store.GetAllPromptVersions(ctx)
	if err != nil {
		return fmt.Errorf("loading all prompt versions: %w", err)
	}

	newPrompts := make(map[string]*configstoreTables.TablePrompt, len(prompts))
	for i := range prompts {
		newPrompts[prompts[i].ID] = &prompts[i]
	}

	newVersionsByPromptAndNumber := make(map[string]map[int]*configstoreTables.TablePromptVersion)
	for i := range versions {
		v := &versions[i]
		if _, ok := newVersionsByPromptAndNumber[v.PromptID]; !ok {
			newVersionsByPromptAndNumber[v.PromptID] = make(map[int]*configstoreTables.TablePromptVersion)
		}
		newVersionsByPromptAndNumber[v.PromptID][v.VersionNumber] = v
	}

	p.mu.Lock()
	p.promptsByID = newPrompts
	p.versionsByPromptAndNumber = newVersionsByPromptAndNumber
	p.mu.Unlock()
	return nil
}

// Reload refreshes the in-memory cache from the store. Called by the HTTP handler
// after any create/update/delete operation on prompts or versions.
func (p *Plugin) Reload(ctx context.Context) error {
	return p.loadCache(ctx)
}

// GetName returns the plugin identifier ("prompts").
func (p *Plugin) GetName() string {
	return PluginName
}

// HTTPTransportPreHook copies x-uf-prompt-id, x-uf-prompt-version, and
// x-uf-prompt-environment from the incoming HTTP request into GatewayContext so the
// default resolvers and PreLLMHook can read them.
func (p *Plugin) HTTPTransportPreHook(ctx *schemas.GatewayContext, req *schemas.HTTPRequest) (*schemas.HTTPResponse, error) {
	if req == nil {
		return nil, nil
	}
	if id := strings.TrimSpace(req.CaseInsensitiveHeaderLookup(PromptIDHeader)); id != "" {
		ctx.SetValue(PromptIDKey, id)
	}
	if v := strings.TrimSpace(req.CaseInsensitiveHeaderLookup(PromptVersionHeader)); v != "" {
		ctx.SetValue(PromptVersionKey, v)
	}
	if env := strings.TrimSpace(req.CaseInsensitiveHeaderLookup(PromptEnvironmentHeader)); env != "" {
		ctx.SetValue(PromptEnvironmentKey, env)
	}
	if skillID := strings.TrimSpace(req.CaseInsensitiveHeaderLookup(SkillIDHeader)); skillID != "" {
		ctx.SetValue(SkillIDKey, skillID)
	}
	if inject := strings.TrimSpace(req.CaseInsensitiveHeaderLookup(PromptInjectHeader)); inject != "" {
		ctx.SetValue(PromptInjectKey, inject)
	}
	return nil, nil
}

// HTTPTransportPostHook is a no-op; this plugin does not modify HTTP response headers.
func (p *Plugin) HTTPTransportPostHook(ctx *schemas.GatewayContext, req *schemas.HTTPRequest, resp *schemas.HTTPResponse) error {
	return nil
}

// HTTPTransportStreamChunkHook passes streaming chunks through unchanged; prompt injection
// happens in PreLLMHook before the provider call.
func (p *Plugin) HTTPTransportStreamChunkHook(ctx *schemas.GatewayContext, req *schemas.HTTPRequest, chunk *schemas.GatewayStreamChunk) (*schemas.GatewayStreamChunk, error) {
	return chunk, nil
}

// PreRequestHook resolves the target prompt early and publishes any configured Virtual Key or
// provider API key pin via dedicated non-reserved pin context keys so core promotes them before
// governance routing/enforcement and provider key selection.
func (p *Plugin) PreRequestHook(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) error {
	if ctx == nil || req == nil || p.resolver == nil {
		return nil
	}
	promptID, versionNumber, err := p.resolvePromptRef(ctx, req)
	if err != nil || promptID == "" {
		return nil
	}
	prompt, version, found := p.resolveVersion(promptID, versionNumber)
	if !found || version == nil {
		return nil
	}
	if prompt != nil {
		if prompt.ID != "" {
			ctx.SetValue(schemas.GatewayContextKeySelectedPromptID, prompt.ID)
		}
		if prompt.Name != "" {
			ctx.SetValue(schemas.GatewayContextKeySelectedPromptName, prompt.Name)
		}
	}
	ctx.SetValue(schemas.GatewayContextKeySelectedPromptVersion, strconv.Itoa(version.VersionNumber))
	p.applyPromptKeyPins(ctx, version, false)
	return nil
}

// resolvePromptRef reads prompt ID and version without stripping ExtraParams keys, so
// PreLLMHook still receives the full request on both primary and fallback attempts.
func (p *Plugin) resolvePromptRef(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) (string, int, error) {
	if _, ok := p.resolver.(*headerResolver); !ok {
		if _, ok := p.resolver.(*deploymentAwareResolver); !ok {
			return p.resolver.Resolve(ctx, req)
		}
	}
	var extra map[string]interface{}
	if req != nil && req.ChatRequest != nil && req.ChatRequest.Params != nil {
		extra = req.ChatRequest.Params.ExtraParams
	} else if req != nil && req.ResponsesRequest != nil && req.ResponsesRequest.Params != nil {
		extra = req.ResponsesRequest.Params.ExtraParams
	}
	var savedID, savedVer any
	var hadID, hadVer bool
	if extra != nil {
		savedID, hadID = extra["prompt_id"]
		savedVer, hadVer = extra["prompt_version"]
	}
	promptID, versionNumber, err := p.resolver.Resolve(ctx, req)
	if extra != nil {
		if hadID {
			extra["prompt_id"] = savedID
		}
		if hadVer {
			extra["prompt_version"] = savedVer
		}
	}
	return promptID, versionNumber, err
}

func cleanPromptPinValue(raw any) string {
	s, ok := raw.(string)
	if !ok {
		return ""
	}
	s = strings.TrimSpace(s)
	if s == "" || s == "__auto__" || s == "__none__" {
		return ""
	}
	return s
}

func (p *Plugin) resolveVirtualKeySecret(ctx context.Context, ref string) string {
	ref = strings.TrimSpace(ref)
	if ref == "" {
		return ""
	}
	if strings.HasPrefix(strings.ToLower(ref), "sk-uf-") {
		return ref
	}
	if vks, ok := p.store.(VirtualKeyLookupStore); ok && vks != nil {
		if vk, err := vks.GetVirtualKey(ctx, ref); err == nil && vk != nil && vk.IsActiveValue() {
			if val := strings.TrimSpace(vk.Value.GetValue()); val != "" {
				return val
			}
		}
	}
	return ""
}

func (p *Plugin) applyPromptKeyPins(ctx *schemas.GatewayContext, version *configstoreTables.TablePromptVersion, allowDirectFallback bool) {
	if ctx == nil || version == nil || version.ModelParams == nil {
		return
	}
	if gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyVirtualKey) != "" ||
		gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyAPIKeyID) != "" {
		return
	}
	if vkRef := cleanPromptPinValue(version.ModelParams["virtual_key_id"]); vkRef != "" {
		if vkSecret := p.resolveVirtualKeySecret(ctx, vkRef); vkSecret != "" {
			ctx.SetValue(schemas.GatewayContextKeyPromptPinnedVirtualKey, vkSecret)
			if allowDirectFallback {
				ctx.SetValue(schemas.GatewayContextKeyVirtualKey, vkSecret)
			}
			return
		}
	}
	if apiKeyID := cleanPromptPinValue(version.ModelParams["api_key_id"]); apiKeyID != "" {
		ctx.SetValue(schemas.GatewayContextKeyPromptPinnedAPIKeyID, apiKeyID)
		if allowDirectFallback {
			ctx.SetValue(schemas.GatewayContextKeyAPIKeyID, apiKeyID)
		}
	}
}

// PreLLMHook resolves the prompt via PromptResolver, loads the version from the in-memory
// cache, sets governance/observability context (selected prompt name and version), merges
// version ModelParams with the request (request overrides), converts stored messages to
// chat messages, and prepends them to Chat or Responses input. Non-HTTP transports rely
// on context keys set by callers instead of HTTPTransportPreHook.
//
// Parameters:
//   - ctx: may set GatewayContextKeySelectedPromptName, GatewayContextKeySelectedPromptID and GatewayContextKeySelectedPromptVersion when a prompt is applied
//   - req: chat or Responses request to mutate in place
//
// Returns:
//   - *schemas.GatewayRequest: possibly modified request
//   - *schemas.LLMPluginShortCircuit: always nil
//   - error: resolution failure or missing prompt/version; invalid or empty template returns
//     the request unchanged with a nil error
func (p *Plugin) PreLLMHook(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) (*schemas.GatewayRequest, *schemas.LLMPluginShortCircuit, error) {
	if req == nil {
		return req, nil, nil
	}

	promptID, versionNumber, err := p.resolver.Resolve(ctx, req)
	if err != nil {
		if p.logger != nil {
			p.logger.Warn("prompts plugin: failed to resolve prompt: %v", err)
		}
		return req, nil, nil
	}
	if promptID == "" {
		p.injectSkillSystemMessage(ctx, req)
		return req, nil, nil
	}

	prompt, version, found := p.resolveVersion(promptID, versionNumber)
	if !found {
		if p.logger != nil {
			p.logger.Warn("prompts plugin: prompt or version not found: promptID=%s versionNumber=%d", promptID, versionNumber)
		}
		p.injectSkillSystemMessage(ctx, req)
		return req, nil, nil
	}

	if version == nil {
		if p.logger != nil {
			p.logger.Warn("prompts plugin: prompt has no resolved version: promptID=%s", promptID)
		}
		p.injectSkillSystemMessage(ctx, req)
		return req, nil, nil
	}

	if prompt != nil {
		if prompt.ID != "" {
			ctx.SetValue(schemas.GatewayContextKeySelectedPromptID, prompt.ID)
		}
		if prompt.Name != "" {
			ctx.SetValue(schemas.GatewayContextKeySelectedPromptName, prompt.Name)
		}
	}
	ctx.SetValue(schemas.GatewayContextKeySelectedPromptVersion, strconv.Itoa(version.VersionNumber))

	versionSkillIDs := extractVersionSkillIDs(version)

	if strings.EqualFold(strings.TrimSpace(gateway.GetStringFromContext(ctx, PromptInjectKey)), "false") {
		p.injectSkillSystemMessage(ctx, req, versionSkillIDs...)
		return req, nil, nil
	}

	// Apply model params from the version (version params are defaults; request params win).
	switch {
	case req.ChatRequest != nil:
		applyVersionParamsToChatRequest(version, req.ChatRequest, p.logger)
		if req.ChatRequest.Model == "" && version.Model != "" {
			req.ChatRequest.Model = version.Model
		}
	case req.ResponsesRequest != nil:
		applyVersionParamsToResponsesRequest(version, req.ResponsesRequest, p.logger)
		if req.ResponsesRequest.Model == "" && version.Model != "" {
			req.ResponsesRequest.Model = version.Model
		}
	}

	// Route to virtual key or provider API key if specified in prompt version and not already set.
	// Note: during Gateway pipeline execution PreRequestHook handles promotion while restricted writes
	// are unblocked; this fallback supports direct PreLLMHook unit invocations.
	p.applyPromptKeyPins(ctx, version, true)

	template, err := chatMessagesFromVersionMessages(version.Messages)
	if err != nil {
		p.logger.Warn("prompts plugin: failed to convert version messages to chat messages: %v", err)
	} else if len(template) > 0 {
		switch {
		case req.ChatRequest != nil:
			mergeChatMessages(&req.ChatRequest.Input, template)
		case req.ResponsesRequest != nil:
			mergeResponsesMessages(&req.ResponsesRequest.Input, template)
		}
	}

	// Prepend skill system message so it sits at the very top (index 0).
	// Prefers explicit header; falls back to prompt version's configured skill_id / prompt_allowed_skills.
	p.injectSkillSystemMessage(ctx, req, versionSkillIDs...)

	return req, nil, nil
}

func extractVersionSkillIDs(version *configstoreTables.TablePromptVersion) []string {
	if version == nil || version.ModelParams == nil {
		return nil
	}
	var versionSkillIDs []string
	if rawSkill, ok := version.ModelParams["skill_id"]; ok {
		if skillStr, ok := rawSkill.(string); ok && strings.TrimSpace(skillStr) != "" {
			versionSkillIDs = append(versionSkillIDs, strings.TrimSpace(skillStr))
		}
	}
	if rawAllowed, ok := version.ModelParams["prompt_allowed_skills"]; ok {
		switch v := rawAllowed.(type) {
		case []string:
			for _, s := range v {
				if trimmed := strings.TrimSpace(s); trimmed != "" && !slices.Contains(versionSkillIDs, trimmed) {
					versionSkillIDs = append(versionSkillIDs, trimmed)
				}
			}
		case []any:
			for _, item := range v {
				if s, ok := item.(string); ok {
					if trimmed := strings.TrimSpace(s); trimmed != "" && !slices.Contains(versionSkillIDs, trimmed) {
						versionSkillIDs = append(versionSkillIDs, trimmed)
					}
				}
			}
		case string:
			for _, part := range strings.Split(v, ",") {
				if trimmed := strings.TrimSpace(part); trimmed != "" && !slices.Contains(versionSkillIDs, trimmed) {
					versionSkillIDs = append(versionSkillIDs, trimmed)
				}
			}
		}
	}
	return versionSkillIDs
}

// injectSkillSystemMessage prepends Skills Repository skill_md_body when
// x-uf-skill-id (or skill name) is present on the request context, or supplied via skillRefOverrides.
func (p *Plugin) injectSkillSystemMessage(ctx *schemas.GatewayContext, req *schemas.GatewayRequest, skillRefOverrides ...string) {
	var candidates []string

	// 1. Context header x-uf-skill-id (explicit client override)
	if headerRef := strings.TrimSpace(gateway.GetStringFromContext(ctx, SkillIDKey)); headerRef != "" {
		for _, part := range strings.Split(headerRef, ",") {
			if trimmed := strings.TrimSpace(part); trimmed != "" && !slices.Contains(candidates, trimmed) {
				candidates = append(candidates, trimmed)
			}
		}
	}

	// 2. Request ExtraParams (skill_id, skill, skills)
	var extraMap map[string]interface{}
	if req.ChatRequest != nil && req.ChatRequest.Params != nil && req.ChatRequest.Params.ExtraParams != nil {
		extraMap = req.ChatRequest.Params.ExtraParams
	} else if req.ResponsesRequest != nil && req.ResponsesRequest.Params != nil && req.ResponsesRequest.Params.ExtraParams != nil {
		extraMap = req.ResponsesRequest.Params.ExtraParams
	}

	if extraMap != nil {
		for _, k := range []string{"skill_id", "skill", "skills"} {
			if val, ok := extraMap[k]; ok {
				delete(extraMap, k)
				if len(candidates) == 0 {
					switch v := val.(type) {
					case string:
						for _, part := range strings.Split(v, ",") {
							if trimmed := strings.TrimSpace(part); trimmed != "" && !slices.Contains(candidates, trimmed) {
								candidates = append(candidates, trimmed)
							}
						}
					case []any:
						for _, item := range v {
							if s, ok := item.(string); ok {
								if trimmed := strings.TrimSpace(s); trimmed != "" && !slices.Contains(candidates, trimmed) {
									candidates = append(candidates, trimmed)
								}
							}
						}
					case []string:
						for _, s := range v {
							if trimmed := strings.TrimSpace(s); trimmed != "" && !slices.Contains(candidates, trimmed) {
								candidates = append(candidates, trimmed)
							}
						}
					}
				}
			}
		}
	}

	// 3. Prompt version defaults from ModelParams (used when no explicit client skill is provided)
	if len(candidates) == 0 {
		for _, override := range skillRefOverrides {
			for _, part := range strings.Split(override, ",") {
				if trimmed := strings.TrimSpace(part); trimmed != "" && !slices.Contains(candidates, trimmed) {
					candidates = append(candidates, trimmed)
				}
			}
		}
	}

	if len(candidates) == 0 {
		return
	}

	store, ok := p.store.(SkillBodyStore)
	if !ok || store == nil {
		return
	}

	var systemMsgs []schemas.ChatMessage
	var injectedIDs []string
	var injectedNames []string
	for _, skillRef := range candidates {
		skill, err := store.GetSkillLean(ctx, skillRef)
		if err != nil || skill == nil {
			skill, err = store.GetSkillByName(ctx, skillRef)
		}
		if err != nil || skill == nil {
			if p.logger != nil {
				p.logger.Warn("prompts plugin: skill not found for ref=%s: %v", skillRef, err)
			}
			continue
		}
		if skill.ID != "" && !slices.Contains(injectedIDs, skill.ID) {
			injectedIDs = append(injectedIDs, skill.ID)
		}
		if skill.Name != "" && !slices.Contains(injectedNames, skill.Name) {
			injectedNames = append(injectedNames, skill.Name)
		}
		body := strings.TrimSpace(skill.SkillMDBody)
		if body == "" {
			continue
		}
		systemMsgs = append(systemMsgs, schemas.ChatMessage{
			Role:    schemas.ChatMessageRoleSystem,
			Content: &schemas.ChatMessageContent{ContentStr: &body},
		})
	}

	if len(injectedIDs) > 0 {
		ctx.SetValue(schemas.GatewayContextKeySelectedSkillID, strings.Join(injectedIDs, ","))
	}
	if len(injectedNames) > 0 {
		ctx.SetValue(schemas.GatewayContextKeySelectedSkillName, strings.Join(injectedNames, ","))
	}

	if len(systemMsgs) == 0 {
		return
	}

	switch {
	case req.ChatRequest != nil:
		mergeChatMessages(&req.ChatRequest.Input, systemMsgs)
	case req.ResponsesRequest != nil:
		mergeResponsesMessages(&req.ResponsesRequest.Input, systemMsgs)
	}
}

// PostLLMHook is a no-op; the plugin does not modify responses.
func (p *Plugin) PostLLMHook(ctx *schemas.GatewayContext, resp *schemas.GatewayResponse, gatewayErr *schemas.GatewayError) (*schemas.GatewayResponse, *schemas.GatewayError, error) {
	return resp, gatewayErr, nil
}

// knownSyntheticChatParamKeys are flat JSON keys that ChatParameters.UnmarshalJSON
// promotes into nested structs. They should not be treated as ExtraParams even though
// they won't appear as top-level keys in a re-marshaled ChatParameters.
var knownSyntheticChatParamKeys = map[string]struct{}{
	"reasoning_effort":     {},
	"reasoning_max_tokens": {},
}

// playgroundOnlyParamKeys are stored in version model_params by the playground UI
// (selected virtual key, selected skill, allowed lists) and must never reach a provider.
var playgroundOnlyParamKeys = map[string]struct{}{
	"api_key_id":                  {},
	"virtual_key_id":              {},
	"skill_id":                    {},
	"prompt_allowed_skills":       {},
	"prompt_allowed_models":       {},
	"prompt_allowed_providers":    {},
	"prompt_allowed_virtual_keys": {},
	"prompt_allowed_api_keys":     {},
	"prompt_extra_virtual_keys":   {},
	"needs_vk":                    {},
	"api_key":                     {},
	"apiKey":                      {},
	"direct_api_key":              {},
	"prompt_allowed_mcp_tools":    {},
	"mcp_include_tools":           {},
	"mcp_include_clients":         {},
	"prompt_id":                   {},
	"prompt_version":              {},
}

// buildMergedParamsMap builds a merged map[string]interface{} where version params
// serve as defaults and request params take priority. reqParamsBytes is the JSON of
// the request's standard params (ExtraParams excluded); reqExtraParams is its ExtraParams map.
func buildMergedParamsMap(versionParams configstoreTables.ModelParams, reqParamsBytes []byte, reqExtraParams map[string]interface{}) (map[string]interface{}, error) {
	merged := make(map[string]interface{}, len(versionParams))
	maps.Copy(merged, versionParams)
	for k := range playgroundOnlyParamKeys {
		delete(merged, k)
	}
	if len(reqParamsBytes) > 0 && string(reqParamsBytes) != "null" {
		var reqMap map[string]interface{}
		if err := schemas.Unmarshal(reqParamsBytes, &reqMap); err != nil {
			return nil, fmt.Errorf("unmarshal request params: %w", err)
		}
		maps.Copy(merged, reqMap)
	}
	maps.Copy(merged, reqExtraParams)
	return merged, nil
}

// applyVersionParamsToChatRequest applies the prompt version's ModelParams to the
// chat request. Version params are defaults; params already set in the request win.
func applyVersionParamsToChatRequest(version *configstoreTables.TablePromptVersion, req *schemas.GatewayChatRequest, logger schemas.Logger) {
	if len(version.ModelParams) == 0 {
		return
	}

	var reqParamsBytes []byte
	var reqExtraParams map[string]interface{}
	if req.Params != nil {
		b, err := schemas.Marshal(req.Params)
		if err != nil {
			logger.Warn("prompts plugin: failed to marshal chat request params: %v", err)
			return
		}
		reqParamsBytes = b
		reqExtraParams = req.Params.ExtraParams
	}

	merged, err := buildMergedParamsMap(version.ModelParams, reqParamsBytes, reqExtraParams)
	if err != nil {
		logger.Warn("prompts plugin: failed to build merged chat params: %v", err)
		return
	}

	mergedJSON, err := schemas.Marshal(merged)
	if err != nil {
		logger.Warn("prompts plugin: failed to marshal merged chat params: %v", err)
		return
	}

	var result schemas.ChatParameters
	if err := schemas.Unmarshal(mergedJSON, &result); err != nil {
		logger.Warn("prompts plugin: failed to unmarshal merged chat params: %v", err)
		return
	}

	// Detect keys from merged that were not recognized as standard ChatParameters fields
	// (i.e. they won't appear in the re-marshaled output) and put them in ExtraParams.
	var recognizedMap map[string]interface{}
	recognizedBytes, err := schemas.Marshal(&result)
	if err != nil {
		logger.Warn("prompts plugin: failed to marshal result chat params: %v", err)
		return
	}
	if err := schemas.Unmarshal(recognizedBytes, &recognizedMap); err != nil {
		logger.Warn("prompts plugin: failed to unmarshal recognized chat params: %v", err)
		return
	}
	for k, v := range merged {
		if _, ok := recognizedMap[k]; ok {
			continue
		}
		if _, synthetic := knownSyntheticChatParamKeys[k]; synthetic {
			continue
		}
		if _, pgOnly := playgroundOnlyParamKeys[k]; pgOnly {
			continue
		}
		if result.ExtraParams == nil {
			result.ExtraParams = make(map[string]interface{})
		}
		if _, alreadySet := result.ExtraParams[k]; !alreadySet {
			result.ExtraParams[k] = v
		}
	}

	// Map max_tokens to MaxCompletionTokens if not set
	if val, ok := merged["max_tokens"]; ok && result.MaxCompletionTokens == nil {
		if ival, ok := schemas.SafeExtractIntPointer(val); ok {
			result.MaxCompletionTokens = ival
		}
	}

	req.Params = &result
}

// applyVersionParamsToResponsesRequest applies the prompt version's ModelParams to the
// responses request. Version params are defaults; params already set in the request win.
func applyVersionParamsToResponsesRequest(version *configstoreTables.TablePromptVersion, req *schemas.GatewayResponsesRequest, logger schemas.Logger) {
	if len(version.ModelParams) == 0 {
		return
	}

	var reqParamsBytes []byte
	var reqExtraParams map[string]interface{}
	if req.Params != nil {
		b, err := schemas.Marshal(req.Params)
		if err != nil {
			logger.Warn("prompts plugin: failed to marshal responses request params: %v", err)
			return
		}
		reqParamsBytes = b
		reqExtraParams = req.Params.ExtraParams
	}

	merged, err := buildMergedParamsMap(version.ModelParams, reqParamsBytes, reqExtraParams)
	if err != nil {
		logger.Warn("prompts plugin: failed to build merged responses params: %v", err)
		return
	}

	mergedJSON, err := schemas.Marshal(merged)
	if err != nil {
		logger.Warn("prompts plugin: failed to marshal merged responses params: %v", err)
		return
	}

	var result schemas.ResponsesParameters
	if err := schemas.Unmarshal(mergedJSON, &result); err != nil {
		logger.Warn("prompts plugin: failed to unmarshal merged responses params: %v", err)
		return
	}

	// Detect unrecognized keys and add them to ExtraParams.
	var recognizedMap map[string]interface{}
	recognizedBytes, err := schemas.Marshal(&result)
	if err != nil {
		logger.Warn("prompts plugin: failed to marshal result responses params: %v", err)
		return
	}
	if err := schemas.Unmarshal(recognizedBytes, &recognizedMap); err != nil {
		logger.Warn("prompts plugin: failed to unmarshal recognized responses params: %v", err)
		return
	}
	for k, v := range merged {
		if _, ok := recognizedMap[k]; ok {
			continue
		}
		if _, pgOnly := playgroundOnlyParamKeys[k]; pgOnly {
			continue
		}
		if result.ExtraParams == nil {
			result.ExtraParams = make(map[string]interface{})
		}
		if _, alreadySet := result.ExtraParams[k]; !alreadySet {
			result.ExtraParams[k] = v
		}
	}

	req.Params = &result
}

// resolveVersion centralises the map-lookup logic shared by setPromptStreamFromVersionForTransport
// and PreLLMHook. It returns the prompt and its resolved version.
//
// If versionNumber > 0, that explicit version is loaded from versionsByPromptAndNumber (from
// x-uf-prompt-version header or a custom PromptResolver such as deployment traffic routing).
// If versionNumber == 0, the prompt's latest version is used (no header / resolver chose latest).
func (p *Plugin) resolveVersion(promptID string, versionNumber int) (
	*configstoreTables.TablePrompt, *configstoreTables.TablePromptVersion, bool,
) {
	p.mu.RLock()
	defer p.mu.RUnlock()

	prompt, ok := p.promptsByID[promptID]
	if !ok || prompt == nil {
		return nil, nil, false
	}
	if versionNumber > 0 {
		byNumber, ok := p.versionsByPromptAndNumber[promptID]
		if !ok {
			return nil, nil, false
		}
		v, found := byNumber[versionNumber]
		if !found || v == nil {
			return nil, nil, false
		}
		return prompt, v, true
	}
	return prompt, prompt.LatestVersion, true
}

// Cleanup releases plugin resources; the prompts plugin has nothing to tear down.
func (p *Plugin) Cleanup() error {
	return nil
}

// parseNumberFromContext parses a decimal integer from a string context value. Missing or
// empty values yield 0 with no error (treated as “no explicit version”).
func parseNumberFromContext(ctx *schemas.GatewayContext, key schemas.GatewayContextKey) (num int, err error) {
	s, ok := ctx.Value(key).(string)
	if !ok {
		return 0, nil
	}
	s = strings.TrimSpace(s)
	if s == "" {
		return 0, nil
	}
	n, err := strconv.ParseInt(s, 10, 64)
	if err != nil {
		return 0, err
	}
	return int(n), nil
}

// chatMessagePopulated reports whether a ChatMessage carries any meaningful content for injection.
func chatMessagePopulated(cm schemas.ChatMessage) bool {
	if strings.TrimSpace(string(cm.Role)) != "" {
		return true
	}
	if cm.Content != nil {
		return true
	}
	if cm.Name != nil && strings.TrimSpace(*cm.Name) != "" {
		return true
	}
	if cm.ChatToolMessage != nil {
		return true
	}
	if cm.ChatAssistantMessage != nil {
		return true
	}
	return false
}

// convertVersionMessagesToChatMessages unmarshals prompt-repo JSON into ChatMessage.
func convertVersionMessagesToChatMessages(data []byte) (schemas.ChatMessage, error) {
	s := strings.TrimSpace(string(data))
	if s == "" || s == "null" {
		return schemas.ChatMessage{}, fmt.Errorf("empty message")
	}
	data = []byte(s)

	var msg struct {
		OriginalType string          `json:"originalType"`
		Payload      json.RawMessage `json:"payload"`
	}
	if err := schemas.Unmarshal(data, &msg); err == nil {
		ps := strings.TrimSpace(string(msg.Payload))
		if ps != "" && ps != "null" {
			if msg.OriginalType == "completion_result" {
				var result struct {
					Choices []struct {
						Message *schemas.ChatMessage `json:"message"`
					} `json:"choices"`
				}
				if err := schemas.Unmarshal([]byte(ps), &result); err == nil &&
					len(result.Choices) > 0 && result.Choices[0].Message != nil {
					if chatMessagePopulated(*result.Choices[0].Message) {
						return *result.Choices[0].Message, nil
					}
				}
			}

			// completion_request / tool_result / legacy envelope: payload is a direct ChatMessage.
			var message schemas.ChatMessage
			if err := schemas.Unmarshal([]byte(ps), &message); err != nil {
				return schemas.ChatMessage{}, fmt.Errorf("decoding prompt message envelope payload: %w", err)
			}
			if chatMessagePopulated(message) {
				return message, nil
			}
		}
	}

	var chatMessage schemas.ChatMessage
	if err := schemas.Unmarshal(data, &chatMessage); err != nil {
		return schemas.ChatMessage{}, err
	}
	return chatMessage, nil
}

// chatMessagesFromVersionMessages decodes each stored row into schemas.ChatMessage, preferring
// Message bytes and falling back to MessageJSON when needed.
func chatMessagesFromVersionMessages(messages []configstoreTables.TablePromptVersionMessage) ([]schemas.ChatMessage, error) {
	out := make([]schemas.ChatMessage, 0, len(messages))
	for i := range messages {
		row := &messages[i]
		data := row.Message
		if len(data) == 0 && row.MessageJSON != "" {
			data = []byte(row.MessageJSON)
		}
		cm, err := convertVersionMessagesToChatMessages(data)
		if err != nil {
			return nil, fmt.Errorf("stored prompt message is not valid chat JSON: %w", err)
		}
		out = append(out, cm)
	}
	return out, nil
}

// mergeChatMessages prepends prefix to the chat input slice (template first, then client messages).
func mergeChatMessages(dest *[]schemas.ChatMessage, prefix []schemas.ChatMessage) {
	if dest == nil || len(prefix) == 0 {
		return
	}
	cur := *dest
	merged := make([]schemas.ChatMessage, 0, len(prefix)+len(cur))
	merged = append(merged, prefix...)
	merged = append(merged, cur...)
	*dest = merged
}

// mergeResponsesMessages converts template chat messages to ResponsesMessage entries and
// prepends them before the client’s Responses input.
func mergeResponsesMessages(dest *[]schemas.ResponsesMessage, template []schemas.ChatMessage) {
	if dest == nil || len(template) == 0 {
		return
	}
	var prefix []schemas.ResponsesMessage
	for i := range template {
		prefix = append(prefix, template[i].ToResponsesMessages()...)
	}
	cur := *dest
	merged := make([]schemas.ResponsesMessage, 0, len(prefix)+len(cur))
	merged = append(merged, prefix...)
	merged = append(merged, cur...)
	*dest = merged
}
