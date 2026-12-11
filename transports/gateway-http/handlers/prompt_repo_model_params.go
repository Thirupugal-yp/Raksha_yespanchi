package handlers

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/valyala/fasthttp"
)

const (
	maxPromptModelParamsBytes = 256 * 1024
	maxPromptScopeListLen     = 500
)

// legacyDirectKeyParams are the saved fields of the removed "direct provider API key" mode.
// They are dropped on every save so old clients cannot re-introduce them.
var legacyDirectKeyParams = []string{"api_key_id", "prompt_allowed_api_keys", "api_key", "apiKey", "direct_api_key"}

// promptVKListParams hold Virtual Key references. They store IDs, never secrets.
var promptVKListParams = []string{"prompt_allowed_virtual_keys", promptExtraVirtualKeysParam}

// promptParamsError is a client error (HTTP 400) raised while normalising saved prompt config.
type promptParamsError struct{ msg string }

func (e *promptParamsError) Error() string { return e.msg }

func isVKSentinel(v string) bool { return v == "" || v == "__auto__" || v == "__none__" }

func cloneModelParams(in tables.ModelParams) tables.ModelParams {
	out := make(tables.ModelParams, len(in))
	for k, v := range in {
		out[k] = v
	}
	return out
}

// toStringList returns a trimmed, de-duplicated list from a JSON-decoded value.
func toStringList(raw any) []string {
	tmp := tables.ModelParams{"v": raw}
	list, _ := promptScopeStringList(tmp, "v")
	seen := make(map[string]struct{}, len(list))
	out := make([]string, 0, len(list))
	for _, item := range list {
		if _, dup := seen[item]; dup {
			continue
		}
		seen[item] = struct{}{}
		out = append(out, item)
	}
	return out
}

// vkRefToID turns a raw VK secret into its ID. IDs and wildcards pass through unchanged.
// ok=false means a secret that no longer resolves and must be dropped.
func vkRefToID(ctx context.Context, store configstore.ConfigStore, ref string) (string, bool) {
	ref = strings.TrimSpace(ref)
	if ref == "" {
		return "", false
	}
	if !strings.HasPrefix(strings.ToLower(ref), governance.VirtualKeyPrefix) {
		return ref, true
	}
	vk, err := store.GetVirtualKeyByValue(ctx, ref)
	if err != nil || vk == nil {
		return "", false
	}
	return vk.ID, true
}

// normalizePromptModelParams is the single save-time gate for prompt version / session config.
//
//   - removes direct provider API key fields (Prompt Repository is VK-only);
//   - stores Virtual Keys as IDs only (raw secrets are converted, never persisted);
//   - the selected key must be reachable by the caller (admins: any key that exists);
//   - prompt_extra_virtual_keys is admin-controlled: members cannot add or change it;
//   - caps payload size and list length.
//
// baseline is the params already stored for the object being edited; it is the source of truth
// for the extra grants when the caller is not an admin.
func normalizePromptModelParams(ctx context.Context, store configstore.ConfigStore, callerID string, isAdmin bool, in, baseline tables.ModelParams) (tables.ModelParams, error) {
	if in == nil {
		return nil, nil
	}
	if raw, err := json.Marshal(in); err == nil && len(raw) > maxPromptModelParamsBytes {
		return nil, &promptParamsError{"model_params is too large"}
	}
	out := cloneModelParams(in)
	for _, k := range legacyDirectKeyParams {
		delete(out, k)
	}

	// Scope lists: IDs only, bounded.
	for _, key := range promptVKListParams {
		raw, present := out[key]
		if !present {
			continue
		}
		list := toStringList(raw)
		if len(list) > maxPromptScopeListLen {
			return nil, &promptParamsError{fmt.Sprintf("%s has too many entries", key)}
		}
		ids := make([]any, 0, len(list))
		for _, ref := range list {
			if id, ok := vkRefToID(ctx, store, ref); ok && !slices.Contains(ids, any(id)) {
				ids = append(ids, id)
			}
		}
		out[key] = ids
	}

	// Extra grants: admin only. Everyone else keeps what is already stored.
	extraBaseline := toStringList(baseline[promptExtraVirtualKeysParam])
	if isAdmin {
		if _, present := out[promptExtraVirtualKeysParam]; present {
			valid := make([]any, 0)
			for _, id := range toStringList(out[promptExtraVirtualKeysParam]) {
				if id == "*" {
					return nil, &promptParamsError{"extra Virtual Key grants must name specific keys"}
				}
				if vk, err := store.GetVirtualKey(ctx, id); err == nil && vk != nil {
					valid = append(valid, id)
				}
			}
			out[promptExtraVirtualKeysParam] = valid
		}
	} else {
		if len(extraBaseline) == 0 {
			delete(out, promptExtraVirtualKeysParam)
		} else {
			keep := make([]any, 0, len(extraBaseline))
			for _, id := range extraBaseline {
				keep = append(keep, id)
			}
			out[promptExtraVirtualKeysParam] = keep
		}
	}

	// The selected key.
	if raw, present := out["virtual_key_id"]; present {
		sel, _ := raw.(string)
		sel = strings.TrimSpace(sel)
		if isVKSentinel(sel) {
			out["virtual_key_id"] = sel
		} else {
			id, ok := vkRefToID(ctx, store, sel)
			if !ok {
				return nil, &promptParamsError{"The selected Virtual Key no longer exists."}
			}
			baselineSel, _ := baseline["virtual_key_id"].(string)
			unchanged := false
			if bid, bok := vkRefToID(ctx, store, strings.TrimSpace(baselineSel)); bok && bid == id {
				unchanged = true // carried over from the stored config: runtime re-checks reach per request
			}
			if isAdmin {
				if vk, err := store.GetVirtualKey(ctx, id); err != nil || vk == nil {
					return nil, &promptParamsError{"The selected Virtual Key no longer exists."}
				}
			} else if !unchanged {
				reach, err := ResolveAllowedVirtualKeySourcesForUser(ctx, store, callerID)
				if err != nil {
					return nil, fmt.Errorf("resolve virtual keys: %w", err)
				}
				_, inherited := reach[id]
				if !inherited && !slices.Contains(extraBaseline, id) {
					return nil, &promptParamsError{"The selected Virtual Key is not available for your account."}
				}
			}
			out["virtual_key_id"] = id
		}
	}
	return out, nil
}

// normalizeParamsOrFail runs normalizePromptModelParams for the current caller and writes the
// HTTP error itself. ok=false means the response has been sent.
func (h *PromptsHandler) normalizeParamsOrFail(ctx *fasthttp.RequestCtx, in, baseline tables.ModelParams) (tables.ModelParams, bool) {
	callerID, role := h.promptCallerIdentity(ctx)
	out, err := normalizePromptModelParams(ctx, h.store, callerID, isWorkspaceAdminRole(role), in, baseline)
	if err != nil {
		var perr *promptParamsError
		if errors.As(err, &perr) {
			SendError(ctx, fasthttp.StatusBadRequest, perr.msg)
		} else {
			logger.Error("failed to normalise prompt model params: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, "Failed to validate prompt configuration")
		}
		return nil, false
	}
	return out, true
}
