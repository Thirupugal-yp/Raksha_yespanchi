export function capitalize(name: string) {
	return name.charAt(0).toUpperCase() + name.slice(1);
}

// Cleans raw input into a valid numeric string:
// - Single non-alphabetic separator between digits (commas, spaces, underscores) → stripped
// - Alphabetic characters → stop processing
// - 2+ consecutive non-digit characters → stop processing
// - First decimal point preserved, subsequent dots stripped
export function cleanNumericInput(raw: string): string {
	raw = raw.trim();
	let result = "";
	let hasDecimal = false;
	let i = 0;
	while (i < raw.length) {
		const ch = raw[i];
		if (/\d/.test(ch)) {
			result += ch;
			i++;
		} else if (ch === "." && !hasDecimal) {
			result += ch;
			hasDecimal = true;
			i++;
		} else if (/[a-zA-Z]/.test(ch)) {
			break;
		} else {
			// Non-alphabetic, non-digit character (comma, space, extra dot, etc.)
			// Accept only if it's a single separator followed by a digit
			if (i + 1 < raw.length && /\d/.test(raw[i + 1])) {
				i++; // skip the separator
			} else {
				break;
			}
		}
	}
	return result;
}

export function formatBytes(bytes: number): string {
	if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
	const k = 1024;
	const sizes = ["B", "KB", "MB", "GB", "TB"];
	const i = Math.min(Math.floor(Math.log(bytes) / Math.log(k)), sizes.length - 1);
	return `${(bytes / Math.pow(k, i)).toFixed(1)} ${sizes[i]}`;
}

/** First path segment after `/v1/` that means a pasted full API endpoint, not a mount like `/v1/openai`. */
const OPENAI_COMPAT_API_RESOURCES = new Set([
	"models",
	"chat",
	"completions",
	"embeddings",
	"responses",
	"messages",
	"audio",
	"images",
	"files",
	"batches",
	"moderations",
	"rerank",
	"ocr",
	"videos",
	"containers",
	"fine-tuning",
	"fine_tuning",
	"assistants",
	"threads",
	"vector_stores",
	"vector-stores",
	"realtime",
]);

/**
 * Clean paste noise before normalize/validate: trim, strip wrapping quotes/backticks,
 * prepend https:// when scheme is missing (e.g. llm.chutes.ai/v1).
 */
export function prepareProviderBaseURL(raw: string): string {
	let s = raw.trim().replace(/^['"`]+|['"`]+$/g, "").trim();
	if (!s) return s;
	if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(s)) {
		s = `https://${s}`;
	}
	return s;
}

/**
 * Host root for providers that append `/v1/...` paths themselves.
 * Accepts host-only, trailing `/v1`, full endpoint pastes, scheme-less hosts, and quotes
 * so every method connects without `/v1/v1/...` errors.
 * Keeps `/v1beta`, `/v2`, `/v4`, and mounts like `/v1/openai`.
 */
export function normalizeOpenAICompatibleBaseURL(baseURL: string): string {
	const trimmed = prepareProviderBaseURL(baseURL).replace(/\/+$/, "");
	if (!trimmed) return trimmed;

	try {
		const u = new URL(trimmed);
		let path = u.pathname.replace(/\/+$/, "") || "";
		const lower = path.toLowerCase();
		if (lower === "/v1beta" || lower.endsWith("/v1beta")) {
			u.pathname = path;
			u.search = "";
			u.hash = "";
			return u.toString().replace(/\/+$/, "");
		}
		const v1Idx = lower.lastIndexOf("/v1/");
		if (v1Idx >= 0) {
			const first = lower.slice(v1Idx + "/v1/".length).split("/")[0] || "";
			if (OPENAI_COMPAT_API_RESOURCES.has(first)) {
				path = path.slice(0, v1Idx);
			}
		}
		const after = path.replace(/\/+$/, "");
		if (after.toLowerCase() === "/v1" || after.toLowerCase().endsWith("/v1")) {
			path = after.slice(0, -"/v1".length).replace(/\/+$/, "");
		} else {
			path = after;
		}
		u.pathname = path || "";
		u.search = "";
		u.hash = "";
		return u.toString().replace(/\/+$/, "");
	} catch {
		let url = trimmed;
		const lower = url.toLowerCase();
		const v1Idx = lower.lastIndexOf("/v1/");
		if (v1Idx >= 0) {
			const first = lower.slice(v1Idx + "/v1/".length).split("/")[0] || "";
			if (OPENAI_COMPAT_API_RESOURCES.has(first)) {
				url = url.slice(0, v1Idx).replace(/\/+$/, "");
			}
		}
		if (/\/v1$/i.test(url)) {
			url = url.slice(0, -"/v1".length).replace(/\/+$/, "");
		}
		return url;
	}
}

/** API version path segment: v1, v2, v4, v1beta, v1alpha, v1beta1, ... */
function isVersionSegment(seg: string): boolean {
	return /^v\d+((alpha|beta)\d*)?$/i.test(seg);
}

function pathSegments(url: URL): string[] {
	return url.pathname.split("/").filter(Boolean);
}

/** True when the Base URL path already carries its own API version (e.g. `/api/paas/v4`, `/v1beta/openai`). */
export function baseURLHasVersionSegment(baseURL: string): boolean {
	try {
		return pathSegments(new URL(prepareProviderBaseURL(baseURL))).some(isVersionSegment);
	} catch {
		return false;
	}
}

/**
 * Gemini: strips full endpoint pastes (`/models/...:generateContent`) and the OpenAI-compat
 * `/openai` mount, and appends `/v1beta` when the URL has no version (host-only paste).
 */
export function normalizeGeminiBaseURL(baseURL: string): string {
	const prepared = prepareProviderBaseURL(baseURL);
	if (!prepared) return prepared;
	try {
		const u = new URL(prepared);
		let segs = pathSegments(u);
		const modelsIdx = segs.findIndex((s) => s.toLowerCase() === "models");
		if (modelsIdx >= 0) segs = segs.slice(0, modelsIdx);
		if (segs.length > 0 && segs[segs.length - 1].toLowerCase() === "openai") segs = segs.slice(0, -1);
		if (!segs.some(isVersionSegment)) segs.push("v1beta");
		u.pathname = `/${segs.join("/")}`;
		u.search = "";
		u.hash = "";
		return u.toString().replace(/\/+$/, "");
	} catch {
		return prepared.replace(/\/+$/, "");
	}
}

const COHERE_API_RESOURCES = new Set([
	"chat",
	"embed",
	"rerank",
	"models",
	"classify",
	"tokenize",
	"detokenize",
	"datasets",
	"embed-jobs",
	"connectors",
	"generate",
	"summarize",
	"check-api-key",
]);

/** Cohere: strips `/v1` / `/v2` and full endpoint pastes (`/v2/chat`); the provider appends them itself. */
export function normalizeCohereBaseURL(baseURL: string): string {
	const prepared = prepareProviderBaseURL(baseURL);
	if (!prepared) return prepared;
	try {
		const u = new URL(prepared);
		const segs = pathSegments(u);
		for (let i = segs.length - 1; i >= 0; i--) {
			const lower = segs[i].toLowerCase();
			if (lower !== "v1" && lower !== "v2") continue;
			if (i === segs.length - 1 || COHERE_API_RESOURCES.has((segs[i + 1] || "").toLowerCase())) {
				segs.length = i;
				break;
			}
		}
		u.pathname = segs.length ? `/${segs.join("/")}` : "";
		u.search = "";
		u.hash = "";
		return u.toString().replace(/\/+$/, "");
	} catch {
		return prepared.replace(/\/+$/, "");
	}
}

/**
 * Resolve the stored Base URL for a custom provider base format.
 * Mirrors the gateway's server-side normalization so "Connects as" matches what is stored:
 * - Gemini: appends `/v1beta` when missing, strips endpoint pastes and `/openai`.
 * - Cohere: strips `/v1` and `/v2`.
 * - Bedrock: host kept as-is (runtime endpoint, trailing slash trimmed).
 * - OpenAI-compat family (OpenAI, Anthropic, Replicate, Fireworks, Hugging Face): strips trailing `/v1`.
 */
export function resolveProviderBaseURL(raw: string, baseFormat?: string): string {
	const prepared = prepareProviderBaseURL(raw);
	if (!prepared) return prepared;
	if (baseFormat === "gemini") return normalizeGeminiBaseURL(prepared);
	if (baseFormat === "cohere") return normalizeCohereBaseURL(prepared);
	if (baseFormat === "bedrock") return prepared.replace(/\/+$/, "");
	return normalizeOpenAICompatibleBaseURL(prepared);
}
