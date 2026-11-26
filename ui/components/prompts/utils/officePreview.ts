export type OfficePreviewResult = {
	kind: "docx" | "xlsx" | "pptx";
	title: string;
	html?: string;
	sheets?: Array<{ name: string; rows: string[][] }>;
	slides?: Array<{ title: string; bullets: string[] }>;
	error?: string;
};

const MAX_SHEETS = 3;
const MAX_ROWS = 40;
const MAX_SLIDES = 12;
const MAX_BULLETS = 16;

function decodeXmlEntities(s: string): string {
	return s
		.replace(/&amp;/g, "&")
		.replace(/&lt;/g, "<")
		.replace(/&gt;/g, ">")
		.replace(/&quot;/g, '"')
		.replace(/&apos;/g, "'")
		.replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)))
		.replace(/&#x([0-9a-fA-F]+);/g, (_, n) => String.fromCharCode(Number.parseInt(n, 16)));
}

function titleFromUrl(url: string): string {
	try {
		const path = url.split("?")[0] || url;
		const last = path.split("/").filter(Boolean).pop() || "Document";
		return decodeURIComponent(last);
	} catch {
		return "Document";
	}
}

function cellString(value: unknown): string {
	if (value == null) return "";
	if (typeof value === "string") return value;
	if (typeof value === "number" || typeof value === "boolean") return String(value);
	if (value instanceof Date) return value.toISOString();
	try {
		return String(value);
	} catch {
		return "";
	}
}

async function previewDocx(buf: ArrayBuffer, title: string): Promise<OfficePreviewResult> {
	const mammothMod: any = await import("mammoth");
	const api = mammothMod.default ?? mammothMod;
	const result = await api.convertToHtml({ arrayBuffer: buf });
	const html = String(result?.value || "").trim();
	if (!html) return { kind: "docx", title, error: "Empty document." };
	return { kind: "docx", title, html };
}

async function previewXlsx(buf: ArrayBuffer, title: string): Promise<OfficePreviewResult> {
	const XLSXmod: any = await import("xlsx");
	const XLSX = XLSXmod.default ?? XLSXmod;
	const wb = XLSX.read(buf, { type: "array" });
	const names: string[] = (wb.SheetNames || []).slice(0, MAX_SHEETS);
	if (!names.length) return { kind: "xlsx", title, error: "Workbook has no sheets." };
	const sheets = names.map((name) => {
		const sheet = wb.Sheets[name];
		const aoa = (XLSX.utils.sheet_to_json(sheet, { header: 1, defval: "" }) as unknown[][]).slice(0, MAX_ROWS);
		const rows = aoa.map((row) => (Array.isArray(row) ? row.map(cellString) : []));
		return { name, rows };
	});
	return { kind: "xlsx", title, sheets };
}

async function previewPptx(buf: ArrayBuffer, title: string): Promise<OfficePreviewResult> {
	const JSzipMod: any = await import("jszip");
	const JSZip = JSzipMod.default ?? JSzipMod;
	const zip = await JSZip.loadAsync(buf);
	const slideNames = Object.keys(zip.files)
		.filter((n: string) => /^ppt\/slides\/slide\d+\.xml$/i.test(n))
		.sort((a: string, b: string) => {
			const na = Number(a.match(/slide(\d+)/i)?.[1] || 0);
			const nb = Number(b.match(/slide(\d+)/i)?.[1] || 0);
			return na - nb;
		})
		.slice(0, MAX_SLIDES);
	if (!slideNames.length) return { kind: "pptx", title, error: "No slides found." };
	const slides: Array<{ title: string; bullets: string[] }> = [];
	for (const name of slideNames) {
		const xml = await zip.files[name].async("string");
		const texts = [...xml.matchAll(/<a:t[^>]*>([\s\S]*?)<\/a:t>/g)]
			.map((m) => decodeXmlEntities(m[1] || "").trim())
			.filter(Boolean);
		const slideTitle = texts[0] || `Slide ${name.match(/slide(\d+)/i)?.[1] || slides.length + 1}`;
		const bullets = texts.slice(1, 1 + MAX_BULLETS);
		slides.push({ title: slideTitle, bullets });
	}
	return { kind: "pptx", title, slides };
}

export async function loadOfficePreview(args: {
	url: string;
	kind: "docx" | "xlsx" | "pptx";
	signal?: AbortSignal;
}): Promise<OfficePreviewResult> {
	const title = titleFromUrl(args.url);
	try {
		const res = await fetch(args.url, { credentials: "include", signal: args.signal });
		if (!res.ok) {
			return { kind: args.kind, title, error: `Failed to load file (${res.status}).` };
		}
		const buf = await res.arrayBuffer();
		if (args.kind === "docx") return await previewDocx(buf, title);
		if (args.kind === "xlsx") return await previewXlsx(buf, title);
		return await previewPptx(buf, title);
	} catch (err) {
		if (args.signal?.aborted) {
			return { kind: args.kind, title, error: "Preview cancelled." };
		}
		const message = err instanceof Error ? err.message : "Preview failed.";
		return { kind: args.kind, title, error: message };
	}
}
