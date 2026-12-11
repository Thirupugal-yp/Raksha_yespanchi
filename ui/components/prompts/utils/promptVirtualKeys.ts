import type { AssignableVirtualKey } from "@/lib/store/apis/promptsApi";
import type { VirtualKey } from "@/lib/types/governance";

/**
 * Prompt Repository is Virtual-Key-only and never holds a VK secret in the browser.
 * A "selection" is the VK **id**; the gateway resolves it to the real key server-side
 * (x-uf-vk-id header).
 */
export const VK_AUTO = "__auto__";
export const VK_NONE = "__none__";

/** True for a real VK id selection (not empty / auto / none / a legacy raw secret). */
export function isVkSelection(value: string | null | undefined): value is string {
	const v = (value ?? "").trim();
	if (!v || v === VK_AUTO || v === VK_NONE) return false;
	return !v.toLowerCase().startsWith("sk-uf-");
}

/** Header the gateway uses to bind the chosen key. Never the secret. */
export function vkIdHeader(vkId: string | null | undefined): Record<string, string> {
	return isVkSelection(vkId) ? { "x-uf-vk-id": vkId.trim() } : {};
}

/**
 * Adapts the secret-free assignable-virtual-keys payload to the VirtualKey shape the
 * Prompt Repository components already consume. `value` is always empty.
 */
export function toPromptVirtualKey(key: AssignableVirtualKey): VirtualKey {
	return {
		id: key.id,
		name: key.name,
		value: "",
		description: key.description,
		is_active: true,
		expires_at: key.expires_at ?? null,
		created_at: "",
		updated_at: "",
		provider_configs: key.providers.map((p) => ({
			provider: p.provider,
			weight: null,
			allowed_models: p.allowed_models ?? [],
			blacklisted_models: p.blacklisted_models ?? [],
			allow_all_keys: true,
		})),
		mcp_configs: key.mcp.map((m) => ({
			tools_to_execute: m.tools,
			mcp_client: {
				id: 0,
				name: m.client_name,
				connection_type: "",
				tools_to_execute: m.tools,
				created_at: "",
				updated_at: "",
			},
		})),
		budgets: key.budgets.map((b, index) => ({
			id: `${key.id}-budget-${index}`,
			max_limit: b.max_limit,
			current_usage: b.current_usage,
			reset_duration: b.reset_duration,
			last_reset: "",
		})),
	};
}
