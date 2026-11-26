/**
 * Rich, request-shaped file generation for the Prompt Repository (ChatGPT / Claude style):
 *  - PowerPoint (.pptx) — real slides (title, bullets, two-column, table, section, notes, theme)
 *  - Excel (.xlsx)      — multiple named sheets, real numbers / formulas, bold header row, widths
 *  - Images (.png/.jpg) — rendered from model SVG (diagrams, charts, logos, posters)
 * The model decides the structure from the user's request; nothing here is a fixed template.
 */
import { toast } from "sonner";
import { triggerBlobDownload } from "./generateFiles";

export type Cell = string | number | boolean | null;

export interface SheetSpec {
	name?: string;
	rows: Cell[][];
	/** optional column widths in characters */
	widths?: number[];
	/** freeze the first row (header) — default true when it looks like a header */
	freezeHeader?: boolean;
}

export interface SlideSpec {
	layout?: "title" | "section" | "bullets" | "two-column" | "table" | "quote" | "image" | "closing";
	title?: string;
	subtitle?: string;
	bullets?: Array<string | { text: string; level?: number }>;
	left?: { heading?: string; bullets?: string[] };
	right?: { heading?: string; bullets?: string[] };
	table?: { headers?: string[]; rows: Cell[][] };
	quote?: string;
	svg?: string;
	imagePrompt?: string;
	imageData?: string;
	notes?: string;
}

export interface DeckSpec {
	title?: string;
	subtitle?: string;
	author?: string;
	theme?: { primary?: string; accent?: string; background?: string; text?: string; font?: string };
	slides: SlideSpec[];
}

function safeSvgForSlide(source: string): string | null {
	if (!source || source.length > 2_000_000) return null;
	const parsed = new DOMParser().parseFromString(source, "image/svg+xml");
	const root = parsed.documentElement;
	if (!root || root.nodeName.toLowerCase() !== "svg" || parsed.querySelector("parsererror")) return null;
	for (const unsafe of Array.from(parsed.querySelectorAll("script, foreignObject, iframe, object, embed, audio, video"))) unsafe.remove();
	for (const element of Array.from(parsed.querySelectorAll("*"))) {
		for (const attribute of Array.from(element.attributes)) {
			const name = attribute.name.toLowerCase();
			const value = attribute.value.trim();
			if (name.startsWith("on") || /javascript:|vbscript:|data:text\/html|url\(\s*['\"]?(?:https?:|\/\/)/i.test(value)) {
				element.removeAttribute(attribute.name);
			}
			if ((name === "href" || name.endsWith(":href")) && value && !value.startsWith("#") && !value.startsWith("data:image/")) {
				element.removeAttribute(attribute.name);
			}
		}
	}
	if (!root.getAttribute("xmlns")) root.setAttribute("xmlns", "http://www.w3.org/2000/svg");
	return new XMLSerializer().serializeToString(root);
}

async function blobToDataUrl(blob: Blob): Promise<string> {
	return await new Promise((resolve, reject) => {
		const reader = new FileReader();
		reader.onload = () => resolve(String(reader.result || ""));
		reader.onerror = () => reject(reader.error || new Error("Could not read the generated slide image."));
		reader.readAsDataURL(blob);
	});
}

function safeName(name: string, fallback: string): string {
	const clean = (name || "").replace(/[\\/:*?"<>|]+/g, "_").replace(/\s+/g, " ").trim();
	return (clean || fallback).slice(0, 60);
}

function hex(color: string | undefined, fallback: string): string {
	const c = (color || "").trim().replace(/^#/, "");
	return /^[0-9a-f]{6}$/i.test(c) ? c.toUpperCase() : fallback;
}

/** "1,234.50" → 1234.5, "=SUM(B2:B5)" → formula, "TRUE" → true; everything else stays text. */
export function typedCell(v: Cell): Cell | { f: string } {
	if (v === null || typeof v === "number" || typeof v === "boolean") return v;
	const s = String(v).trim();
	if (s.startsWith("=") && s.length > 1) return { f: s.slice(1) };
	if (/^-?\d{1,3}(,\d{3})+(\.\d+)?$/.test(s)) return Number(s.replace(/,/g, ""));
	if (/^-?\d+(\.\d+)?$/.test(s) && !/^0\d/.test(s)) return Number(s);
	if (/^(true|false)$/i.test(s)) return s.toLowerCase() === "true";
	return String(v);
}

function uniqueSheetName(name: string, used: Set<string>, idx: number): string {
	let base = (name || `Sheet${idx + 1}`).replace(/[\\/?*[\]:]/g, " ").trim().slice(0, 31) || `Sheet${idx + 1}`;
	let n = 2;
	while (used.has(base.toLowerCase())) {
		const suffix = ` (${n++})`;
		base = base.slice(0, 31 - suffix.length) + suffix;
	}
	used.add(base.toLowerCase());
	return base;
}

/** Build the workbook bytes (exported for tests). */
export async function buildWorkbook(sheets: SheetSpec[]): Promise<ArrayBuffer> {
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	const XLSXmod: any = await import("xlsx");
	const XLSX = XLSXmod.default ?? XLSXmod;
	const wb = XLSX.utils.book_new();
	const used = new Set<string>();
	let hasFormula = false;
	const list = sheets.filter((s) => Array.isArray(s?.rows) && s.rows.length);
	if (!list.length) throw new Error("The spreadsheet has no rows.");
	list.forEach((sheet, idx) => {
		const width = Math.max(...sheet.rows.map((r) => (Array.isArray(r) ? r.length : 0)), 1);
		const rows = sheet.rows.map((r) => {
			const row = Array.isArray(r) ? r : [r as Cell];
			return Array.from({ length: width }, (_, i) => (i < row.length ? row[i] : ""));
		});
		const ws = XLSX.utils.aoa_to_sheet([]);
		rows.forEach((row, r) => {
			row.forEach((value, c) => {
				const addr = XLSX.utils.encode_cell({ r, c });
				const tv = typedCell(value as Cell);
				if (tv !== null && typeof tv === "object" && "f" in tv) {
					// SheetJS drops formula cells without a cached value; Excel recalculates on open.
					ws[addr] = { t: "n", f: tv.f, v: 0 };
					hasFormula = true;
				}
				else if (typeof tv === "number") ws[addr] = { t: "n", v: tv };
				else if (typeof tv === "boolean") ws[addr] = { t: "b", v: tv };
				else ws[addr] = { t: "s", v: tv === null ? "" : String(tv) };
			});
		});
		ws["!ref"] = XLSX.utils.encode_range({ s: { r: 0, c: 0 }, e: { r: rows.length - 1, c: width - 1 } });
		ws["!cols"] = Array.from({ length: width }, (_, c) => {
			const w = sheet.widths?.[c];
			if (w) return { wch: w };
			const longest = Math.max(...rows.map((r) => String(r[c] ?? "").length), 6);
			return { wch: Math.min(Math.max(longest + 2, 8), 60) };
		});
		if (rows.length > 1 && sheet.freezeHeader !== false) {
			ws["!autofilter"] = { ref: XLSX.utils.encode_range({ s: { r: 0, c: 0 }, e: { r: rows.length - 1, c: width - 1 } }) };
		}
		XLSX.utils.book_append_sheet(wb, ws, uniqueSheetName(sheet.name || "", used, idx));
	});
	const out = XLSX.write(wb, { bookType: "xlsx", type: "array" }) as ArrayBuffer;
	if (!hasFormula) return out;
	// Ask Excel / LibreOffice to compute every formula when the file opens.
	const JSZip = (await import("jszip")).default;
	const zip = await JSZip.loadAsync(out);
	const path = "xl/workbook.xml";
	let xml = (await zip.file(path)?.async("string")) || "";
	if (xml) {
		xml = /<calcPr\b/.test(xml)
			? xml.replace(/<calcPr\b([^>]*?)\/?>/, (_m, attrs: string) => `<calcPr${attrs.replace(/\s*fullCalcOnLoad="[^"]*"/, "")} fullCalcOnLoad="1"/>`)
			: xml.replace("</workbook>", '<calcPr fullCalcOnLoad="1"/></workbook>');
		zip.file(path, xml);
	}
	return zip.generateAsync({ type: "arraybuffer" });
}

export async function exportToExcelSheets(sheets: SheetSpec[], title: string): Promise<boolean> {
	try {
		toast.loading("Generating Excel workbook (.xlsx)...", { id: "xlsx-rich" });
		const out = await buildWorkbook(sheets);
		const filename = `${safeName(title, "workbook")}.xlsx`;
		triggerBlobDownload(new Blob([out], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }), filename);
		toast.success(`Generated and downloaded "${filename}"!`, { id: "xlsx-rich" });
		return true;
	} catch (err) {
		toast.error("Failed to generate Excel file", { id: "xlsx-rich", description: err instanceof Error ? err.message : String(err) });
		return false;
	}
}

function bulletText(b: string | { text: string; level?: number }): { text: string; level: number } {
	if (typeof b === "string") {
		const m = b.match(/^(\s*)[-*•]\s*/);
		const level = m ? Math.min(Math.floor(m[1].length / 2), 3) : 0;
		return { text: b.replace(/^\s*[-*•]\s*/, "").replace(/\*\*/g, ""), level };
	}
	return { text: String(b?.text || "").replace(/\*\*/g, ""), level: Math.min(Math.max(Number(b?.level) || 0, 0), 3) };
}

/** Build the .pptx Blob (exported for tests). */
export async function buildPresentation(deck: DeckSpec): Promise<Blob> {
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	const mod: any = await import("pptxgenjs");
	const PptxGenJS = mod.default ?? mod;
	const pptx = new PptxGenJS();
	pptx.layout = "LAYOUT_WIDE"; // 13.33 x 7.5 in
	if (deck.title) pptx.title = deck.title;
	if (deck.author) pptx.author = deck.author;

	const primary = hex(deck.theme?.primary, "1F3A5F");
	const accent = hex(deck.theme?.accent, "E07A2E");
	const bg = hex(deck.theme?.background, "FFFFFF");
	const text = hex(deck.theme?.text, "1F2937");
	const font = (deck.theme?.font || "Calibri").slice(0, 40);
	const W = 13.33;

	const slides = (deck.slides || []).filter(Boolean);
	if (!slides.length) throw new Error("The presentation has no slides.");

	for (const [i, s] of slides.entries()) {
		const layout = s.layout || (i === 0 ? "title" : s.table ? "table" : s.left || s.right ? "two-column" : "bullets");
		const slide = pptx.addSlide();
		const dark = layout === "title" || layout === "section" || layout === "closing";
		slide.background = { color: dark ? primary : bg };

		if (dark) {
			slide.addShape(pptx.ShapeType.rect, { x: 0, y: 6.9, w: W, h: 0.6, fill: { color: accent }, line: { color: accent } });
			slide.addText(s.title || deck.title || "", {
				x: 0.8, y: 2.2, w: W - 1.6, h: 1.6, fontFace: font, fontSize: layout === "section" ? 36 : 44,
				bold: true, color: "FFFFFF", valign: "middle", fit: "shrink",
			});
			const sub = s.subtitle || (i === 0 ? deck.subtitle : "") || "";
			if (sub) {
				slide.addText(sub, { x: 0.8, y: 3.9, w: W - 1.6, h: 1, fontFace: font, fontSize: 22, color: "E5E7EB", fit: "shrink" });
			}
		} else {
			slide.addShape(pptx.ShapeType.rect, { x: 0, y: 0, w: 0.18, h: 7.5, fill: { color: accent }, line: { color: accent } });
			slide.addText(s.title || "", {
				x: 0.6, y: 0.35, w: W - 1.2, h: 0.9, fontFace: font, fontSize: 30, bold: true, color: primary, valign: "middle", fit: "shrink",
			});
			const body = { x: 0.7, y: 1.45, w: W - 1.4, h: 5.6 };

			if (layout === "table" && s.table?.rows?.length) {
				const headers = s.table.headers || [];
				const rows = [
					...(headers.length
						? [headers.map((h) => ({ text: String(h), options: { bold: true, color: "FFFFFF", fill: { color: primary } } }))]
						: []),
					...s.table.rows.map((r) => r.map((c) => ({ text: c === null ? "" : String(c) }))),
				];
				slide.addTable(rows, { ...body, fontFace: font, fontSize: 14, color: text, border: { type: "solid", color: "D1D5DB", pt: 1 }, autoPage: true });
			} else if (layout === "two-column") {
				const col = (side: SlideSpec["left"], x: number) => {
					if (!side) return;
					if (side.heading) {
						slide.addText(side.heading, { x, y: 1.45, w: 5.8, h: 0.6, fontFace: font, fontSize: 20, bold: true, color: accent, fit: "shrink" });
					}
					const items = (side.bullets || []).map((b) => bulletText(b));
					if (items.length) {
						slide.addText(
							items.map((it) => ({ text: it.text, options: { bullet: true, indentLevel: it.level } })),
							{ x, y: 2.1, w: 5.8, h: 4.9, fontFace: font, fontSize: 18, color: text, valign: "top", paraSpaceAfter: 6, fit: "shrink" },
						);
					}
				};
				col(s.left, 0.7);
				col(s.right, 6.85);
			} else if (layout === "image" && (s.imageData || s.svg)) {
				let imageData = s.imageData || "";
				if (!imageData && s.svg) {
					const sanitizedSvg = safeSvgForSlide(s.svg);
					if (!sanitizedSvg) throw new Error(`Slide ${i + 1} contains an invalid image.`);
					imageData = await blobToDataUrl(await svgToImageBlob(sanitizedSvg, "png", 2));
				}
				slide.addImage({
					data: imageData,
					x: 0.7,
					y: 1.45,
					w: W - 1.4,
					h: 5.6,
					sizing: { type: "contain", w: W - 1.4, h: 5.6 },
					altText: s.title || "Generated slide illustration",
				});
			} else if (s.imageData && layout !== "quote") {
				slide.addImage({
					data: s.imageData,
					x: 7.85,
					y: 1.55,
					w: 4.75,
					h: 4.9,
					sizing: { type: "contain", w: 4.75, h: 4.9 },
					altText: s.title || "Generated slide illustration",
				});
				const items = (s.bullets || []).map((b) => bulletText(b)).filter((b) => b.text);
				if (items.length) {
					slide.addText(
						items.map((it) => ({ text: it.text, options: { bullet: true, indentLevel: it.level } })),
						{ x: 0.7, y: 1.55, w: 6.75, h: 4.9, fontFace: font, fontSize: items.length > 6 ? 17 : 20, color: text, valign: "top", paraSpaceAfter: 8, fit: "shrink" },
					);
				}
			} else if (layout === "quote" && s.quote) {
				slide.addText(`“${s.quote}”`, { ...body, fontFace: font, fontSize: 28, italic: true, color: primary, align: "center", valign: "middle", fit: "shrink" });
			} else {
				const items = (s.bullets || []).map((b) => bulletText(b)).filter((b) => b.text);
				if (s.subtitle) {
				slide.addText(s.subtitle, { x: 0.7, y: 1.35, w: W - 1.4, h: 0.6, fontFace: font, fontSize: 18, color: accent, italic: true, fit: "shrink" });
				}
				if (items.length) {
					const size = items.length > 8 ? 16 : items.length > 5 ? 18 : 22;
					slide.addText(
						items.map((it) => ({ text: it.text, options: { bullet: true, indentLevel: it.level } })),
						{ ...body, y: s.subtitle ? 2.0 : body.y, h: s.subtitle ? 5.0 : body.h, fontFace: font, fontSize: size, color: text, valign: "top", paraSpaceAfter: 8, fit: "shrink" },
					);
				}
			}
			slide.addText(String(i + 1), { x: W - 1.0, y: 7.0, w: 0.6, h: 0.35, fontFace: font, fontSize: 11, color: "9CA3AF", align: "right", fit: "shrink" });
		}
		if (s.notes) slide.addNotes(String(s.notes));
	}

	const blob = (await pptx.write({ outputType: "blob" })) as Blob;
	const JSZip = (await import("jszip")).default;
	const archive = await JSZip.loadAsync(await blob.arrayBuffer());
	const slideFiles = Object.keys(archive.files).filter((path) => /^ppt\/slides\/slide\d+\.xml$/.test(path));
	if (!archive.file("[Content_Types].xml") || slideFiles.length !== slides.length) {
		throw new Error("The generated PowerPoint failed its file integrity check.");
	}
	return blob;
}

export async function exportToPptx(deck: DeckSpec, title: string): Promise<boolean> {
	try {
		toast.loading("Generating PowerPoint (.pptx)...", { id: "pptx-rich" });
		const blob = await buildPresentation(deck);
		const filename = `${safeName(title || deck.title || "", "presentation")}.pptx`;
		triggerBlobDownload(
			new Blob([blob], { type: "application/vnd.openxmlformats-officedocument.presentationml.presentation" }),
			filename,
		);
		toast.success(`Generated and downloaded "${filename}"!`, { id: "pptx-rich" });
		return true;
	} catch (err) {
		toast.error("Failed to generate PowerPoint", { id: "pptx-rich", description: err instanceof Error ? err.message : String(err) });
		return false;
	}
}

/** Markdown "# Slide N: Title" / "## Title" + bullets → DeckSpec (fallback when the model returns markdown). */
export function deckFromMarkdown(markdown: string, title = ""): DeckSpec {
	const slides: SlideSpec[] = [];
	let cur: SlideSpec | null = null;
	let inNotes = false;
	for (const raw of (markdown || "").split(/\r?\n/)) {
		const line = raw.replace(/\s+$/, "");
		const h = line.match(/^#{1,3}\s*(?:slide\s*\d+\s*[:.\-–]\s*)?(.+)$/i);
		if (h) {
			if (cur) slides.push(cur);
			cur = { title: h[1].replace(/[*_`]/g, "").trim(), bullets: [] };
			inNotes = false;
			continue;
		}
		if (!cur) continue;
		const notes = line.match(/^\s*(?:\*\*)?(?:presenter|speaker)\s*notes(?:\*\*)?\s*:\s*(.*)$/i);
		if (notes) {
			inNotes = true;
			cur.notes = notes[1] || "";
			continue;
		}
		if (inNotes) {
			cur.notes = `${cur.notes || ""}${cur.notes ? "\n" : ""}${line.trim()}`.trim();
			continue;
		}
		if (/^\s*[-*•]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
			cur.bullets!.push(line.replace(/^(\s*)\d+[.)]\s+/, "$1- "));
		} else if (line.trim() && !/^\|/.test(line.trim())) {
			cur.bullets!.push(line.trim());
		}
	}
	if (cur) slides.push(cur);
	if (!slides.length) {
		// No headings (plain chat answer): title slide + content split into slides of 6 points.
		const points = (markdown || "")
			.split(/\r?\n/)
			.map((l) => l.trim())
			.filter((l) => l && !/^```/.test(l) && !/^\|/.test(l))
			.map((l) => l.replace(/^[-*•]\s+|^\d+[.)]\s+/, "").replace(/[*_`#]/g, "").trim())
			.filter(Boolean);
		const deckTitle = title || (points[0] || "Presentation").slice(0, 80);
		slides.push({ layout: "title", title: deckTitle });
		const body = points[0] === deckTitle ? points.slice(1) : points;
		for (let i = 0; i < body.length; i += 6) {
			slides.push({ layout: "bullets", title: i === 0 ? "Overview" : `Details (${i / 6 + 1})`, bullets: body.slice(i, i + 6) });
		}
		return { title: deckTitle, slides };
	}
	if (slides.length) slides[0].layout = slides[0].bullets?.length ? "bullets" : "title";
	return { title: title || slides[0]?.title || "Presentation", slides };
}

/** Render SVG markup to PNG/JPG (browser canvas). */
export async function svgToImageBlob(svg: string, format: "png" | "jpg" = "png", scale = 2): Promise<Blob> {
	const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
	const el = doc.documentElement;
	if (!el || el.nodeName.toLowerCase() !== "svg") throw new Error("Invalid SVG image.");
	if (!el.getAttribute("xmlns")) el.setAttribute("xmlns", "http://www.w3.org/2000/svg");
	const vb = (el.getAttribute("viewBox") || "").split(/[\s,]+/).map(Number);
	let w = parseFloat(el.getAttribute("width") || "") || (vb.length === 4 ? vb[2] : 0) || 1024;
	let h = parseFloat(el.getAttribute("height") || "") || (vb.length === 4 ? vb[3] : 0) || 768;
	if (w > 4096 || h > 4096) {
		const k = 4096 / Math.max(w, h);
		w *= k;
		h *= k;
	}
	el.setAttribute("width", String(w));
	el.setAttribute("height", String(h));
	const xml = new XMLSerializer().serializeToString(el);
	const url = URL.createObjectURL(new Blob([xml], { type: "image/svg+xml;charset=utf-8" }));
	try {
		const img = await new Promise<HTMLImageElement>((resolve, reject) => {
			const i = new Image();
			i.onload = () => resolve(i);
			i.onerror = () => reject(new Error("The SVG could not be rendered."));
			i.src = url;
		});
		const canvas = document.createElement("canvas");
		canvas.width = Math.round(w * scale);
		canvas.height = Math.round(h * scale);
		const ctx = canvas.getContext("2d");
		if (!ctx) throw new Error("Canvas unavailable.");
		if (format === "jpg") {
			ctx.fillStyle = "#ffffff";
			ctx.fillRect(0, 0, canvas.width, canvas.height);
		}
		ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
		return await new Promise<Blob>((resolve, reject) =>
			canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("Image encoding failed."))), format === "jpg" ? "image/jpeg" : "image/png", 0.92),
		);
	} finally {
		URL.revokeObjectURL(url);
	}
}

export async function exportSvgAsImage(svg: string, title: string, format: "png" | "jpg" = "png"): Promise<boolean> {
	try {
		toast.loading(`Rendering image (.${format})...`, { id: "img-rich" });
		const blob = await svgToImageBlob(svg, format);
		const filename = `${safeName(title, "image")}.${format}`;
		triggerBlobDownload(blob, filename);
		toast.success(`Generated and downloaded "${filename}"!`, { id: "img-rich" });
		return true;
	} catch (err) {
		toast.error("Failed to generate image", { id: "img-rich", description: err instanceof Error ? err.message : String(err) });
		return false;
	}
}
