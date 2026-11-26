import { exportToExcel, exportToPdf, exportToWordDocx, parseCsvRows, parseMarkdownTables, triggerBlobDownload } from "./generateFiles";
import { deckFromMarkdown, exportSvgAsImage, exportToExcelSheets, exportToPptx, type DeckSpec, type SheetSpec } from "./generateRichFiles";

export type StudioFileKind = "pdf" | "docx" | "xlsx" | "pptx" | "png" | "jpg" | "csv" | "html" | "json" | "md" | "txt" | "svg";

export type StudioEvent = {
	phase: "open" | "code" | "run" | "done" | "submitted" | "error" | "close";
	title?: string;
	language?: string;
	kind?: StudioFileKind;
	code?: string;
	previewMarkdown?: string;
	previewCsv?: string;
	previewHtml?: string;
	previewSvg?: string;
	previewUrl?: string;
	downloadUrl?: string;
	libraryFileId?: string;
	libraryError?: string;
	log?: string;
};

const KIND_EXT: Record<StudioFileKind, string> = {
	pdf: "pdf",
	docx: "docx",
	xlsx: "xlsx",
	pptx: "pptx",
	png: "png",
	jpg: "jpg",
	csv: "csv",
	html: "html",
	json: "json",
	md: "md",
	txt: "txt",
	svg: "svg",
};

const SPECIFIC_KEYWORDS: Record<string, StudioFileKind> = {
	pdf: "pdf",
	acrobat: "pdf",
	excel: "xlsx",
	xlsx: "xlsx",
	xls: "xlsx",
	spreadsheet: "xlsx",
	workbook: "xlsx",
	docx: "docx",
	csv: "csv",
	tsv: "csv",
	html: "html",
	htm: "html",
	webpage: "html",
	json: "json",
	svg: "svg",
	vector: "svg",
	presentation: "pptx",
	presentations: "pptx",
	slides: "pptx",
	slide: "pptx",
	slidedeck: "pptx",
	powerpoint: "pptx",
	ppt: "pptx",
	pptx: "pptx",
	deck: "pptx",
	markdown: "md",
	md: "md",
	png: "png",
	jpg: "jpg",
	jpeg: "jpg",
	image: "png",
	images: "png",
	picture: "png",
	photo: "png",
	logo: "png",
	poster: "png",
	banner: "png",
	flyer: "png",
	infographic: "png",
	illustration: "png",
	diagram: "png",
	flowchart: "png",
	icon: "png",
};

const SECONDARY_KEYWORDS: Record<string, StudioFileKind> = {
	sheet: "xlsx",
	sheets: "xlsx",
	table: "xlsx",
	word: "docx",
	doc: "docx",
	msword: "docx",
	txt: "txt",
};

const GENERIC_KEYWORDS: Record<string, StudioFileKind> = {
	report: "docx",
	document: "docx",
	handbook: "pdf",
	guide: "pdf",
	manual: "pdf",
	brochure: "pdf",
	invoice: "pdf",
	resume: "pdf",
	cv: "pdf",
	proposal: "docx",
	letter: "docx",
	memo: "docx",
	summary: "docx",
	notes: "txt",
	text: "txt",
	notepad: "txt",
};

const GENERATE_VERBS =
	/(?:\b(generate|geneate|genetate|genetae|genetare|genertae|genreate|genarate|genaret|genetain|genetaion|genetauion|generat|generte|genrate|genetae|gnerate|geraete|create|cretae|crate|make|mak|write|export|build|compile|download|produce|draft|prepare|save\s+as|format\s+as|render|convert|give\s+me|send\s+me|provide|output|synthesize|need|want|i\s+need|i\s+want|pannu|panu|panna|panannum|sei|seiya|seiyanum|kudu|kuduka|kudukka|kudukanum|kudunga|tha|thanga|tharanum|podu|venum|vaenum|vendum)\b|(?:பண்ணு|உருவாக்கு|தயார்|தயாரி|கொடு|செய்|வேண்டும்|தேவை|வேணும்))/i;

const ALTER_VERBS =
	/(?:\b(alter|alteration|altr|edit|edited|editing|modify|modifie|modification|update|updating|change|changing|revise|revision|revising|convert|converting|transform|transformation|adjust|correct|recalculate|add\s+column|add\s+row|remove\s+column|delete\s+column|insert|replace|append|maathu|mathu|maathikidu|thiruthu|thiruthikidu|seri\s+pannu|edithu)\b|(?:மாற்று|திருத்து|புதுப்பி|திருத்தம்))/i;

const LAST_FILE_KEY = "prompt-repo:last-file";

export type LastFile = {
	kind: StudioFileKind;
	title: string;
	markdown: string;
	csv: string;
	/** structured deck / workbook JSON for follow-up edits */
	json?: string;
	/** provider sandbox reference used to edit the exact generated binary on follow-up */
	sandbox?: { provider: string; containerId: string; fileId: string; filename: string };
	/** backend-stored file reference used for edits and same-domain downloads */
	artifactId?: string;
	libraryFileId?: string;
	libraryError?: string;
	downloadUrl?: string;
	filename?: string;
	/** unix ms when this remembered file should stop being used for edits */
	expiresAt?: number;
};

export type BackendFileResult = {
	filename: string;
	artifactId: string;
	downloadUrl: string;
	libraryFileId?: string;
	libraryError?: string;
	summary?: string;
};

/** Normalize generate API payloads (snake_case or camelCase) into a typed result. */
export function normalizeBackendFileResult(raw: Record<string, unknown>): BackendFileResult {
	const filename = typeof raw.filename === "string" ? raw.filename.trim() : "";
	const artifactId =
		typeof raw.artifactId === "string" ? raw.artifactId.trim() : typeof raw.artifact_id === "string" ? raw.artifact_id.trim() : "";
	const downloadUrl =
		typeof raw.downloadUrl === "string" ? raw.downloadUrl.trim() : typeof raw.download_url === "string" ? raw.download_url.trim() : "";
	const libraryFileId =
		typeof raw.libraryFileId === "string"
			? raw.libraryFileId.trim()
			: typeof raw.library_file_id === "string"
				? raw.library_file_id.trim()
				: "";
	const libraryError =
		typeof raw.libraryError === "string" ? raw.libraryError.trim() : typeof raw.library_error === "string" ? raw.library_error.trim() : "";
	const summary = typeof raw.summary === "string" ? raw.summary : undefined;
	if (!filename || !artifactId || !downloadUrl.startsWith("/api/prompt-repo/files/")) {
		throw new Error("The server finished the file but returned an invalid download link. Please try again.");
	}
	return {
		filename,
		artifactId,
		downloadUrl,
		...(libraryFileId ? { libraryFileId } : {}),
		...(libraryError ? { libraryError } : {}),
		...(summary ? { summary } : {}),
	};
}

/** Recover a stored artifact id from a same-domain download URL when needed for edits. */
export function artifactIdFromDownloadUrl(url?: string): string | undefined {
	if (!url?.startsWith("/api/prompt-repo/files/")) return undefined;
	const rest = url.slice("/api/prompt-repo/files/".length);
	const id = rest.split("/")[0]?.trim();
	return id || undefined;
}

export type SandboxFileResult = {
	blob: Blob;
	filename: string;
	summary?: string;
	artifact: NonNullable<LastFile["sandbox"]>;
};

function artifactExpiryMs(artifactId?: string): number | undefined {
	if (!artifactId) return undefined;
	const prefix = Number(artifactId.split("_")[0]);
	if (!Number.isFinite(prefix) || prefix <= 0) return undefined;
	// Artifact ids are `{expiryUnix}_{uuid}` from the gateway.
	return prefix > 1e12 ? prefix : prefix * 1000;
}

function persistLastFile(doc: LastFile): void {
	const payload = JSON.stringify(doc);
	try {
		if (typeof sessionStorage !== "undefined") sessionStorage.setItem(LAST_FILE_KEY, payload);
	} catch {
		/* ignore quota */
	}
	try {
		if (typeof localStorage !== "undefined") localStorage.setItem(LAST_FILE_KEY, payload);
	} catch {
		/* ignore quota / private mode */
	}
}

function readStoredLastFile(): LastFile | null {
	const read = (store: Storage | undefined) => {
		if (!store) return null;
		const raw = store.getItem(LAST_FILE_KEY);
		if (!raw) return null;
		const parsed = JSON.parse(raw) as LastFile;
		if (!parsed?.kind || (!parsed.markdown && !parsed.csv && !parsed.json && !parsed.sandbox && !parsed.artifactId)) return null;
		const expiresAt = parsed.expiresAt || artifactExpiryMs(parsed.artifactId);
		if (expiresAt && Date.now() > expiresAt) {
			store.removeItem(LAST_FILE_KEY);
			return null;
		}
		return { ...parsed, expiresAt };
	};
	try {
		return (
			read(typeof sessionStorage !== "undefined" ? sessionStorage : undefined) ||
			read(typeof localStorage !== "undefined" ? localStorage : undefined)
		);
	} catch {
		return null;
	}
}

export function rememberFile(doc: LastFile): void {
	persistLastFile({
		...doc,
		expiresAt: doc.expiresAt || artifactExpiryMs(doc.artifactId) || Date.now() + 24 * 60 * 60 * 1000,
	});
}

export function lastFile(): LastFile | null {
	return readStoredLastFile();
}

export function emitStudio(detail: StudioEvent): void {
	if (typeof window === "undefined") return;
	window.dispatchEvent(new CustomEvent("prompt-repo:studio", { detail }));
}

function findMatchingKind(text: string): StudioFileKind | null {
	const lower = text.toLowerCase();

	// Priority 1: Specific formats (PDF, Excel, docx, CSV, HTML, JSON, SVG, slides)
	for (const [key, kind] of Object.entries(SPECIFIC_KEYWORDS)) {
		const re = new RegExp(`\\b${key.replace(/\s+/g, "\\s+")}\\b`, "i");
		if (re.test(lower)) return kind;
	}

	// Priority 2: Secondary keywords (sheet, sheets, table, word, doc, txt)
	for (const [key, kind] of Object.entries(SECONDARY_KEYWORDS)) {
		const re = new RegExp(`\\b${key}\\b`, "i");
		if (re.test(lower)) return kind;
	}

	// Priority 3: Generic fallback terms (report, document, text, notepad)
	for (const [key, kind] of Object.entries(GENERIC_KEYWORDS)) {
		const re = new RegExp(`\\b${key}\\b`, "i");
		if (re.test(lower)) return kind;
	}

	return null;
}

/** True when the user is asking for a downloadable file (used to block chat hallucinations). */
export function looksLikeFileAsk(text: string): boolean {
	const t = (text || "").trim();
	if (!t || t.length > 8000) return false;
	if (/\b(how do i|how to|explain|what is|tutorial|example code|in python|in javascript|in react)\b/i.test(t)) return false;
	return Boolean(
		extractFileGeneration(t) ||
		((GENERATE_VERBS.test(t) || ALTER_VERBS.test(t)) &&
			/\b(file|pdf|docx?|xlsx?|pptx?|excel|word|powerpoint|slides?|sheet|handbook|report|document)\b/i.test(t)),
	);
}

/** User asked for a real file, not an explanation of how to make one. */
export function extractFileGeneration(text: string): { kind: StudioFileKind; instruction: string } | null {
	const t = (text || "").trim();
	if (!t || t.length > 8000) return null;
	if (/\b(how do i|how to|explain|what is|tutorial|example code|in python|in javascript|in react)\b/i.test(t)) return null;

	const hasVerb = GENERATE_VERBS.test(t) || ALTER_VERBS.test(t);
	if (!hasVerb) return null;

	const kind = findMatchingKind(t);
	if (!kind) {
		// "make one file / generate this" without an explicit format → Word doc default
		if (/\b(file|document|doc|handbook|report)\b/i.test(t)) return { kind: "docx", instruction: t };
		return null;
	}

	return { kind, instruction: t };
}

function hasExplicitFileFormat(text: string): boolean {
	const lower = text.toLowerCase();
	for (const key of Object.keys(SPECIFIC_KEYWORDS)) {
		if (new RegExp(`\\b${key.replace(/\s+/g, "\\s+")}\\b`, "i").test(lower)) return true;
	}
	for (const key of Object.keys(SECONDARY_KEYWORDS)) {
		if (new RegExp(`\\b${key}\\b`, "i").test(lower)) return true;
	}
	return /\b(handbook|guide|manual|brochure|invoice|resume|cv|proposal|letter|memo|summary|notes|notepad|report)\b/i.test(lower);
}

/** A follow-up edit ("modify this", "alter the excel", "edit uploaded file") updates the last or attached file. */
export function extractFileRequest(
	text: string,
	fallback?: LastFile | null,
): { kind: StudioFileKind; instruction: string; revise: boolean } | null {
	const t = (text || "").trim();
	if (!t) return null;

	const isAlter = ALTER_VERBS.test(t);
	const direct = extractFileGeneration(t);
	const prev = lastFile() || fallback || null;

	if (direct) {
		// "alter this file" should keep the previous format unless a new format is named.
		const kind = isAlter && prev && !hasExplicitFileFormat(t) ? prev.kind : direct.kind;
		return {
			kind,
			instruction: direct.instruction,
			revise: Boolean(isAlter && prev),
		};
	}

	if (prev && isAlter) {
		return {
			kind: prev.kind,
			instruction: t,
			revise: true,
		};
	}

	return null;
}

function sanitizeFilenameBase(name: string): string {
	return name
		.replace(/\.[^/.]+$/, "")
		.replace(/[\\/:*?"<>|]+/g, "_")
		.trim();
}

function kindFromFilename(filename: string): StudioFileKind {
	const ext = filename.split(".").pop()?.toLowerCase() || "";
	if (["xlsx", "xls", "ods", "numbers"].includes(ext)) return "xlsx";
	if (["docx", "doc", "odt", "rtf"].includes(ext)) return "docx";
	if (["pdf"].includes(ext)) return "pdf";
	if (["csv", "tsv"].includes(ext)) return "csv";
	if (["html", "htm"].includes(ext)) return "html";
	if (["json"].includes(ext)) return "json";
	if (["md", "markdown"].includes(ext)) return "md";
	if (["svg"].includes(ext)) return "svg";
	if (["pptx", "ppt", "odp", "key"].includes(ext)) return "pptx";
	if (["jpg", "jpeg"].includes(ext)) return "jpg";
	if (["png", "webp", "gif", "bmp"].includes(ext)) return "png";
	return "txt";
}

function parseAttachedFileText(text: string): LastFile | null {
	if (!text || typeof text !== "string") return null;
	const match = text.match(/^Attached file:\s*([^\n\r]+)/i);
	if (!match) return null;
	const filename = match[1].trim();
	const kind = kindFromFilename(filename);
	const separatorIdx = text.indexOf("--- extracted content ---");
	const body = (
		separatorIdx >= 0 ? text.slice(separatorIdx + "--- extracted content ---".length) : text.replace(/^Attached file:[^\n\r]+\n*/i, "")
	).trim();
	if (!body) return null;
	return {
		kind,
		title: sanitizeFilenameBase(filename) || "Attached Document",
		markdown: body,
		csv: kind === "xlsx" || kind === "csv" ? body : "",
	};
}

/** Extracts the most recent uploaded attachment or structured assistant table as an editable LastFile fallback. */
export function extractContextAsLastFile(
	messages: Array<{
		role?: string;
		content?: string;
		attachments?: Array<{ type: string; text?: string; file?: { filename?: string; content?: string } }>;
	}>,
): LastFile | null {
	if (!Array.isArray(messages) || messages.length === 0) return null;

	for (let i = messages.length - 1; i >= 0; i--) {
		const m = messages[i];

		if (Array.isArray(m.attachments)) {
			for (let j = m.attachments.length - 1; j >= 0; j--) {
				const att = m.attachments[j];
				if (att.type === "text" && att.text) {
					const parsed = parseAttachedFileText(att.text);
					if (parsed) return parsed;
				}
				if (att.file?.filename && att.file.content) {
					const kind = kindFromFilename(att.file.filename);
					return {
						kind,
						title: sanitizeFilenameBase(att.file.filename) || "Attached File",
						markdown: att.file.content,
						csv: kind === "xlsx" || kind === "csv" ? att.file.content : "",
					};
				}
			}
		}

		if (m.content) {
			const parsed = parseAttachedFileText(m.content);
			if (parsed) return parsed;
		}

		if (m.role === "assistant" && m.content) {
			const tables = parseMarkdownTables(m.content);
			if (tables.length > 0) {
				const primary = tables[0];
				const quote = (cell: string) => `"${(cell || "").replace(/"/g, '""')}"`;
				const headerLine = primary.headers.map(quote).join(",");
				const rowLines = primary.rows.map((row) => row.map(quote).join(","));
				const csv = [headerLine, ...rowLines].join("\n");
				return {
					kind: "xlsx",
					title: primary.title || "Generated Table",
					markdown: m.content,
					csv,
				};
			}
		}
	}

	return null;
}

function sleep(ms: number): Promise<void> {
	return new Promise((resolve) => setTimeout(resolve, ms));
}

function isAbortError(error: unknown): boolean {
	return Boolean(error && typeof error === "object" && "name" in error && error.name === "AbortError");
}

function relaxedJsonExtract(slice: string): { title: string; body: string; csv: string; svg: string } | null {
	try {
		// Clean trailing commas before closing braces/brackets
		const cleaned = slice.replace(/,\s*([}\]])/g, "$1");
		const obj = JSON.parse(cleaned) as Record<string, unknown>;
		const body = String(obj.content || obj.markdown || obj.CONTENT || obj.body || "").trim();
		if (!body && !obj.csv && !obj.svg) return null;
		return {
			title: String(obj.title || obj.TITLE || "").trim(),
			body,
			csv: String(obj.csv || obj.CSV || "").trim(),
			svg: String(obj.svg || obj.SVG || "").trim(),
		};
	} catch {
		// Regex fallback for unescaped newlines in JSON strings
		const titleMatch = slice.match(/"title"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"/i);
		const contentMatch = slice.match(/"(?:content|markdown|body)"\s*:\s*"([\s\S]*?)(?:",\s*"\w+"|"}\s*$)/i);
		const csvMatch = slice.match(/"csv"\s*:\s*"([\s\S]*?)(?:",\s*"\w+"|"}\s*$)/i);
		const svgMatch = slice.match(/"svg"\s*:\s*"([\s\S]*?)(?:",\s*"\w+"|"}\s*$)/i);

		const body = (contentMatch?.[1] || "").replace(/\\n/g, "\n").replace(/\\"/g, '"').trim();
		const csv = (csvMatch?.[1] || "").replace(/\\n/g, "\n").replace(/\\"/g, '"').trim();
		const svg = (svgMatch?.[1] || "").replace(/\\n/g, "\n").replace(/\\"/g, '"').trim();

		if (!body && !csv && !svg) return null;
		return {
			title: (titleMatch?.[1] || "").trim(),
			body,
			csv,
			svg,
		};
	}
}

function fromJsonObject(raw: string): { title: string; body: string; csv: string; svg: string } | null {
	const start = raw.indexOf("{");
	const end = raw.lastIndexOf("}");
	if (start < 0 || end <= start) return null;
	const slice = raw.slice(start, end + 1);
	try {
		const obj = JSON.parse(slice) as Record<string, unknown>;
		const body = String(obj.content || obj.markdown || obj.CONTENT || obj.body || "").trim();
		if (!body && !obj.csv && !obj.svg) return null;
		return {
			title: String(obj.title || obj.TITLE || "").trim(),
			body,
			csv: String(obj.csv || obj.CSV || "").trim(),
			svg: String(obj.svg || obj.SVG || "").trim(),
		};
	} catch {
		return relaxedJsonExtract(slice);
	}
}

/** Parse the model's JSON object (fences / prose / trailing commas tolerated). */
export function parseJsonLoose(raw: string): Record<string, unknown> | null {
	const text = (raw || "").replace(/^```(?:json)?\s*/i, "").replace(/\s*```\s*$/i, "");
	const start = text.indexOf("{");
	const end = text.lastIndexOf("}");
	if (start < 0 || end <= start) return null;
	const slice = text.slice(start, end + 1);
	for (const candidate of [slice, slice.replace(/,\s*([}\]])/g, "$1")]) {
		try {
			const obj = JSON.parse(candidate);
			if (obj && typeof obj === "object" && !Array.isArray(obj)) return obj as Record<string, unknown>;
		} catch {
			/* try next */
		}
	}
	return null;
}

/** Structured deck / workbook from the model's JSON (null when absent). */
export function structuredFromModel(raw: string, kind: StudioFileKind): DeckSpec | SheetSpec[] | null {
	const obj = parseJsonLoose(raw);
	if (!obj) return null;
	if (kind === "pptx" && Array.isArray(obj.slides) && obj.slides.length) {
		return {
			title: String(obj.title || ""),
			subtitle: obj.subtitle ? String(obj.subtitle) : undefined,
			theme: (obj.theme as DeckSpec["theme"]) || undefined,
			slides: obj.slides as DeckSpec["slides"],
		};
	}
	if (kind === "xlsx" && Array.isArray(obj.sheets) && obj.sheets.length) {
		const sheets = (obj.sheets as Array<Record<string, unknown>>)
			.filter((sh) => sh && Array.isArray(sh.rows))
			.map((sh) => ({ name: String(sh.name || ""), rows: sh.rows as SheetSpec["rows"], widths: sh.widths as number[] | undefined }));
		return sheets.length ? sheets : null;
	}
	return null;
}

function extractCsvFromMarkdown(text: string): string {
	const tables = parseMarkdownTables(text);
	if (tables.length > 0) {
		const quote = (cell: string) => `"${(cell || "").replace(/"/g, '""')}"`;
		const t = tables[0];
		const header = t.headers.map(quote).join(",");
		const rows = t.rows.map((row) => row.map(quote).join(","));
		return [header, ...rows].join("\n");
	}
	const csvRows = parseCsvRows(text);
	if (csvRows && csvRows.length > 1) {
		return text.trim();
	}
	return "";
}

/** Accept JSON, Python, or plain/fenced blocks so diverse models produce real files reliably. */
export function documentFromModel(raw: string, targetKind?: StudioFileKind): { title: string; body: string; csv: string; svg: string } {
	const trimmed = (raw || "").trim();

	// Refusal / apology guard: models saying "I could not create that file" should never be treated as document content
	if (/^(?:i\s+(?:cannot|can't|could not|am unable|couldn't)|sorry|apologies|as an ai|i'm unable)/i.test(trimmed)) {
		return { title: "", body: "", csv: "", svg: "" };
	}

	// 1. JSON
	const json = fromJsonObject(raw);
	if (json?.body || json?.csv || json?.svg) {
		if (!json.csv && (targetKind === "xlsx" || targetKind === "csv") && json.body) {
			json.csv = extractCsvFromMarkdown(json.body);
		}
		return json;
	}

	// 2. Python code block
	const python = contentFromModelCode(raw);
	if (python.body || python.csv || python.svg) {
		if (!python.csv && (targetKind === "xlsx" || targetKind === "csv") && python.body) {
			python.csv = extractCsvFromMarkdown(python.body);
		}
		return python;
	}

	// 3. Fenced CSV / TSV
	const csvMatch = raw.match(/```(?:csv|tsv)\s*([\s\S]*?)```/i);
	if (csvMatch?.[1]?.trim()) {
		const csvContent = csvMatch[1].trim();
		return { title: "", body: csvContent, csv: csvContent, svg: "" };
	}

	// 4. Fenced HTML
	const htmlMatch = raw.match(/```(?:html)\s*([\s\S]*?)```/i);
	if (htmlMatch?.[1]?.trim()) {
		const htmlContent = htmlMatch[1].trim();
		return { title: "", body: htmlContent, csv: "", svg: "" };
	}

	// 5. Standalone SVG
	const svgMatch = raw.match(/(?:```(?:svg|xml)?\s*)?(<svg\b[\s\S]*?<\/svg>)(?:\s*```)?/i);
	if (svgMatch?.[1]?.trim()) {
		const svgContent = svgMatch[1].trim();
		return { title: "", body: svgContent, csv: "", svg: svgContent };
	}

	// 6. Fenced Markdown or plaintext
	const fenced = raw.match(/```(?:markdown|md|text)?\s*([\s\S]*?)```/i);
	if (fenced?.[1]?.trim()) {
		const fencedText = fenced[1].trim();
		if (fencedText.length > 10) {
			let csv = "";
			if (targetKind === "xlsx" || targetKind === "csv") {
				csv = extractCsvFromMarkdown(fencedText);
			}
			return { title: "", body: fencedText, csv, svg: "" };
		}
	}

	const plainText = raw
		.replace(/^```[\w-]*\s*/, "")
		.replace(/```$/, "")
		.trim();

	if (plainText.length > 40 && !/^(?:i\s+(?:cannot|can't|could not|am unable)|sorry|apologies)/i.test(plainText)) {
		let csv = "";
		if (targetKind === "xlsx" || targetKind === "csv") {
			csv = extractCsvFromMarkdown(plainText);
		}
		return { title: "", body: plainText, csv, svg: "" };
	}

	return { title: "", body: "", csv: "", svg: "" };
}

/** Pull the document body out of Python code the model wrote. */
function contentFromModelCode(code: string): { title: string; body: string; csv: string; svg: string } {
	const titleMatch = code.match(/TITLE\s*=\s*["']([^"'\n]{1,80})["']/);
	const block = code.match(/CONTENT\s*=\s*(?:"""|''')([\s\S]*?)(?:"""|''')/);
	const csv = code.match(/CSV\s*=\s*(?:"""|''')([\s\S]*?)(?:"""|''')/);
	const svg = code.match(/SVG\s*=\s*(?:"""|''')([\s\S]*?)(?:"""|''')/);
	return {
		title: titleMatch?.[1]?.trim() || "",
		body: block?.[1]?.trim() || "",
		csv: csv?.[1]?.trim() || "",
		svg: svg?.[1]?.trim() || "",
	};
}

function safeSvg(svg: string): string | null {
	const trimmed = svg.trim();
	if (!/^<svg\b[\s\S]*<\/svg>$/i.test(trimmed)) return null;
	if (
		/<script\b|<foreignObject\b|<(?:iframe|object|embed|audio|video)\b|\bon[a-z][\w:-]*\s*=|javascript:|vbscript:|data:text\/html/i.test(
			trimmed,
		)
	) {
		return null;
	}
	return trimmed;
}

function cleanJsonContent(raw: string): string {
	const stripped = raw
		.replace(/^```(?:json)?\s*/i, "")
		.replace(/\s*```$/i, "")
		.trim();
	try {
		return JSON.stringify(JSON.parse(stripped), null, 2);
	} catch {
		return stripped;
	}
}

function cleanHtmlContent(raw: string): string {
	return raw
		.replace(/^```(?:html)?\s*/i, "")
		.replace(/\s*```$/i, "")
		.trim();
}

function cleanCsvContent(raw: string): string {
	return raw
		.replace(/^```(?:csv|tsv)?\s*/i, "")
		.replace(/\s*```$/i, "")
		.trim();
}

async function saveDocument(
	kind: StudioFileKind,
	title: string,
	plan: { markdown?: string; csv?: string; svg?: string; structured?: DeckSpec | SheetSpec[] | null },
): Promise<string> {
	const markdown = (plan.markdown || title).trim();
	const extension = `.${KIND_EXT[kind]}`;
	const normalizedTitle = title.replace(/[\\/:*?"<>|]+/g, "_").trim();
	const baseTitle = normalizedTitle.toLowerCase().endsWith(extension) ? normalizedTitle.slice(0, -extension.length) : normalizedTitle;
	const safeTitle = baseTitle.slice(0, 50) || "file";

	if (kind === "pdf") {
		if (!(await exportToPdf(markdown, safeTitle))) throw new Error("The PDF could not be generated. Please try again.");
		return `${safeTitle}.pdf`;
	}

	if (kind === "docx") {
		if (!(await exportToWordDocx(markdown, safeTitle))) throw new Error("The Word document could not be generated. Please try again.");
		return `${safeTitle}.docx`;
	}

	if (kind === "pptx") {
		const deck = plan.structured && !Array.isArray(plan.structured) ? plan.structured : deckFromMarkdown(plan.markdown || "", title);
		if (!(await exportToPptx(deck, safeTitle))) throw new Error("The PowerPoint could not be generated. Please try again.");
		return `${safeTitle}.pptx`;
	}

	if (kind === "png" || kind === "jpg") {
		const svg = safeSvg(plan.svg || plan.markdown || "");
		if (!svg) throw new Error("The model did not return a valid image (SVG). Please try again.");
		if (!(await exportSvgAsImage(svg, safeTitle, kind))) throw new Error("The image could not be rendered. Please try again.");
		return `${safeTitle}.${kind}`;
	}

	if (kind === "xlsx") {
		if (Array.isArray(plan.structured) && plan.structured.length) {
			if (!(await exportToExcelSheets(plan.structured, safeTitle)))
				throw new Error("The Excel file could not be generated. Please try again.");
			return `${safeTitle}.xlsx`;
		}
		if (!(await exportToExcel(plan.csv || markdown, safeTitle)))
			throw new Error("The Excel file could not be generated. Please try again.");
		return `${safeTitle}.xlsx`;
	}

	const filename = `${safeTitle}.${KIND_EXT[kind]}`;

	if (kind === "svg") {
		const svg = safeSvg(plan.svg || plan.markdown || "");
		if (!svg) throw new Error("The model did not return a valid SVG.");
		triggerBlobDownload(new Blob([svg], { type: "image/svg+xml" }), filename);
		return filename;
	}

	let body = markdown;
	let type = "text/plain";

	if (kind === "json") {
		body = cleanJsonContent(plan.markdown || "{}");
		type = "application/json";
	} else if (kind === "html") {
		body = cleanHtmlContent(plan.markdown || "");
		type = "text/html";
	} else if (kind === "csv") {
		body = cleanCsvContent(plan.csv || plan.markdown || "");
		type = "text/csv";
	} else if (kind === "md") {
		type = "text/markdown";
	}

	triggerBlobDownload(new Blob([body], { type: `${type};charset=utf-8` }), filename);
	return filename;
}

const FOLLOW_REQUEST =
	"Follow the user's request exactly: their topic, audience, tone, language, length, number of pages / slides / rows, sections, colours and any data they gave. " +
	"Use facts from the conversation and attached files when relevant. Never return a generic template or placeholder text like 'Lorem ipsum' or '[Your text]'.";

/** Format-specific instructions so the file is shaped by the request (ChatGPT / Claude style). */
export function studioSystemPrompt(kind: StudioFileKind, revising: boolean): string {
	const edit = revising
		? "This is an EDIT of an existing file. Apply every requested change and return the COMPLETE updated file in the same JSON shape. Keep everything the user did not ask to change."
		: "";
	const json = "Return ONE JSON object and nothing else - no prose, no code fences.";
	let shape: string;
	switch (kind) {
		case "pptx":
			shape =
				'{"title":"file name","subtitle":"","theme":{"primary":"#1F3A5F","accent":"#E07A2E","background":"#FFFFFF","font":"Calibri"},' +
				'"slides":[{"layout":"title|section|bullets|two-column|table|quote|image|closing","title":"","subtitle":"","bullets":["point","  - sub point"],' +
				'"left":{"heading":"","bullets":[]},"right":{"heading":"","bullets":[]},"table":{"headers":[],"rows":[[]]},"quote":"","svg":"","imagePrompt":"","notes":"speaker notes"}]}. ' +
				"Make a real presentation: a title slide first, then one idea per slide with 3-6 concise bullets, use two-column / table / section / quote layouts where they fit, finish with a summary or closing slide, and write speaker notes for every slide. " +
				"Use exactly the slide count the user asked for (default 8-12). Pick theme colours that suit the topic or the colours the user named. " +
				"If the user asks for pictures, illustrations, or visual assets, set imagePrompt on up to 4 relevant slides with a detailed, slide-ready visual description; use SVG for charts and diagrams only. Keep slide text outside images so it stays editable.";
			break;
		case "xlsx":
			shape =
				'{"title":"file name","sheets":[{"name":"Sheet name","rows":[["Header A","Header B"],["text",123.5],["Total","=SUM(B2:B10)"]],"widths":[24,14]}]}. ' +
				"Row 1 of each sheet is the header. Put numbers as JSON numbers (not strings), dates as YYYY-MM-DD, and use Excel formulas starting with '=' for totals / averages / calculations the user wants. " +
				"Split different datasets into separate named sheets (e.g. Data, Summary). Produce every row the user asked for - never truncate with '...'.";
			break;
		case "csv":
			shape = '{"title":"file name","csv":"header1,header2\nvalue,value"}. Every row requested, RFC-4180 quoting.';
			break;
		case "png":
		case "jpg":
		case "svg":
			shape =
				"{\"title\":\"file name\",\"svg\":\"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1200 800' width='1200' height='800'>...</svg>\"}. " +
				"Draw the image the user described as rich vector art: shapes, gradients, icons built from paths, real labels and text, legible fonts, balanced layout. " +
				"For charts / diagrams / flowcharts draw the actual data and connections. No <script>, no external images or fonts.";
			break;
		case "html":
			shape = '{"title":"file name","content":"<!doctype html>... complete self-contained page with inline CSS"}.';
			break;
		case "json":
			shape = '{"title":"file name","content":"the JSON document as a string"}.';
			break;
		default:
			shape =
				'{"title":"file name","content":"the complete document in Markdown"}. ' +
				"Structure it like a finished professional document: a # title, ## / ### section headings, short paragraphs, bullet and numbered lists, " +
				"markdown tables for any tabular data, **bold** key terms. Match the document type the user asked for (letter, report, resume, invoice, proposal, notes, contract...).";
	}
	return [json, `Shape: ${shape}`, FOLLOW_REQUEST, edit].filter(Boolean).join(" ");
}

/** Human preview for the side panel (deck outline / first sheet / markdown). */
export function studioPreview(
	kind: StudioFileKind,
	structured: DeckSpec | SheetSpec[] | null,
	markdown: string,
	csv: string,
): { markdown: string; csv: string } {
	if (kind === "pptx" && structured && !Array.isArray(structured)) {
		const lines: string[] = [];
		structured.slides.forEach((sl, i) => {
			lines.push(`## Slide ${i + 1}: ${sl.title || ""}`);
			if (sl.subtitle) lines.push(`*${sl.subtitle}*`);
			for (const b of sl.bullets || []) lines.push(`- ${typeof b === "string" ? b.trim().replace(/^[-*]\s*/, "") : b.text}`);
			for (const side of [sl.left, sl.right]) {
				if (!side) continue;
				if (side.heading) lines.push(`**${side.heading}**`);
				for (const b of side.bullets || []) lines.push(`- ${b}`);
			}
			if (sl.table?.rows?.length) {
				const h = sl.table.headers || sl.table.rows[0].map((_, c) => `Col ${c + 1}`);
				lines.push(`| ${h.join(" | ")} |`, `| ${h.map(() => "---").join(" | ")} |`);
				for (const r of sl.table.rows) lines.push(`| ${r.map((c) => String(c ?? "")).join(" | ")} |`);
			}
			if (sl.quote) lines.push(`> ${sl.quote}`);
			if (sl.notes) lines.push(`> _Notes:_ ${sl.notes}`);
			lines.push("");
		});
		return { markdown: lines.join("\n"), csv: "" };
	}
	if (kind === "xlsx" && Array.isArray(structured) && structured.length) {
		const q = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
		const first = structured[0].rows.map((r) => r.map(q).join(",")).join("\n");
		return { markdown: structured.map((sh) => `Sheet: ${sh.name || ""} (${sh.rows.length} rows)`).join("\n"), csv: first };
	}
	return { markdown, csv };
}

export async function runDocumentStudio(opts: {
	kind: StudioFileKind;
	instruction: string;
	context: string;
	revise?: boolean;
	requireSandbox?: boolean;
	previous?: LastFile | null;
	askModel?: (system: string, user: string) => Promise<string>;
	sandbox?: (args: {
		kind: StudioFileKind;
		system: string;
		user: string;
		instruction: string;
		previous?: LastFile | null;
	}) => Promise<SandboxFileResult | null>;
	generateFile?: (args: {
		kind: StudioFileKind;
		instruction: string;
		context: string;
		previous?: LastFile | null;
	}) => Promise<BackendFileResult>;
	enrichDeck?: (deck: DeckSpec) => Promise<DeckSpec>;
}): Promise<string> {
	const titleGuess = opts.instruction.replace(/\s+/g, " ").slice(0, 48) || "Document";
	emitStudio({
		phase: "open",
		title: `Writing ${KIND_EXT[opts.kind]}`,
		kind: opts.kind,
		language: opts.kind === "html" ? "html" : opts.kind === "svg" ? "svg" : opts.kind === "json" ? "json" : "markdown",
		code: "",
		log: "Preparing the file content…",
	});
	if (opts.generateFile) {
		emitStudio({ phase: "run", title: titleGuess, kind: opts.kind, log: "Creating and checking the file…" });
		try {
			const result = await opts.generateFile({
				kind: opts.kind,
				instruction: opts.instruction,
				context: opts.context,
				previous: opts.previous,
			});
			const title = result.filename.replace(/\.[^/.]+$/, "") || titleGuess;
			rememberFile({
				kind: opts.kind,
				title,
				filename: result.filename,
				markdown: result.summary || opts.instruction,
				csv: "",
				artifactId: result.artifactId,
				libraryFileId: result.libraryFileId,
				libraryError: result.libraryError,
				downloadUrl: result.downloadUrl,
			});
			emitStudio({
				phase: "done",
				title: result.filename,
				kind: opts.kind,
				downloadUrl: result.downloadUrl,
				libraryFileId: result.libraryFileId,
				libraryError: result.libraryError,
				log: result.libraryFileId ? "File is ready to download and saved in Files." : result.libraryError || "File is ready to download.",
			});
			return result.filename;
		} catch (error) {
			const message = error instanceof Error ? error.message : String(error);
			emitStudio({ phase: "error", log: message });
			throw error;
		}
	}

	const revising = Boolean(
		opts.revise &&
		(opts.previous?.markdown || opts.previous?.csv || opts.previous?.json || opts.previous?.sandbox || opts.previous?.artifactId),
	);
	const system = studioSystemPrompt(opts.kind, revising);

	const user = [
		`Target file type: ${opts.kind}`,
		`Request: ${opts.instruction}`,
		revising ? `Current file title: ${opts.previous?.title || ""}` : "",
		revising && opts.previous?.sandbox ? `Current sandbox file: ${opts.previous.sandbox.filename}` : "",
		revising ? `Current document content:\n${opts.previous?.markdown || ""}` : "",
		revising && opts.previous?.csv ? `Current spreadsheet CSV:\n${opts.previous.csv}` : "",
		revising && opts.previous?.json ? `Current structured file JSON (edit this):\n${opts.previous.json}` : "",
		`Conversation Context:\n${opts.context || "(none)"}`,
	]
		.filter(Boolean)
		.join("\n\n");

	let sandboxFailure = "";
	let sandboxSucceeded = false;
	if (opts.sandbox) {
		try {
			const result = await opts.sandbox({
				kind: opts.kind,
				system,
				user,
				instruction: opts.instruction,
				previous: opts.previous,
			});
			if (result) {
				const filename = result.filename || `${sanitizeFilenameBase(result.artifact.filename) || titleGuess}.${KIND_EXT[opts.kind]}`;
				triggerBlobDownload(result.blob, filename);
				if (opts.kind === "pdf" && typeof window !== "undefined") {
					window.dispatchEvent(
						new CustomEvent("prompt-repo:pdf-preview", { detail: { blob: result.blob, title: result.artifact.filename, filename } }),
					);
				}
				rememberFile({
					kind: opts.kind,
					title: result.artifact.filename.replace(/\.[^/.]+$/, "") || titleGuess,
					markdown: result.summary || opts.instruction,
					csv: "",
					sandbox: { ...result.artifact, filename },
				});
				emitStudio({
					phase: "run",
					title: result.artifact.filename,
					kind: opts.kind,
					previewMarkdown: result.summary || "File generated and checked in the provider sandbox.",
					log: "Checking the generated file…",
				});
				emitStudio({ phase: "done", title: filename, log: `Sandbox generated ${filename}` });
				sandboxSucceeded = true;
				return filename;
			}
		} catch (error) {
			if (isAbortError(error)) throw error;
			const message = error instanceof Error ? error.message : String(error);
			sandboxFailure = message;
			emitStudio({
				phase: "code",
				log: `${opts.requireSandbox ? "Sandbox unavailable; exact file editing stopped." : "Sandbox unavailable; using the built-in file generator."} ${message}`,
			});
		}
	}
	if (opts.requireSandbox && !sandboxSucceeded) {
		throw new Error(
			`This edit needs the original uploaded file in a provider code workspace, but that workspace could not complete it${sandboxFailure ? `: ${sandboxFailure}` : "."} No rebuilt copy was created, so the uploaded file's layout and content are not silently replaced. Please retry with a provider/model that supports code execution.`,
		);
	}
	if (opts.revise && opts.previous?.sandbox) {
		throw new Error(
			`The original ${opts.previous.sandbox.filename} file could not be reopened in the provider workspace${sandboxFailure ? `: ${sandboxFailure}` : "."} The original file was left unchanged. Please retry while its provider workspace is available.`,
		);
	}
	if (!opts.askModel) {
		throw new Error("The backend file service is unavailable. No browser generated copy was created.");
	}
	const askModel = opts.askModel;

	let code = "";
	let pulled = { title: "", body: "", csv: "", svg: "" };
	let structured: DeckSpec | SheetSpec[] | null = null;
	let generationError: unknown;
	const hasContent = () => Boolean(pulled.body || pulled.csv || pulled.svg || structured);

	try {
		code = (await askModel(system, user)).trim();
		structured = structuredFromModel(code, opts.kind);
		pulled = documentFromModel(code, opts.kind);
		if (structured && !pulled.title) pulled.title = String(parseJsonLoose(code)?.title || "");
		if (!hasContent()) {
			code = (
				await askModel("Return only the JSON object with title and content. content is the complete finished document.", user)
			).trim();
			structured = structuredFromModel(code, opts.kind);
			pulled = documentFromModel(code, opts.kind);
		}
	} catch (error) {
		if (isAbortError(error)) throw error;
		generationError = error;
		code = "";
	}

	if (!hasContent() && revising && opts.previous) {
		pulled = {
			title: opts.previous.title,
			body: opts.previous.markdown,
			csv: opts.previous.csv,
			svg: "",
		};
	}

	if (!hasContent()) {
		if (generationError) {
			const reason = generationError instanceof Error ? generationError.message : String(generationError);
			throw new Error(`The file content could not be generated: ${reason}`);
		}
		throw new Error("The model did not return usable file content. Please try again or make the request more specific.");
	}
	if (opts.kind === "pptx" && structured && !Array.isArray(structured) && opts.enrichDeck) {
		try {
			structured = await opts.enrichDeck(structured);
		} catch (error) {
			if (isAbortError(error)) throw error;
			emitStudio({ phase: "code", log: "Some picture generation was unavailable; continuing with the slide content." });
		}
	}

	if (!code) {
		code = JSON.stringify(
			{
				title: pulled.title || titleGuess,
				content: pulled.body,
				csv: pulled.csv,
				svg: pulled.svg,
			},
			null,
			2,
		);
	}

	let shown = "";
	const lines = code.split("\n");
	for (let i = 0; i < lines.length; i++) {
		shown += (shown ? "\n" : "") + lines[i];
		if (i % 4 === 0 || i === lines.length - 1) {
			emitStudio({
				phase: "code",
				language: "json",
				code: shown,
				log: revising ? "Writing file changes…" : "Writing file content…",
			});
			await sleep(35);
		}
	}

	const plan = {
		title: pulled.title || titleGuess,
		markdown: pulled.body || (structured ? "" : opts.instruction),
		csv: pulled.csv,
		svg: pulled.svg,
		structured,
	};

	const preview = studioPreview(opts.kind, structured, plan.markdown, plan.csv);
	emitStudio({
		phase: "run",
		title: plan.title,
		kind: opts.kind,
		code,
		previewMarkdown: preview.markdown,
		previewCsv: preview.csv,
		previewHtml: opts.kind === "html" ? plan.markdown : undefined,
		previewSvg: opts.kind === "svg" || opts.kind === "png" || opts.kind === "jpg" ? plan.svg : undefined,
		log: revising ? "Saving updated file…" : "Generating file…",
	});

	const filename = await saveDocument(opts.kind, plan.title || "Document", plan);

	const rememberedStructured =
		structured && !Array.isArray(structured)
			? { ...structured, slides: structured.slides.map((slide) => ({ ...slide, imageData: undefined })) }
			: structured;
	const structuredSummary = Array.isArray(structured)
		? structured.map((sheet, index) => `Sheet ${index + 1}: ${sheet.name || "Untitled"} (${sheet.rows.length} rows)`).join("\n")
		: structured?.slides.map((slide, index) => `Slide ${index + 1}: ${slide.title || "Untitled"}`).join("\n") || "";
	rememberFile({
		kind: opts.kind,
		title: plan.title || "Document",
		markdown: plan.markdown || structuredSummary,
		csv: plan.csv,
		json: rememberedStructured ? JSON.stringify(rememberedStructured) : undefined,
	});

	emitStudio({ phase: "done", title: filename, code, log: `Saved ${filename}` });
	return filename;
}
