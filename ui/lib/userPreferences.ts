import { getApiBaseUrl } from "@/lib/utils/port";

/**
 * Per-user UI preferences (language, timezone, table columns, sidebar state, ...).
 *
 * The server database (table `user_preferences`, API `/api/session/preferences`) is the source
 * of truth so settings follow the user across browsers and devices. localStorage stays as a fast
 * local cache: the workspace route hydrates it from the server before first render, and every
 * later write to a synced key is mirrored to the server in the background.
 */

const SYNCED_KEY_PREFIXES = [
	"gateway.", // gateway.timezone, gateway.logs.cols, gateway.mcp_logs.cols
	"gateway_language",
	"logs-filter-",
	"mcp-",
	"browser-ai-",
	"browserAi.",
	"sidebar_width",
	"unifai_prompt_sidebar_",
	"unifai_prompt_settings_",
];

const PREF_ENDPOINT = "/session/preferences";
const FLUSH_DELAY_MS = 600;

export function isSyncedPreferenceKey(key: string): boolean {
	return SYNCED_KEY_PREFIXES.some((p) => key.startsWith(p));
}

function endpoint(): string {
	return `${getApiBaseUrl()}${PREF_ENDPOINT}`;
}

const pendingSet = new Map<string, string>();
const pendingDelete = new Set<string>();
let flushTimer: ReturnType<typeof setTimeout> | null = null;
let applyingServerValues = false;
let installed = false;

async function flush(): Promise<void> {
	flushTimer = null;
	if (pendingSet.size === 0 && pendingDelete.size === 0) return;
	const preferences = Object.fromEntries(pendingSet);
	const del = [...pendingDelete];
	pendingSet.clear();
	pendingDelete.clear();
	try {
		const res = await fetch(endpoint(), {
			method: "PUT",
			credentials: "include",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({ preferences, delete: del }),
			keepalive: true,
		});
		if (!res.ok && res.status !== 401 && res.status !== 403) {
			// Re-queue on transient server errors; auth errors (e.g. auth disabled) are ignored.
			for (const [k, v] of Object.entries(preferences)) if (!pendingDelete.has(k)) pendingSet.set(k, v);
			for (const k of del) if (!pendingSet.has(k)) pendingDelete.add(k);
		}
	} catch {
		// Offline: values are still in localStorage and are re-pushed on the next hydrate.
	}
}

function schedule(): void {
	if (flushTimer) clearTimeout(flushTimer);
	flushTimer = setTimeout(() => void flush(), FLUSH_DELAY_MS);
}

/** Mirrors writes to synced localStorage keys to the server. Safe to call more than once. */
export function installPreferenceSync(): void {
	if (installed || typeof window === "undefined" || typeof Storage === "undefined") return;
	installed = true;
	const origSet = Storage.prototype.setItem;
	const origRemove = Storage.prototype.removeItem;
	Storage.prototype.setItem = function (key: string, value: string) {
		origSet.call(this, key, value);
		if (this === window.localStorage && !applyingServerValues && isSyncedPreferenceKey(key)) {
			pendingDelete.delete(key);
			pendingSet.set(key, String(value));
			schedule();
		}
	};
	Storage.prototype.removeItem = function (key: string) {
		origRemove.call(this, key);
		if (this === window.localStorage && !applyingServerValues && isSyncedPreferenceKey(key)) {
			pendingSet.delete(key);
			pendingDelete.add(key);
			schedule();
		}
	};
	window.addEventListener("pagehide", () => {
		if (pendingSet.size || pendingDelete.size) void flush();
	});
}

let hydratePromise: Promise<void> | null = null;

/**
 * Loads the signed-in user's preferences from the server into localStorage. Local-only synced
 * keys (set before this feature existed) are pushed up so nothing is lost. Never throws.
 */
export function hydratePreferencesFromServer(): Promise<void> {
	if (typeof window === "undefined") return Promise.resolve();
	installPreferenceSync();
	if (hydratePromise) return hydratePromise;
	hydratePromise = (async () => {
		try {
			const res = await fetch(endpoint(), { credentials: "include" });
			if (!res.ok) return;
			const body = (await res.json()) as { preferences?: Record<string, string> };
			const server = body.preferences ?? {};
			applyingServerValues = true;
			try {
				for (const [k, v] of Object.entries(server)) {
					if (isSyncedPreferenceKey(k) && window.localStorage.getItem(k) !== v) {
						window.localStorage.setItem(k, v);
					}
				}
			} finally {
				applyingServerValues = false;
			}
			// One-time migration of pre-existing local settings to the server.
			for (let i = 0; i < window.localStorage.length; i++) {
				const k = window.localStorage.key(i);
				if (k && isSyncedPreferenceKey(k) && !(k in server)) {
					const v = window.localStorage.getItem(k);
					if (v !== null) pendingSet.set(k, v);
				}
			}
			if (pendingSet.size) schedule();
		} catch {
			// Server unreachable: keep working from the local cache.
		}
	})();
	return hydratePromise;
}
