import { isZipListingText, pickBestExtractedText } from "./attachmentPreview";
import type { SecurityVerdict, SiteBlockLogFields } from "./browserAiTypes";
import type { BrowserAILogEntry } from "@/lib/store/apis/browserAiApi";

const CANONICAL_LOG_ACTIONS: Record<string, string> = {
	block: "Blocked",
	blocked: "Blocked",
	redact: "Redacted",
	redacted: "Redacted",
	warn: "Warned",
	warned: "Warned",
	held: "Held",
	allow: "Allowed",
	allowed: "Allowed",
	"verification failed": "Verification Failed",
	"verification required": "Verification Required",
	"bot answered": "Bot Answered",
};

/** Agents / proxy / older rows send "blocked", "BLOCK", "Blocked" — compare on one label. */
export function normalizeLogAction(action: string | null | undefined): string {
	const raw = (action || "").trim();
	return CANONICAL_LOG_ACTIONS[raw.toLowerCase()] ?? raw;
}

export function isSiteBlockLog(log: SiteBlockLogFields): boolean {
	const preview = `${log.user_prompt_preview || ""} ${log.user_prompt_full || ""}`.toUpperCase();
	if (preview.includes("[SITE BLOCKED]")) return true;
	if ((log.predicted_category || "").toUpperCase() === "SITE_BLOCK") return true;
	return (log.rule_triggered || "").toLowerCase() === "block entire website";
}

export function predictReasonLabel(log: BrowserAILogEntry): string {
	const status = (log.status || "").trim();
	const act = normalizeLogAction(log.action);
	const isRedacted =
		act === "Redacted" ||
		(typeof log.user_prompt_preview === "string" && log.user_prompt_preview.toUpperCase().includes("[REDACTED]")) ||
		(typeof log.user_prompt_full === "string" && log.user_prompt_full.toUpperCase().includes("[REDACTED]"));
	if (isRedacted) {
		if (status && (status.toLowerCase().includes("redacted") || !status.toLowerCase().startsWith("allowed"))) return status;
		return log.rule_triggered ? `Redacted (${log.rule_triggered})` : "Redacted (Confidential Data Pre-Redacted)";
	}
	if (status) return status;
	if (act === "Blocked" && log.rule_triggered) return `Blocked (${log.rule_triggered})`;
	if (act === "Warned" && log.rule_triggered) {
		return `Warned (${log.rule_triggered})`;
	}
	if (act === "Allowed") return "Allowed (no guard rule matched)";
	return act || "—";
}

export function parseBrowserAiLogMetadata(log: BrowserAILogEntry): Record<string, unknown> {
	try {
		return JSON.parse(log.metadata || "{}") as Record<string, unknown>;
	} catch {
		return {};
	}
}

/** Words/phrases that matched the Guard Rule (from EXE extract+regex on file/prompt). */
export function logMatchedWords(log: BrowserAILogEntry): string {
	const meta = parseBrowserAiLogMetadata(log);
	const raw = meta.rule_matched_words ?? meta.matched_words;
	if (Array.isArray(raw)) {
		return raw
			.map((x) => String(x || "").trim())
			.filter(Boolean)
			.slice(0, 20)
			.join(", ");
	}
	if (typeof raw === "string" && raw.trim()) return raw.trim();
	return "";
}

type MatchRuleLike = { name?: string; pattern?: string; action?: string };

/** Normalize Guard Rule pattern the same way the EXE does (^…$ → word-ish). */
function compileGuardPattern(raw: string): RegExp | null {
	let pattern = (raw || "").trim();
	if (!pattern) return null;
	let flags = "gi";
	while (pattern.startsWith("(?i)") || pattern.startsWith("(?m)")) {
		if (pattern.startsWith("(?i)")) pattern = pattern.slice(4);
		else {
			flags = flags.includes("m") ? flags : `${flags}m`;
			pattern = pattern.slice(4);
		}
	}
	if (pattern.startsWith("^") && pattern.endsWith("$") && pattern.length > 2) {
		pattern = `\\b(?:${pattern.slice(1, -1)})\\b`;
	} else if (pattern.startsWith("^") && pattern.length > 1) {
		pattern = `\\b(?:${pattern.slice(1)})`;
	} else if (pattern.endsWith("$") && pattern.length > 1) {
		pattern = `(?:${pattern.slice(0, -1)})\\b`;
	}
	try {
		return new RegExp(pattern, flags);
	} catch {
		return null;
	}
}

function collectWordsFromRegex(rx: RegExp, text: string, limit = 12): string[] {
	const out: string[] = [];
	const seen = new Set<string>();
	if (!text) return out;
	try {
		rx.lastIndex = 0;
		let m: RegExpExecArray | null;
		while ((m = rx.exec(text)) !== null) {
			let s = String(m[0] || "")
				.replace(/\s+/g, " ")
				.trim();
			if (!s) {
				if (!rx.global) break;
				continue;
			}
			if (s.length > 80) s = `${s.slice(0, 77)}...`;
			const key = s.toLowerCase();
			if (!seen.has(key)) {
				seen.add(key);
				out.push(s);
				if (out.length >= limit) break;
			}
			if (!rx.global) break;
			if (m.index === rx.lastIndex) rx.lastIndex += 1;
		}
	} catch {
		/* ignore bad pattern runtime */
	}
	return out;
}

/**
 * Prefer metadata from EXE; if missing (older logs), re-scan extracted text with live Guard Rules
 * so View → Matched words still shows what triggered Block/Warn/Redact.
 */
export function logMatchedWordsForView(
	log: BrowserAILogEntry,
	extractedText = "",
	rules: MatchRuleLike[] = [],
): string {
	const fromMeta = logMatchedWords(log);
	if (fromMeta) return fromMeta;
	const meta = parseBrowserAiLogMetadata(log);
	const fileName = String(meta.file_name || log.attachment_name || "").trim();
	const prompt = String(log.user_prompt_full || log.user_prompt_preview || "").trim();
	const text = [extractedText, fileName, prompt].filter((s) => String(s || "").trim()).join("\n").trim();
	if (!text || !rules.length) return "";
	const hint = (log.rule_triggered || "").trim().toLowerCase();
	const nameHit = (n: string) => {
		const nn = (n || "").toLowerCase().trim();
		if (!hint) return true;
		return nn === hint || nn.includes(hint) || hint.includes(nn);
	};
	const ordered = hint
		? [...rules].sort((a, b) => {
				const an = nameHit(a.name || "") ? 0 : 1;
				const bn = nameHit(b.name || "") ? 0 : 1;
				return an - bn;
			})
		: rules;
	const all: string[] = [];
	const seen = new Set<string>();
	for (const r of ordered) {
		if (hint && !nameHit(r.name || "")) continue;
		const rx = compileGuardPattern(String(r.pattern || ""));
		if (!rx) continue;
		for (const w of collectWordsFromRegex(rx, text)) {
			const k = w.toLowerCase();
			if (seen.has(k)) continue;
			seen.add(k);
			all.push(w);
			if (all.length >= 20) return all.join(", ");
		}
		if (hint && nameHit(r.name || "") && all.length) break;
	}
	return all.join(", ");
}

/** Prompt log Monitor column: Browser (extension) vs App (desktop EXE). */
export function logMonitorLabel(log: BrowserAILogEntry): "Browser" | "App" {
	const meta = parseBrowserAiLogMetadata(log);
	const raw = String(meta.monitor || meta.source || meta.client_type || "")
		.trim()
		.toLowerCase();
	if (
		raw === "app" ||
		raw === "desktop" ||
		raw === "desktop_app" ||
		raw === "exe" ||
		raw === "agent"
	) {
		return "App";
	}
	// Fallback: desktop Electron UA stored on older proxy rows.
	const ua = String(meta.user_agent || meta.ua || "").toLowerCase();
	if (
		ua.includes("electron") ||
		ua.includes("chatgpt/") ||
		ua.includes("codex/") ||
		ua.includes("claude/") ||
		ua.includes("perplexity/") ||
		ua.includes("deepseek/") ||
		ua.includes("gemini/") ||
		ua.includes("googleask") ||
		ua.includes("google ask") ||
		ua.includes("copilot/")
	) {
		return "App";
	}
	return "Browser";
}

export function logFileStatusLine(log: BrowserAILogEntry): string {
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	if (!full) return "";
	const pipe = full.indexOf(" | ");
	const head = pipe >= 0 ? full.slice(0, pipe) : full;
	if (head.startsWith("[FILE UPLOAD]") || head.startsWith("[VOICE UPLOAD]")) return head;
	return head;
}

export function logExtractedTextFromPrompt(log: BrowserAILogEntry): string {
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	const pipe = full.indexOf(" | ");
	if (pipe >= 0) return full.slice(pipe + 3).trim();
	return "";
}

export function logExtractedText(log: BrowserAILogEntry, attachmentText = ""): string {
	const meta = parseBrowserAiLogMetadata(log);
	if (Array.isArray(meta.files) && meta.files.length > 0) {
		const sections: string[] = [];
		for (const f of meta.files) {
			if (!f) continue;
			if (typeof f === "string") {
				sections.push(`📁 ${f}`);
			} else if (typeof f === "object") {
				const fo = f as { name?: string; is_blocked?: boolean; blocked_reason?: string; text?: string; size?: number };
				const statusTag = fo.is_blocked ? `[BLOCKED: ${fo.blocked_reason || "Policy Violation"}]` : "[ALLOWED]";
				const sizeStr = fo.size ? ` (${(fo.size / 1024).toFixed(1)} KB)` : "";
				const header = `📁 ${fo.name || "File"}${sizeStr} ${statusTag}`;
				const body = fo.text ? fo.text.trim() : "(No text extracted)";
				sections.push(`${header}\n\n${body}`);
			}
		}
		if (sections.length > 0) {
			return sections.join("\n\n" + "=".repeat(60) + "\n\n");
		}
	}
	const fromMeta = typeof meta.extracted_text === "string" ? meta.extracted_text.trim() : "";
	const legacy = logExtractedTextFromPrompt(log);
	// A zip's preview is only its member names. Guard's text is the content that was scanned, so
	// the names must never replace it (one run of symbols in a long document made it look unreadable).
	if (isZipListingText(attachmentText)) return fromMeta || legacy;
	// Prefer client-side PDF parse (pdfjs) over regex garbage stored in metadata.
	return pickBestExtractedText(attachmentText, fromMeta, legacy);
}

export function isFileUploadLog(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	if (isDragDropLog(log) || isClipboardLog(log) || isScreenshotLog(log) || isDownloadLog(log)) return false;
	if (log.attachment_name || log.attachment_stored_name) return true;
	const p = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	if (p.startsWith("[FILE UPLOAD]") || p.startsWith("[VOICE UPLOAD]")) return true;
	const meta = parseBrowserAiLogMetadata(log);
	return meta.upload_scan === true;
}

export function logHasStoredAttachment(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	if (log.attachment_stored_name) return true;
	const meta = parseBrowserAiLogMetadata(log);
	if (Array.isArray(meta.upload_images) && meta.upload_images.length > 0) return true;
	return false;
}

export function logUserCaption(log: BrowserAILogEntry): string {
	const meta = parseBrowserAiLogMetadata(log);
	const fromMeta = typeof meta.user_caption === "string" ? meta.user_caption.trim() : "";
	if (fromMeta && fromMeta.length <= 2000) {
		if (/^(asset_pointer|image_asset_pointer|audio_asset_pointer|content_type|file_id)$/i.test(fromMeta)) {
			/* wire junk — fall through */
		} else {
			return fromMeta;
		}
	}

	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	// Proxy embeds modern style: "name.pdf -- caption" / "name.pdf--caption" or legacy: "[FILE UPLOAD] name.pdf -- caption — Allowed"
	const dashCaption = full.match(
		/^(?:\[(?:FILE|VOICE) UPLOAD\]\s+)?.+?\s*--\s*(.+?)(?:\s+[—–-]\s+(?:Allowed|Blocked|Redacted|Warned).*)?$/i,
	);
	if (dashCaption?.[1]) {
		let after = dashCaption[1].trim();
		after = after.replace(/\s+[—–-]\s+(Allowed|Blocked|Redacted|Warned).*$/i, "").trim();
		if (
			after &&
			!after.startsWith("[FILE") &&
			!after.startsWith("[VOICE") &&
			!/^attachment(-\d+)?$/i.test(after) &&
			!/^(asset_pointer|image_asset_pointer|audio_asset_pointer|content_type|file_id)$/i.test(after)
		) {
			return after.slice(0, 500);
		}
	}
	const pipe = full.indexOf(" | ");
	if (pipe < 0) return "";
	let after = full.slice(pipe + 3).trim();
	// Strip trailing status: — Allowed / -- Blocked (rule)
	after = after.replace(/\s+[—–-]\s+(Allowed|Blocked|Redacted|Warned).*$/i, "").trim();
	// Ignore if after looks like another file status line
	if (!after || after.startsWith("[FILE") || after.startsWith("[VOICE")) return "";
	if (/^attachment(-\d+)?$/i.test(after)) return "";
	if (/^(asset_pointer|image_asset_pointer|audio_asset_pointer|content_type|file_id)$/i.test(after)) return "";
	return after.slice(0, 500);
}

export function logAttachmentLabel(log: BrowserAILogEntry): string {
	const name = (log.attachment_name || "").trim();
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	const meta = parseBrowserAiLogMetadata(log);

	const isVoice =
		full.startsWith("[VOICE UPLOAD]") ||
		/\.(webm|wav|mp3|ogg|m4a|aac|flac)$/i.test(name) ||
		(typeof meta.content_type === "string" && meta.content_type.startsWith("audio/"));

	const isImage =
		meta.is_image === true ||
		meta.kind === "image" ||
		/\.(png|jpe?g|gif|webp|svg|bmp|tiff|heic)$/i.test(name) ||
		(typeof meta.content_type === "string" && meta.content_type.startsWith("image/")) ||
		/image/i.test(String(meta.predicted_category || ""));

	const defaultLabel = isVoice ? "Voice Note" : isImage ? "Image" : "Document";

	const looksLikeSiteOrTab = (label: string) => {
		const n = (label || "").trim();
		if (!n) return true;
		const compact = n.replace(/\s+/g, "");
		if (/^(?:[a-z0-9-]+\.)+(?:com|ai|org|net|io|dev|app)$/i.test(compact)) {
			return true;
		}
		// Extensionless chat-tab titles like "Greeting response"
		if (!/\.[A-Za-z0-9]{1,8}$/.test(n) && !/^\.[A-Za-z0-9._-]+$/.test(n)) {
			const words = n.split(/\s+/).filter(Boolean);
			if (words.length >= 2 && words.length <= 6 && words.every((w) => /^[A-Za-z]+$/.test(w)) && !/[\d()_\-./\\]/.test(n)) {
				return true;
			}
		}
		return false;
	};

	// [FILE UPLOAD] resumes.zip [3 files: a.pdf, b.docx] (1/2) | caption — Allowed
	const m = full.match(/^\[(?:FILE|VOICE) UPLOAD\]\s+(.+?)(?:\s+[—–-]\s+|\s+--\s+|$)/i);
	if (m?.[1]) {
		let rawPart = m[1].trim();
		// Strip off leaked caption or wire garbage after pipe
		if (rawPart.includes(" | ")) {
			rawPart = rawPart.split(" | ")[0].trim();
		}
		// Match multi-file count indicator if present, e.g. (1/2) or (2/2)
		const mCount = rawPart.match(/\s+(\(\d+\/\d+\))$/);
		const counter = mCount ? ` ${mCount[1]}` : "";
		const baseLabel = rawPart.replace(/\s+\(\d+\/\d+\)\s*$/, "").trim();
		if (
			baseLabel &&
			!/^attachment(-\d+)?$/i.test(baseLabel) &&
			baseLabel.toLowerCase() !== "document.pdf" &&
			!baseLabel.startsWith("[null,") &&
			!looksLikeSiteOrTab(baseLabel)
		) {
			return `${baseLabel}${counter}`;
		}
		if (/^attachment(-\d+)?$/i.test(baseLabel) || baseLabel.toLowerCase() === "document.pdf") {
			return `${defaultLabel}${counter}`;
		}
	}
	if (
		name &&
		!/^attachment(-\d+)?$/i.test(name) &&
		name.toLowerCase() !== "document.pdf" &&
		!name.startsWith("[null,") &&
		!looksLikeSiteOrTab(name)
	) {
		return name;
	}
	const metaFileName = (typeof meta.file_name === "string" ? meta.file_name : "").trim();
	if (
		metaFileName &&
		!/^attachment(-\d+)?$/i.test(metaFileName) &&
		metaFileName.toLowerCase() !== "document.pdf" &&
		!metaFileName.startsWith("[null,") &&
		!looksLikeSiteOrTab(metaFileName)
	) {
		return metaFileName;
	}
	if (Array.isArray(meta.files) && meta.files.length > 0) {
		const fList = meta.files.map((f: any) => (typeof f === "string" ? f : f?.name || "")).filter(Boolean);
		if (fList.length > 0) {
			return fList.join(", ");
		}
	}
	if (isVoice) return "Voice Note";
	if (name && !name.startsWith("[null,") && !looksLikeSiteOrTab(name)) return name;
	return defaultLabel;
}

export function logAttachmentList(log: BrowserAILogEntry): string[] {
	const rawName = (log.attachment_name || "").trim();
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	const meta = parseBrowserAiLogMetadata(log);

	const items = new Set<string>();

	// 1. Check metadata files array
	if (Array.isArray(meta.files)) {
		for (const f of meta.files) {
			if (typeof f === "string" && f.trim()) items.add(f.trim());
			else if (f && typeof f === "object" && typeof (f as { name?: string }).name === "string") {
				items.add((f as { name: string }).name.trim());
			}
		}
	}

	// 2. Extract from [FILE UPLOAD] header
	const m = full.match(/^\[(?:FILE|VOICE) UPLOAD\]\s+(.+?)(?:\s+[—–-]\s+|\s+--\s+|$)/i);
	if (m?.[1]) {
		let part = m[1].trim();
		if (part.includes(" | ")) {
			part = part.split(" | ")[0].trim();
		}
		part = part.replace(/\s+\(\d+\/\d+\)\s*$/, "").trim();

		const split = part.split(",").map((s) => s.trim()).filter(Boolean);
		for (const s of split) {
			if (s && !s.startsWith("[null,")) {
				items.add(s);
			}
		}
	}

	// 3. Extract from attachment_name
	if (rawName && !rawName.startsWith("[null,")) {
		const split = rawName.split(",").map((s) => s.trim()).filter(Boolean);
		for (const s of split) {
			if (s && !s.startsWith("[null,")) {
				items.add(s);
			}
		}
	}

	const list = Array.from(items).filter((name) => {
		const lower = name.toLowerCase();
		return !/^attachment(-\d+)?$/i.test(lower) && lower !== "document.pdf";
	});

	if (list.length > 0) return list;

	const single = logAttachmentLabel(log);
	return single ? [single] : [];
}

/** Clear security pass/fail wording for Prompt Details (AI Guard Bot + categories). */
export function securityVerdictFromLog(log: BrowserAILogEntry): SecurityVerdict {
	const cat = (log.predicted_category || "").toUpperCase();
	const status = (log.status || "").toLowerCase();
	const action = (log.action || "").toLowerCase();
	if (cat === "AI_GUARD_BOT_CLEAR" || status.includes("security ok")) {
		return {
			title: "Security OK — policy met",
			detail: "AI Guard Bot analysed this prompt and found no security-policy violation.",
			tone: "ok",
		};
	}
	if (cat === "AI_GUARD_BOT_VIOLATION") {
		return {
			title: "Security NOT met — blocked",
			detail: `AI Guard Bot found a policy violation${log.rule_triggered ? ` (${log.rule_triggered})` : ""}.`,
			tone: "bad",
		};
	}
	if (cat === "AI_GUARD_BOT_REDACT") {
		return {
			title: "Security notice — allowed with redaction",
			detail: `AI Guard Bot flagged this prompt${log.rule_triggered ? ` (${log.rule_triggered})` : ""}.`,
			tone: "warn",
		};
	}
	if (cat === "AI_GUARD_BOT_WARNING") {
		return {
			title: "Security warning — allowed",
			detail: `AI Guard Bot flagged this prompt${log.rule_triggered ? ` (${log.rule_triggered})` : ""}. Review it before continuing.`,
			tone: "warn",
		};
	}
	if (cat === "AI_GUARD_BOT_EVAL_ERROR" || cat === "AI_GUARD_BOT_MISCONFIGURED") {
		return {
			title: "Security check failed",
			detail: status || "AI Guard Bot could not finish evaluation.",
			tone: "bad",
		};
	}
	if (cat === "UNSCANNED_FILE") {
		return {
			title: "File not scanned",
			detail: log.status || "No text could be extracted from this file, so its contents were not evaluated.",
			tone: "warn",
		};
	}
	if (action === "blocked" || cat === "SECURITY_POLICY_VIOLATION") {
		return {
			title: "Security NOT met — blocked",
			detail: log.rule_triggered ? `Blocked by rule: ${log.rule_triggered}` : (log.status || "Blocked by Guard policy."),
			tone: "bad",
		};
	}
	const isRedacted =
		action === "redacted" ||
		(typeof log.user_prompt_preview === "string" && log.user_prompt_preview.toUpperCase().includes("[REDACTED]")) ||
		(typeof log.user_prompt_full === "string" && log.user_prompt_full.toUpperCase().includes("[REDACTED]"));
	if (isRedacted) {
		return {
			title: "Security redaction",
			detail: log.rule_triggered ? `Redacted by rule: ${log.rule_triggered}` : (log.status && !log.status.toLowerCase().startsWith("allowed") ? log.status : "Confidential sensitive data was redacted before transmission."),
			tone: "warn",
		};
	}
	if (action === "warned") {
		return {
			title: "Security warning — allowed",
			detail: log.rule_triggered ? `Flagged by rule: ${log.rule_triggered}` : (log.status || "Allowed with a Guard warning."),
			tone: "warn",
		};
	}
	if (action === "allowed") {
		return {
			title: "Allowed",
			detail: status.includes("security ok")
				? "AI Guard Bot: security OK."
				: "No blocking Guard rule matched this prompt.",
			tone: "ok",
		};
	}
	return {
		title: log.action || "Logged",
		detail: log.status || "",
		tone: "neutral",
	};
}

export function isClipboardLog(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	const full = `${log.user_prompt_preview || ""} ${log.user_prompt_full || ""}`.trim().toLowerCase();
	const status = `${log.status || ""} ${log.rule_triggered || ""}`.toLowerCase();
	const category = (log.predicted_category || "").toLowerCase();
	return (
		full.startsWith("--copy paste") ||
		full.startsWith("[clipboard") ||
		category === "clipboard_governance" ||
		status.includes("clipboard paste") ||
		status.includes("clipboard copy") ||
		status.includes("clipboard policy")
	);
}

export function isClipboardCopyLog(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	const full = `${log.user_prompt_preview || ""} ${log.user_prompt_full || ""}`.toLowerCase();
	const status = `${log.status || ""} ${log.rule_triggered || ""}`.toLowerCase();
	return full.includes("[clipboard copy") || status.includes("clipboard copy");
}

export function logClipboardPromptText(log: BrowserAILogEntry): string {
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	let text = full.replace(/^(?:--copy\s+paste\s+)?\[CLIPBOARD\s+(?:PASTE|COPY)(?:\s+KEY|\s+BUTTON|\s+API)?\]\s*(?:--\s*)?/i, "");
	text = text.replace(/^--copy\s+paste\s*(?:--\s*)?/i, "");
	return text.trim();
}

export function isDragDropLog(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	const full = `${log.user_prompt_preview || ""} ${log.user_prompt_full || ""}`.trim().toLowerCase();
	const status = `${log.status || ""} ${log.rule_triggered || ""}`.toLowerCase();
	const category = (log.predicted_category || "").toLowerCase();
	return (
		full.startsWith("--drag drop") ||
		full.includes("--drag drop") ||
		full.startsWith("[drag") ||
		full.includes("[drag & drop") ||
		full.includes("[drag and drop") ||
		category === "drag_drop_governance" ||
		status.includes("drag & drop") ||
		status.includes("drag drop") ||
		status.includes("drag_drop")
	);
}

export function logDragDropPromptText(log: BrowserAILogEntry): string {
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	let text = full.replace(/^(?:--drag\s+drop\s+)?\[DRAG\s+(?:&|AND)?\s+DROP\s+BLOCKED\]\s*(?:--\s*)?/i, "");
	text = text.replace(/^--drag\s+drop\s*(?:--\s*)?/i, "");
	text = text.replace(/^\[(?:DRAG\s+(?:&|AND)?\s+DROP|DRAG)\]\s*(?:--\s*)?/i, "");
	return text.trim();
}

export function isScreenshotLog(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	const full = `${log.user_prompt_preview || ""} ${log.user_prompt_full || ""}`.trim().toLowerCase();
	const status = `${log.status || ""} ${log.rule_triggered || ""}`.toLowerCase();
	const category = (log.predicted_category || "").toLowerCase();
	return (
		full.startsWith("--screenshot") ||
		full.includes("--screenshot") ||
		full.startsWith("[screenshot") ||
		full.includes("[screen capture") ||
		category === "screenshot_restriction" ||
		category === "capture_governance" ||
		status.includes("screen capture") ||
		status.includes("screenshot")
	);
}

export function logScreenshotPromptText(log: BrowserAILogEntry): string {
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	let text = full.replace(/^(?:--screenshot\s+)?\[SCREEN\s+(?:CAPTURE|SHOT)\s+RESTRICTED\]\s*(?:--\s*)?/i, "");
	text = text.replace(/^--screenshot\s*(?:--\s*)?/i, "");
	text = text.replace(/^\[(?:SCREENSHOT|SCREEN\s+CAPTURE)\]\s*(?:--\s*)?/i, "");
	return text.trim();
}

export function isDownloadLog(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	const full = `${log.user_prompt_preview || ""} ${log.user_prompt_full || ""}`.trim().toLowerCase();
	const status = `${log.status || ""} ${log.rule_triggered || ""}`.toLowerCase();
	const category = (log.predicted_category || "").toLowerCase();
	return (
		full.startsWith("--download") ||
		full.includes("--download") ||
		full.startsWith("[download") ||
		full.includes("[download blocked]") ||
		category === "download_governance" ||
		status.includes("download policy") ||
		status.includes("download restricted") ||
		status.includes("download blocked")
	);
}

export function logDownloadPromptText(log: BrowserAILogEntry): string {
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	let text = full.replace(/^(?:--download\s+)?\[DOWNLOAD\s+(?:BLOCKED|RESTRICTED)\]\s*(?:--\s*)?/i, "");
	text = text.replace(/^--download\s*(?:--\s*)?/i, "");
	text = text.replace(/^\[(?:DOWNLOAD)\]\s*(?:--\s*)?/i, "");
	return text.trim();
}

export function isCorporateDomainLog(log: BrowserAILogEntry | null | undefined): boolean {
	if (!log) return false;
	const full = `${log.user_prompt_preview || ""} ${log.user_prompt_full || ""}`.trim().toLowerCase();
	const status = `${log.status || ""} ${log.rule_triggered || ""}`.toLowerCase();
	const category = (log.predicted_category || "").toLowerCase();
	return (
		full.startsWith("--corporate account") ||
		full.includes("[unauthorized domain]") ||
		category === "corporate_workspace_blocked" ||
		category === "corporate_domain_policy" ||
		status.includes("unauthorized personal account") ||
		status.includes("corporate workspace")
	);
}

export function logCorporatePromptText(log: BrowserAILogEntry): string {
	const full = (log.user_prompt_full || log.user_prompt_preview || "").trim();
	let text = full.replace(/^--corporate\s+account\s*(?:\[UNAUTHORIZED\s+DOMAIN\])?\s*/i, "");
	return text.trim() || "Unauthorized Personal Account Blocked";
}

