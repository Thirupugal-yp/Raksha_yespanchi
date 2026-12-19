package handlers

import (
	"context"
	"encoding/json"
	"fmt"
	"slices"
	"strings"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
)

const assignedSettingsCommitMessage = "Assigned prompt settings"

// assignSavedPromptSettings publishes an admin session's Virtual Key, provider, and model
// onto the prompt. Members load that committed configuration, so the assigned user sees it
// and can run with it. Prompt text already committed stays in place.
func (h *PromptsHandler) assignSavedPromptSettings(ctx *fasthttp.RequestCtx, session *tables.TablePromptSession) error {
	if h == nil || session == nil {
		return nil
	}
	_, role := h.promptCallerIdentity(ctx)
	if !isWorkspaceAdminRole(role) {
		return nil
	}

	prompt, err := h.store.GetPromptByID(ctx, session.PromptID)
	if err != nil || prompt == nil {
		return fmt.Errorf("load prompt for settings assignment: %w", err)
	}

	params := cloneModelParams(session.ModelParams)
	if params == nil {
		params = tables.ModelParams{}
	}
	if err := h.ensurePromptExtraVirtualKeys(ctx, prompt, params); err != nil {
		return err
	}

	provider := strings.TrimSpace(session.Provider)
	model := strings.TrimSpace(session.Model)
	if prompt.LatestVersion != nil && assignedPromptSettingsMatch(prompt.LatestVersion, provider, model, params) {
		return nil
	}

	baseline := tables.ModelParams{}
	if prompt.LatestVersion != nil {
		baseline = prompt.LatestVersion.ModelParams
	}
	normalized, err := normalizePromptModelParams(ctx, h.store, "", true, params, baseline)
	if err != nil {
		return err
	}

	messages := assignedSettingsMessages(prompt.LatestVersion, session)
	version := &tables.TablePromptVersion{
		PromptID:      session.PromptID,
		CommitMessage: assignedSettingsCommitMessage,
		ModelParams:   normalized,
		Provider:      provider,
		Model:         model,
		Messages:      messages,
	}
	if prompt.LatestVersion != nil {
		version.Variables = prompt.LatestVersion.Variables
	}

	if err := h.store.CreatePromptVersion(ctx, version); err != nil {
		return fmt.Errorf("publish assigned prompt settings: %w", err)
	}
	h.reloadCache(ctx)
	return nil
}

func assignedSettingsMessages(latest *tables.TablePromptVersion, session *tables.TablePromptSession) []tables.TablePromptVersionMessage {
	var messages []tables.TablePromptVersionMessage
	if latest != nil {
		for _, msg := range latest.Messages {
			raw := msg.Message
			if len(raw) == 0 && msg.MessageJSON != "" {
				raw = tables.PromptMessage(msg.MessageJSON)
			}
			if len(raw) == 0 {
				continue
			}
			messages = append(messages, tables.TablePromptVersionMessage{
				PromptID: latest.PromptID,
				Message:  raw,
			})
		}
	}
	if len(messages) == 0 && session != nil {
		for _, msg := range session.Messages {
			raw := msg.Message
			if len(raw) == 0 && msg.MessageJSON != "" {
				raw = tables.PromptMessage(msg.MessageJSON)
			}
			if len(raw) == 0 {
				continue
			}
			messages = append(messages, tables.TablePromptVersionMessage{
				PromptID: session.PromptID,
				Message:  raw,
			})
		}
	}
	if len(messages) == 0 {
		promptID := ""
		if session != nil {
			promptID = session.PromptID
		}
		messages = append(messages, tables.TablePromptVersionMessage{
			PromptID: promptID,
			Message:  tables.PromptMessage(`{"role":"system","content":""}`),
		})
	}
	return messages
}

func assignedPromptSettingsMatch(version *tables.TablePromptVersion, provider, model string, params tables.ModelParams) bool {
	if version == nil {
		return false
	}
	if strings.TrimSpace(version.Provider) != provider || strings.TrimSpace(version.Model) != model {
		return false
	}
	return samePromptSetting(version.ModelParams, params, "virtual_key_id") &&
		samePromptSetting(version.ModelParams, params, "prompt_allowed_providers") &&
		samePromptSetting(version.ModelParams, params, "prompt_allowed_models") &&
		samePromptSetting(version.ModelParams, params, "prompt_allowed_virtual_keys") &&
		samePromptSetting(version.ModelParams, params, promptExtraVirtualKeysParam)
}

func samePromptSetting(left, right tables.ModelParams, key string) bool {
	return settingsFingerprint(left, key) == settingsFingerprint(right, key)
}

func settingsFingerprint(params tables.ModelParams, key string) string {
	if params == nil {
		return ""
	}
	raw, ok := params[key]
	if !ok || raw == nil {
		return ""
	}
	if key == "virtual_key_id" {
		value, _ := raw.(string)
		value = strings.TrimSpace(value)
		if isVKSentinel(value) {
			return ""
		}
		return value
	}
	list := toStringList(raw)
	slices.Sort(list)
	encoded, err := json.Marshal(list)
	if err != nil {
		return ""
	}
	return string(encoded)
}

// ensurePromptExtraVirtualKeys grants a saved key on the prompt when an assigned user
// does not already inherit it. Without that grant the user login cannot see or use the key.
func (h *PromptsHandler) ensurePromptExtraVirtualKeys(ctx context.Context, prompt *tables.TablePrompt, params tables.ModelParams) error {
	selected := selectedPromptVirtualKeyIDs(params)
	if len(selected) == 0 {
		return nil
	}

	audience, err := h.promptSettingsAudience(ctx, prompt)
	if err != nil {
		return err
	}

	extra := toStringList(params[promptExtraVirtualKeysParam])
	for _, vkID := range selected {
		if slices.Contains(extra, vkID) {
			continue
		}
		if len(audience) == 0 || !h.audienceInheritsVirtualKey(ctx, audience, vkID) {
			extra = append(extra, vkID)
		}
	}
	if len(extra) == 0 {
		delete(params, promptExtraVirtualKeysParam)
		return nil
	}
	slices.Sort(extra)
	stored := make([]any, 0, len(extra))
	for _, id := range extra {
		stored = append(stored, id)
	}
	params[promptExtraVirtualKeysParam] = stored
	return nil
}

func selectedPromptVirtualKeyIDs(params tables.ModelParams) []string {
	if params == nil {
		return nil
	}
	ids := toStringList(params["prompt_allowed_virtual_keys"])
	if selected, _ := params["virtual_key_id"].(string); selected != "" && !isVKSentinel(selected) {
		ids = append(ids, strings.TrimSpace(selected))
	}
	out := make([]string, 0, len(ids))
	for _, id := range ids {
		id = strings.TrimSpace(id)
		if id == "" || id == "*" || slices.Contains(out, id) {
			continue
		}
		out = append(out, id)
	}
	return out
}

func (h *PromptsHandler) promptSettingsAudience(ctx context.Context, prompt *tables.TablePrompt) ([]string, error) {
	if prompt == nil {
		return nil, nil
	}
	seen := map[string]bool{}
	var audience []string
	add := func(id string) {
		id = strings.TrimSpace(id)
		if id == "" || seen[id] {
			return
		}
		seen[id] = true
		audience = append(audience, id)
	}
	if prompt.OwnerUserID != nil {
		add(*prompt.OwnerUserID)
	}
	if h.store != nil && h.store.DB() != nil {
		users, err := promptAudienceUserIDs(ctx, h.store.DB(), splitNonEmpty(prompt.UserIDs, ","), splitNonEmpty(prompt.TeamIDs, ","), splitNonEmpty(prompt.CustomerIDs, ","))
		if err != nil {
			return nil, err
		}
		for id := range users {
			add(id)
		}
		return audience, nil
	}
	for _, id := range splitNonEmpty(prompt.UserIDs, ",") {
		add(id)
	}
	return audience, nil
}

func (h *PromptsHandler) audienceInheritsVirtualKey(ctx context.Context, audience []string, vkID string) bool {
	if len(audience) == 0 {
		return false
	}
	for _, userID := range audience {
		reach, err := ResolveAllowedVirtualKeySourcesForUser(ctx, h.store, userID)
		if err != nil {
			return false
		}
		if _, ok := reach[vkID]; !ok {
			return false
		}
	}
	return true
}
