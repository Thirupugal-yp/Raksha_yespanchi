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
 * Host root for providers that append `/v1/...` paths themselves.
 * Accepts host-only, trailing `/v1`, or full endpoint pastes (`/v1/chat/completions`,
 * `/v1/messages`, …) so every method connects without `/v1/v1/...` errors.
 * Keeps `/v1beta`, `/v2`, `/v4`, and mounts like `/v1/openai`.
 */
export function normalizeOpenAICompatibleBaseURL(baseURL: string): string {
	const trimmed = baseURL.trim().replace(/\/+$/, "");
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