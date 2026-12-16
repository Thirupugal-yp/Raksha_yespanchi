/** Client-side preview helpers for Browser AI attachment viewer. */

import pdfjsWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import DOMPurify from "dompurify";

export type AttachmentPreviewKind = "pdf" | "image" | "html" | "text" | "unsupported";

export type AttachmentSheetPreview = {
	name: string;
	html: string;
	rowCount: number;
};

export type AttachmentPreviewResult = {
	kind: AttachmentPreviewKind;
	blobUrl?: string;
	html?: string;
	text?: string;
	/** Multi-sheet workbooks — UI can switch / show all. */
	sheets?: AttachmentSheetPreview[];
	/** True when CSV/XLSX was capped for first paint. */
	truncated?: boolean;
	totalRows?: number;
};

const CSV_PREVIEW_ROWS = 200;
const CSV_SHOW_ALL_MAX = 5000;
const XLSX_PREVIEW_ROWS = 200;
const XLSX_SHOW_ALL_MAX = 5000;

/** Heuristic: distinguish readable extracted text from PDF-binary regex garbage. */
export function isReadableExtractedText(text: string): boolean {
	const t = (text || "").trim();
	if (t.length < 6) return false;

	const letters = (t.match(/[A-Za-z\u00C0-\u024F\u0900-\u097F\u0B80-\u0BFF]/g) || []).length;
	const digits = (t.match(/[0-9]/g) || []).length;
	const spaces = (t.match(/\s/g) || []).length;
	const printable = (t.match(/[\x20-\x7E\u00A0-\uFFFF]/g) || []).length;
	const ratio = printable / t.length;

	if (ratio < 0.75) return false;
	if (letters + digits < Math.min(12, t.length * 0.08)) return false;

	if (/[@#^*]{4,}/.test(t)) return false;
	if (/[^\w\s.,!?;:'"()\-–—/\\[\]{}%$&+=<>@#^*|`~]{10,}/.test(t)) return false;

	if (t.length > 40 && spaces < 2 && letters > 30) return false;
	if (t.startsWith("[null,") || t.startsWith("f.req=") || t.startsWith("[[[") || t.includes("/contrib service")) {
		return false;
	}

	return true;
}

/** Pick the best readable extracted text from multiple sources (client PDF parse preferred over bad metadata). */
export function pickBestExtractedText(...sources: Array<string | undefined | null>): string {
	const candidates = sources.map((s) => (s || "").trim()).filter(Boolean);
	if (!candidates.length) return "";

	const readable = candidates.filter(isReadableExtractedText);
	if (readable.length) {
		return readable.reduce((best, cur) => (cur.length > best.length ? cur : best));
	}
	return candidates.reduce((best, cur) => (cur.length > best.length ? cur : best));
}

export function attachmentExt(name?: string, contentType?: string): string {
	const n = (name || "").toLowerCase();
	const dot = n.lastIndexOf(".");
	if (dot >= 0) return n.slice(dot);
	const ct = (contentType || "").toLowerCase();
	if (ct.includes("pdf")) return ".pdf";
	if (ct.includes("png")) return ".png";
	if (ct.includes("jpeg") || ct.includes("jpg")) return ".jpg";
	if (ct.includes("gif")) return ".gif";
	if (ct.includes("webp")) return ".webp";
	if (ct.includes("wordprocessingml") || ct.includes("msword")) return ".docx";
	if (ct.includes("spreadsheetml") || ct.includes("excel")) return ".xlsx";
	if (ct.includes("presentationml")) return ".pptx";
	if (ct.includes("powerpoint")) return ".ppt";
	if (ct.includes("text/plain")) return ".txt";
	if (ct.includes("csv")) return ".csv";
	if (ct.includes("json")) return ".json";
	return "";
}

const IMAGE_EXTS = new Set([
	".png", ".jpg", ".jpeg", ".jpe", ".webp", ".gif", ".bmp", ".dib", ".svg",
	".ico", ".cur", ".tif", ".tiff", ".avif", ".heic", ".heif", ".jxl",
]);

const TEXT_CODE_EXTS = new Set([
	".txt", ".text", ".md", ".markdown", ".mdown", ".rst", ".tex", ".latex", ".rtf",
	".json", ".jsonl", ".ndjson", ".jsonc", ".xml", ".html", ".htm", ".xhtml",
	".yaml", ".yml", ".toml", ".ini", ".env", ".conf", ".config", ".cfg", ".properties",
	".editorconfig", ".map", ".proto", ".graphql", ".gql", ".sql", ".sh", ".bash",
	".zsh", ".fish", ".ps1", ".psm1", ".psd1", ".bat", ".cmd", ".py", ".pyw", ".pyi",
	".pyx", ".jsx", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".java",
	".go", ".rs", ".rlib", ".c", ".h", ".cpp", ".hpp", ".cc", ".cxx", ".hh", ".hxx",
	".cs", ".csx", ".fs", ".fsi", ".fsx", ".php", ".phtml", ".phar", ".rb", ".rake",
	".gemspec", ".swift", ".kt", ".kts", ".dart", ".scala", ".sc", ".r", ".rmd",
	".m", ".mlx", ".jl", ".pl", ".pm", ".t", ".lua", ".asm", ".s", ".f", ".for",
	".f90", ".f95", ".cbl", ".cob", ".cpy", ".mm", ".ex", ".exs", ".erl", ".hrl",
	".hs", ".lhs", ".clj", ".cljs", ".cljc", ".edn", ".lisp", ".lsp", ".cl", ".pro",
	".sol", ".wat", ".wasm", ".vue", ".svelte", ".aspx", ".ascx", ".cshtml", ".razor",
	".manifest", ".webmanifest", ".tf", ".tfvars", ".tfstate", ".j2", ".jinja",
	".jinja2", ".cmake", ".gradle", ".pom", ".sln", ".slnx", ".csproj", ".vcxproj",
	".fsproj", ".lock", ".diff", ".patch", ".log", ".csv", ".tsv", ".svg", ".srt",
	".vtt", ".ass", ".ssa", ".ttml", ".dfxp", ".prompt", ".dvc", ".pem", ".crt",
	".cer", ".cert", ".csr", ".key", ".pub", ".asc", ".sig", ".sha256", ".sha512",
	".md5", ".sha1", ".spdx", ".gpg", ".pgp", ".eml", ".vcf", ".ics", ".ical",
	".obj", ".stl", ".gcode", ".nc", ".tap", ".scad", ".dxf", ".step", ".stp",
	".iges", ".igs", ".kicad_sch", ".kicad_pcb", ".gbr", ".ger", ".gtl", ".gbl",
	".brd", ".sch", ".geojson", ".kml", ".gpx", ".tab", ".mif", ".mid", ".topojson",
	".wkt", ".prj", ".osm", ".reg", ".service", ".socket", ".timer", ".cron", ".plist",
	".bib", ".ris", ".rdf", ".fa", ".fasta", ".fna", ".fq", ".fastq", ".sam", ".cif",
	".qmd", ".nb", ".wl", ".edi", ".x12", ".hlsl", ".glsl", ".shader", ".po", ".pot",
	".mo", ".xliff", ".xlf", ".strings", ".stringsdict", ".arb", ".rc", ".res",
	".storyboard", ".xib", ".har", ".warc", ".mhtml", ".mht", ".fb2", ".x_t", ".x_b",
	".lvproj", ".slx", ".mdl", ".cnc", ".stpnc", ".schdoc", ".pcbdoc", ".logicx",
	".fcpxml", ".usda", ".x3d", ".x3dv", ".wrl", ".unity", ".godot", ".tscn", ".tres",
	".enl", ".enlx", ".ofx", ".qfx", ".qif", ".sfz", ".lottie", ".m3u8", ".mpd", ".m4s",
	".dockerfile", ".makefile", ".gitignore", ".npmrc",
]);

export function classifyAttachmentPreview(name?: string, contentType?: string): AttachmentPreviewKind {
	const ext = attachmentExt(name, contentType);
	const ct = (contentType || "").toLowerCase();
	if (ct.startsWith("image/") || IMAGE_EXTS.has(ext)) return "image";
	if (ct.includes("pdf") || ext === ".pdf") return "pdf";
	if (ext === ".docx" || ct.includes("wordprocessingml")) return "html";
	if ([".xlsx", ".xls", ".csv"].includes(ext) || ct.includes("spreadsheetml") || ct.includes("csv")) return "html";
	// Must come before the generic "xml" text check: the PPTX MIME type contains "xml".
	if ([".pptx", ".pptm", ".ppsx", ".potx"].includes(ext) || ct.includes("presentationml")) return "html";
	if ([".ppt", ".pps", ".pot"].includes(ext) || ct.includes("powerpoint")) return "unsupported";
	if (ct.startsWith("text/") || ct.includes("json") || ct.includes("xml") || ct.includes("yaml") || TEXT_CODE_EXTS.has(ext)) return "text";
	return "unsupported";
}

function escapeHtml(s: string): string {
	return s
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;");
}

/** Strip script/handlers from mammoth / sheet HTML before dangerouslySetInnerHTML using DOMPurify. */
export function sanitizePreviewHtml(html: string): string {
	if (!html) return "";
	return DOMPurify.sanitize(html, {
		USE_PROFILES: { html: true },
		ADD_ATTR: ["target"],
	});
}

function csvRowsToHtml(rows: string[]): string {
	const table = rows
		.map((row, i) => {
			const cells = row.split(",").map((c) => `<td class="border border-border px-2 py-1 text-xs">${escapeHtml(c)}</td>`);
			return `<tr class="${i === 0 ? "bg-muted/40 font-medium" : ""}">${cells.join("")}</tr>`;
		})
		.join("");
	return `<div class="overflow-auto"><table class="w-full border-collapse">${table}</table></div>`;
}

function sheetAoAToHtml(aoa: unknown[][], maxRows: number): { html: string; rowCount: number; truncated: boolean } {
	const total = aoa.length;
	const slice = aoa.slice(0, maxRows);
	const rowsHtml = slice
		.map((row, i) => {
			const cells = (row as unknown[]).map(
				(c) => `<td class="border border-border px-2 py-1 text-xs">${escapeHtml(c == null ? "" : String(c))}</td>`,
			);
			return `<tr class="${i === 0 ? "bg-muted/40 font-medium" : ""}">${cells.join("")}</tr>`;
		})
		.join("");
	return {
		html: `<div class="overflow-auto"><table class="w-full border-collapse">${rowsHtml}</table></div>`,
		rowCount: total,
		truncated: total > maxRows,
	};
}

let pdfjsReady: Promise<typeof import("pdfjs-dist")> | null = null;

async function getPdfJs() {
	if (!pdfjsReady) {
		pdfjsReady = import("pdfjs-dist").then((pdfjs) => {
			pdfjs.GlobalWorkerOptions.workerSrc = pdfjsWorker;
			return pdfjs;
		});
	}
	return pdfjsReady;
}

async function extractPdfText(bytes: Uint8Array): Promise<string> {
	try {
		const pdfjs = await getPdfJs();
		const doc = await pdfjs.getDocument({ data: bytes.slice() }).promise;
		const parts: string[] = [];
		const maxPages = Math.min(doc.numPages, 50);
		for (let i = 1; i <= maxPages; i++) {
			const page = await doc.getPage(i);
			const content = await page.getTextContent();
			const line = content.items
				.map((item) => ("str" in item ? item.str : ""))
				.join(" ")
				.replace(/\s+/g, " ")
				.trim();
			if (line) parts.push(line);
		}
		return parts.join("\n\n").trim().slice(0, 50_000);
	} catch {
		return "";
	}
}

const PPTX_MAX_SLIDES = 60;
const PPTX_MAX_IMAGES_PER_SLIDE = 4;
const PPTX_MAX_IMAGE_BYTES = 3 * 1024 * 1024;
const PPTX_IMAGE_MIME: Record<string, string> = {
	png: "image/png",
	jpg: "image/jpeg",
	jpeg: "image/jpeg",
	gif: "image/gif",
	bmp: "image/bmp",
	webp: "image/webp",
	svg: "image/svg+xml",
};

function isZipBytes(bytes: Uint8Array): boolean {
	return bytes.length >= 4 && bytes[0] === 0x50 && bytes[1] === 0x4b && bytes[2] === 0x03 && bytes[3] === 0x04;
}

function slideNumber(path: string): number {
	const m = path.match(/(\d+)\.xml$/);
	return m ? parseInt(m[1], 10) : 0;
}

/** Paragraph texts of one slide XML (a:p → joined a:t runs). */
function pptxSlideParagraphs(xml: string): string[] {
	const doc = new DOMParser().parseFromString(xml, "application/xml");
	const out: string[] = [];
	const paras = doc.getElementsByTagNameNS("*", "p");
	for (let i = 0; i < paras.length; i++) {
		const p = paras[i];
		// Only DrawingML paragraphs (a:p), not other "p" elements.
		if (p.namespaceURI && !p.namespaceURI.includes("drawingml")) continue;
		const runs = p.getElementsByTagNameNS("*", "t");
		let line = "";
		for (let j = 0; j < runs.length; j++) line += runs[j].textContent || "";
		line = line.replace(/\s+/g, " ").trim();
		if (line) out.push(line);
	}
	return out;
}

/** Image targets (zip paths) referenced by one slide via its .rels file. */
function pptxSlideImagePaths(relsXml: string): string[] {
	const doc = new DOMParser().parseFromString(relsXml, "application/xml");
	const rels = doc.getElementsByTagName("Relationship");
	const out: string[] = [];
	for (let i = 0; i < rels.length; i++) {
		const type = rels[i].getAttribute("Type") || "";
		const target = rels[i].getAttribute("Target") || "";
		if (!type.endsWith("/image") || !target || rels[i].getAttribute("TargetMode") === "External") continue;
		// Targets are relative to ppt/slides/ (e.g. ../media/image1.png).
		const parts = ("ppt/slides/" + target).split("/");
		const norm: string[] = [];
		for (const part of parts) {
			if (part === "..") norm.pop();
			else if (part && part !== ".") norm.push(part);
		}
		out.push(norm.join("/"));
	}
	return out;
}

const ZIP_LISTING_HEADER = " file(s) in this ZIP:";

/** True for the Preview tab's list of member names, which is not text extracted from the files. */
export function isZipListingText(text?: string | null): boolean {
	return /^\d+ file\(s\) in this ZIP:/.test((text || "").trim());
}

/** List what is inside a .zip; the members' text is on the Extracted text tab. */
async function buildZipListing(buf: ArrayBuffer): Promise<AttachmentPreviewResult> {
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	const JSZipMod: any = await import("jszip");
	const JSZip = JSZipMod.default ?? JSZipMod;
	const zip = await JSZip.loadAsync(buf);
	const names = Object.keys(zip.files).filter(
		(n) => !zip.files[n].dir && !n.startsWith("__MACOSX/") && !n.endsWith(".DS_Store"),
	);
	return { kind: "text", text: `${names.length}${ZIP_LISTING_HEADER}\n\n${names.join("\n")}`, totalRows: names.length };
}

async function buildPptxPreview(buf: ArrayBuffer, showAll: boolean): Promise<AttachmentPreviewResult> {
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	const JSZipMod: any = await import("jszip");
	const JSZip = JSZipMod.default ?? JSZipMod;
	const zip = await JSZip.loadAsync(buf);
	const slidePaths = Object.keys(zip.files)
		.filter((p) => /^ppt\/slides\/slide\d+\.xml$/i.test(p))
		.sort((a, b) => slideNumber(a) - slideNumber(b));
	if (slidePaths.length === 0) {
		return { kind: "html", html: `<p class="text-sm text-muted-foreground">Presentation has no slides.</p>` };
	}
	const limit = showAll ? slidePaths.length : Math.min(slidePaths.length, PPTX_MAX_SLIDES);
	const cards: string[] = [];
	const textParts: string[] = [];
	for (let idx = 0; idx < limit; idx++) {
		const path = slidePaths[idx];
		const num = slideNumber(path) || idx + 1;
		const xml: string = await zip.file(path).async("string");
		const paras = pptxSlideParagraphs(xml);
		const [title, ...body] = paras;
		if (paras.length) textParts.push(`Slide ${num}\n${paras.join("\n")}`);

		const images: string[] = [];
		const relsPath = path.replace(/^ppt\/slides\//, "ppt/slides/_rels/") + ".rels";
		const relsFile = zip.file(relsPath);
		if (relsFile) {
			const imgPaths = pptxSlideImagePaths(await relsFile.async("string"));
			for (const imgPath of imgPaths.slice(0, PPTX_MAX_IMAGES_PER_SLIDE)) {
				const f = zip.file(imgPath);
				const ext = imgPath.split(".").pop()?.toLowerCase() || "";
				const mime = PPTX_IMAGE_MIME[ext];
				if (!f || !mime) continue;
				const b64: string = await f.async("base64");
				if (b64.length * 0.75 > PPTX_MAX_IMAGE_BYTES) continue;
				images.push(
					`<img src="data:${mime};base64,${b64}" alt="Slide ${num} image" style="max-height:180px;max-width:100%;object-fit:contain;border-radius:4px;" />`,
				);
			}
		}

		cards.push(`<section style="border:1px solid var(--border);border-radius:8px;padding:12px;margin-bottom:12px;">
			<p style="font-size:10px;text-transform:uppercase;letter-spacing:.05em;opacity:.6;margin:0 0 6px;">Slide ${num}</p>
			${title ? `<h3 style="font-size:15px;font-weight:600;margin:0 0 8px;">${escapeHtml(title)}</h3>` : ""}
			${body.length ? `<ul style="margin:0 0 8px 18px;padding:0;list-style:disc;font-size:13px;line-height:1.5;">${body.map((l) => `<li>${escapeHtml(l)}</li>`).join("")}</ul>` : ""}
			${!paras.length && !images.length ? `<p style="font-size:12px;opacity:.6;margin:0;">(No text on this slide)</p>` : ""}
			${images.length ? `<div style="display:flex;flex-wrap:wrap;gap:8px;">${images.join("")}</div>` : ""}
		</section>`);
	}
	const truncated = limit < slidePaths.length;
	const header = `<p class="text-[11px] text-muted-foreground mb-2">${slidePaths.length} slide${slidePaths.length === 1 ? "" : "s"}${
		truncated ? ` · showing first ${limit} (Show all available)` : ""
	}</p>`;
	return {
		kind: "html",
		html: sanitizePreviewHtml(`<div class="text-sm">${header}${cards.join("")}</div>`),
		text: textParts.join("\n\n").trim() || undefined,
		truncated,
		totalRows: slidePaths.length,
	};
}

export type BuildAttachmentPreviewOptions = {
	/** When true, expand CSV/XLSX up to SHOW_ALL_MAX rows and include every sheet. */
	showAll?: boolean;
};

export async function buildAttachmentPreview(
	blob: Blob,
	name?: string,
	contentType?: string,
	options?: BuildAttachmentPreviewOptions,
): Promise<AttachmentPreviewResult> {
	const showAll = !!options?.showAll;
	const csvLimit = showAll ? CSV_SHOW_ALL_MAX : CSV_PREVIEW_ROWS;
	const xlsxLimit = showAll ? XLSX_SHOW_ALL_MAX : XLSX_PREVIEW_ROWS;

	const buf = await blob.arrayBuffer();
	const bytes = new Uint8Array(buf);
	if (bytes.length === 0) {
		return { kind: "text", text: "File is empty — no bytes were stored for this log." };
	}
	const head = new TextDecoder("utf-8", { fatal: false }).decode(bytes.slice(0, 16));
	let i = 0;
	while (i < bytes.length && (bytes[i] === 0x20 || bytes[i] === 0x09 || bytes[i] === 0x0a || bytes[i] === 0x0d)) i++;
	const first = i < bytes.length ? bytes[i] : 0;
	const ascii = (from: number, to: number) =>
		bytes.length >= to ? String.fromCharCode(...bytes.slice(from, to)) : "";
	const sniffedType =
		bytes.length >= 5 && head.startsWith("%PDF-")
			? "application/pdf"
			: bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff
				? "image/jpeg"
				: bytes.length >= 8 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47
					? "image/png"
					: ascii(0, 6) === "GIF87a" || ascii(0, 6) === "GIF89a"
						? "image/gif"
						: ascii(0, 4) === "RIFF" && ascii(8, 12) === "WEBP"
							? "image/webp"
							: ascii(0, 2) === "BM" && bytes.length >= 26
								? "image/bmp"
								: "";

	// Name says image (.png/.jpg...) but the bytes are not an image: never render a broken <img>.
	const nameSaysImage = classifyAttachmentPreview(name, contentType || blob.type) === "image";
	if (!sniffedType && nameSaysImage) {
		return {
			kind: "text",
			text:
				`This file is stored as "${name ?? "attachment"}", but the bytes are not a readable image ` +
				`(the original capture was not saved correctly).\n` +
				`Use Download to get the stored file.`,
		};
	}

	const kind = sniffedType.includes("pdf")
		? "pdf"
		: sniffedType.startsWith("image/")
			? "image"
			: classifyAttachmentPreview(name, sniffedType || contentType || blob.type);
	const ext = attachmentExt(name, sniffedType || contentType || blob.type);
	const typedBlob = sniffedType
		? new Blob([buf], { type: sniffedType })
		: new Blob([buf], { type: blob.type || contentType || "application/octet-stream" });

	const looksJson = first === 0x7b || first === 0x5b;
	// A real .json / .log / source file may start with { or [: show it as the file it is.
	const isBinaryName = kind === "image" || kind === "pdf" || ext === "" || [".docx", ".xlsx", ".xlsm", ".pptx"].includes(ext);
	if (looksJson && !isBinaryName) {
		let text = new TextDecoder().decode(bytes);
		if (ext === ".json") {
			try {
				text = JSON.stringify(JSON.parse(text), null, 2);
			} catch {
				// Not strict JSON: keep the text as stored.
			}
		}
		return {
			kind: "text",
			text: showAll ? text : text.slice(0, 50_000),
			truncated: !showAll && text.length > 50_000,
			totalRows: text.length,
		};
	}
	if (looksJson) {
		const text = new TextDecoder().decode(bytes);
		let pretty = text;
		try {
			pretty = JSON.stringify(JSON.parse(text), null, 2);
		} catch {
			pretty = text;
		}
		const errMatch = pretty.match(/"(?:error|message)"\s*:\s*"([^"]+)"/);
		if (errMatch?.[1] && pretty.length < 2000) {
			return { kind: "text", text: `Could not load file: ${errMatch[1]}` };
		}
		return {
			kind: "text",
			text:
				`This log stored JSON (ChatGPT request / API metadata), not the original file bytes.\n` +
				`The prompt was intercepted, but the PDF/image itself was not captured in this event.\n\n` +
				pretty.slice(0, showAll ? 200_000 : 8000),
			truncated: !showAll && pretty.length > 8000,
			totalRows: pretty.length,
		};
	}

	if (kind === "image" || kind === "pdf") {
		const text = kind === "pdf" ? await extractPdfText(bytes) : undefined;
		return { kind, blobUrl: URL.createObjectURL(typedBlob), text: text || undefined };
	}

	const isPptx =
		[".pptx", ".pptm", ".ppsx", ".potx"].includes(ext) || (contentType || blob.type || "").toLowerCase().includes("presentationml");
	if (isPptx) {
		if (!isZipBytes(bytes)) return { kind: "unsupported" };
		try {
			return await buildPptxPreview(buf, showAll);
		} catch {
			return { kind: "unsupported" };
		}
	}

	// Office/ZIP containers are binary: never dump them as text.
	if (isZipBytes(bytes) && ![".docx", ".xlsx", ".xlsm"].includes(ext)) {
		if (ext === ".zip") {
			try {
				return await buildZipListing(buf);
			} catch {
				return { kind: "unsupported" };
			}
		}
		return { kind: "unsupported" };
	}

	if (kind === "text" || ext === ".csv") {
		const text = new TextDecoder().decode(bytes);
		if (ext === ".csv") {
			const allRows = text.split(/\r?\n/).filter((l) => l.length > 0);
			const rows = allRows.slice(0, csvLimit);
			const truncated = allRows.length > csvLimit;
			return {
				kind: "html",
				html: sanitizePreviewHtml(csvRowsToHtml(rows)),
				truncated,
				totalRows: allRows.length,
				sheets: [
					{
						name: "CSV",
						html: sanitizePreviewHtml(csvRowsToHtml(rows)),
						rowCount: allRows.length,
					},
				],
			};
		}
		return {
			kind: "text",
			text: showAll ? text : text.slice(0, 50_000),
			truncated: !showAll && text.length > 50_000,
			totalRows: text.length,
		};
	}

	if (ext === ".docx" || (contentType || "").includes("wordprocessingml")) {
		// eslint-disable-next-line @typescript-eslint/no-explicit-any
		const mammoth: any = await import("mammoth");
		const api = mammoth.default ?? mammoth;
		const result = await api.convertToHtml({ arrayBuffer: buf });
		const html = result.value?.trim()
			? `<div class="prose prose-invert max-w-none text-sm leading-relaxed p-2">${sanitizePreviewHtml(result.value)}</div>`
			: `<p class="text-muted-foreground text-sm">Empty document.</p>`;
		let text = "";
		try {
			const textResult = await api.extractRawText({ arrayBuffer: buf });
			text = textResult.value?.trim() || "";
		} catch {
			/* fallback */
		}
		return { kind: "html", html, text: text || undefined };
	}

	if ([".xlsx", ".xls"].includes(ext) || (contentType || "").includes("spreadsheetml")) {
		// eslint-disable-next-line @typescript-eslint/no-explicit-any
		const XLSXmod: any = await import("xlsx");
		const XLSX = XLSXmod.default ?? XLSXmod;
		const wb = XLSX.read(buf, { type: "array" });
		if (!wb.SheetNames.length) {
			return { kind: "html", html: `<p class="text-sm text-muted-foreground">Workbook has no sheets.</p>` };
		}

		const sheets: AttachmentSheetPreview[] = [];
		let anyTruncated = false;
		let totalRows = 0;
		for (const sheetName of wb.SheetNames) {
			const sheet = wb.Sheets[sheetName];
			const aoa = XLSX.utils.sheet_to_json(sheet, { header: 1, defval: "" }) as unknown[][];
			const built = sheetAoAToHtml(aoa, xlsxLimit);
			totalRows += built.rowCount;
			if (built.truncated) anyTruncated = true;
			sheets.push({
				name: sheetName,
				html: sanitizePreviewHtml(built.html),
				rowCount: built.rowCount,
			});
		}

		const first = sheets[0];
		const moreNote =
			sheets.length > 1 ? ` · ${sheets.length} sheets` : "";
		const truncNote = anyTruncated && !showAll ? ` · showing first ${xlsxLimit} rows (Show all available)` : "";
		const wrapped = `<div class="overflow-auto text-xs">
			<p class="text-[11px] text-muted-foreground mb-2">Sheet: ${escapeHtml(first.name)}${escapeHtml(moreNote)}${escapeHtml(truncNote)}</p>
			${first.html}
		</div>`;

		return {
			kind: "html",
			html: sanitizePreviewHtml(wrapped),
			sheets,
			truncated: anyTruncated && !showAll,
			totalRows,
		};
	}

	// Fallback for any plain-text / code / script files that reached this point
	const hasNul = bytes.subarray(0, Math.min(bytes.length, 4096)).includes(0);
	if (!hasNul && bytes.length > 0) {
		try {
			const text = new TextDecoder().decode(bytes);
			if (isReadableExtractedText(text) || text.length < 1000) {
				return {
					kind: "text",
					text: showAll ? text : text.slice(0, 50_000),
					truncated: !showAll && text.length > 50_000,
					totalRows: text.length,
				};
			}
		} catch {
			/* not utf-8 text */
		}
	}

	return { kind: "unsupported" };
}
