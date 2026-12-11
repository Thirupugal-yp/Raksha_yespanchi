package handlers

import (
	"context"
	"errors"
	"slices"
	"sort"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/valyala/fasthttp"
)

// headerVirtualKeyID carries the ID (never the secret) of the Virtual Key the Prompt Repository
// UI selected. The gateway resolves it to the real key server-side, so the browser never holds
// a VK secret.
const headerVirtualKeyID = "x-uf-vk-id"

const errDirectAPIKeyRemoved = "Direct provider API keys are not available in Prompt Repository. Select a Virtual Key."

// memberVKAllowedForPrompt reports whether a key may be used by a member for the given prompt
// version. reach holds the keys the member inherits (user / team / BU / customer). Keys an admin
// granted to the prompt (prompt_extra_virtual_keys) are usable even when the member does not
// inherit them, and are exempt from the prompt's own restrict list because that list is what the
// admin explicitly widened.
func memberVKAllowedForPrompt(version *tables.TablePromptVersion, vk *tables.TableVirtualKey, reach map[string]string) bool {
	if vk == nil {
		return false
	}
	isExtra := version != nil && slices.Contains(promptExtraVirtualKeysForVersion(version), vk.ID)
	if _, inherited := reach[vk.ID]; !inherited && !isExtra {
		return false
	}
	if isExtra {
		return true
	}
	if scope, configured := promptVirtualKeyScopeForVersion(version); configured {
		return virtualKeyMatchesPromptScope(scope, vk)
	}
	return true
}

// bindAdminVirtualKeyID injects the key chosen by id for an admin. Admins may use any active key.
func (m *AuthMiddleware) bindAdminVirtualKeyID(ctx *fasthttp.RequestCtx, vkID string) string {
	if vkID == "" {
		return ""
	}
	vk, err := m.store.GetVirtualKey(context.Background(), vkID)
	if err != nil || vk == nil || !vk.IsActiveValue() || vk.IsExpiredAt(time.Now().UTC()) {
		return "The selected Virtual Key is unavailable."
	}
	val := strings.TrimSpace(vk.Value.GetValue())
	if val == "" {
		return "The selected Virtual Key is unavailable."
	}
	setBoundVirtualKey(ctx, val)
	return ""
}

func setBoundVirtualKey(ctx *fasthttp.RequestCtx, value string) {
	ctx.Request.Header.Del("x-uf-vk")
	ctx.Request.Header.Del("x-api-key")
	ctx.Request.Header.Set("Authorization", "Bearer "+value)
}

// bindMemberVirtualKey resolves which Virtual Key a non-admin session may use for this request
// and injects it. vkID is the (already read) x-uf-vk-id header. Returns a user-facing error to
// block the request.
func (m *AuthMiddleware) bindMemberVirtualKey(ctx *fasthttp.RequestCtx, dbUser *tables.TableUser, vkID string) string {
	reach, err := ResolveAllowedVirtualKeySourcesForUser(context.Background(), m.store, dbUser.ID)
	if err != nil {
		return "Failed to resolve assigned Virtual Key. Contact your admin."
	}
	existingVK := governance.ParseVirtualKeyFromFastHTTPRequest(ctx)
	payload, payloadInvalid := parseOptionalJSONBody(ctx)
	targetPrompt, targetVersion, targetErr := resolveInferencePromptTarget(ctx, m.store, payload)
	if payloadInvalid && targetPrompt != nil {
		return "Invalid prompt request."
	}

	var version *tables.TablePromptVersion
	promptScoped := false
	if targetErr == "" && targetPrompt != nil {
		version = targetVersion
		_, promptScoped = promptVirtualKeyScopeForVersion(version)
		// Admin-granted extras only apply to members who can open the prompt.
		if extras := promptExtraVirtualKeysForVersion(version); len(extras) > 0 &&
			userCanAccessPrompt(context.Background(), m.store, dbUser, targetPrompt) {
			for _, id := range extras {
				if _, ok := reach[id]; !ok {
					reach[id] = VKReachPromptGrant
				}
			}
		}
	}

	now := time.Now().UTC()
	assignedKeys := 0
	var usable []*tables.TableVirtualKey
	allowedValues := make(map[string]struct{}, len(reach))
	for id := range reach {
		vk, gerr := m.store.GetVirtualKey(context.Background(), id)
		if errors.Is(gerr, configstore.ErrNotFound) {
			continue
		}
		assignedKeys++
		if gerr != nil || vk == nil || !vk.IsActiveValue() || vk.IsExpiredAt(now) {
			continue
		}
		val := strings.TrimSpace(vk.Value.GetValue())
		if val == "" || !strings.HasPrefix(strings.ToLower(val), governance.VirtualKeyPrefix) {
			continue
		}
		if !memberVKAllowedForPrompt(version, vk, reach) {
			continue
		}
		allowedValues[val] = struct{}{}
		usable = append(usable, vk)
	}
	// Map iteration order is random; order oldest first so the default key (and therefore the
	// VK -> Team -> Customer budget chain it is charged to) is deterministic per member.
	sort.Slice(usable, func(i, j int) bool {
		if !usable[i].CreatedAt.Equal(usable[j].CreatedAt) {
			return usable[i].CreatedAt.Before(usable[j].CreatedAt)
		}
		return usable[i].ID < usable[j].ID
	})

	// Explicit selection by ID: must be one of the member's usable keys. Never fall back silently,
	// otherwise a stale selection would charge a different budget than the user chose.
	if vkID != "" {
		for _, vk := range usable {
			if vk.ID == vkID {
				setBoundVirtualKey(ctx, strings.TrimSpace(vk.Value.GetValue()))
				return ""
			}
		}
		return "The selected Virtual Key is not available for your account or this prompt."
	}

	if assignedKeys == 0 {
		// Prompt Repository is VK-only: no key means no inference. Drop client-supplied keys.
		ctx.Request.Header.Del("Authorization")
		ctx.Request.Header.Del("x-uf-vk")
		ctx.Request.Header.Del("x-api-key")
		return "No Virtual Key is assigned to your account. Contact your admin."
	}
	if len(usable) == 0 {
		if promptScoped {
			return "No assigned Virtual Key is available for this prompt."
		}
		return "Assigned Virtual Key is inactive or invalid. Contact your admin."
	}

	if existingVK != nil && *existingVK != "" {
		if _, ok := allowedValues[*existingVK]; ok {
			return ""
		}
		// Non-admin tried a foreign VK value: replace it with their assigned key.
	}
	// Auto / no VK header: force the assigned Virtual Key so the budget ticks on the right meter.
	setBoundVirtualKey(ctx, strings.TrimSpace(usable[0].Value.GetValue()))
	return ""
}
