import JSZip from "jszip";
import { describe, expect, it, vi } from "vitest";

vi.mock("sonner", () => ({ toast: { loading: vi.fn(), success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

import { buildPresentation, buildWorkbook, deckFromMarkdown, typedCell } from "./generateRichFiles";
import {
	extractFileGeneration,
	extractFileRequest,
	structuredFromModel,
	studioPreview,
	studioSystemPrompt,
	type StudioFileKind,
} from "./fileStudio";

describe("request → file type (no default format)", () => {
	const cases: Array<[string, StudioFileKind]> = [
		["make a 10 slide ppt about solar energy", "pptx"],
		["create a powerpoint presentation on Q3 sales", "pptx"],
		["generate slides for my startup pitch", "pptx"],
		["create an excel sheet of monthly expenses with totals", "xlsx"],
		["make a pdf report about AI safety", "pdf"],
		["write a word document cover letter", "docx"],
		["create a logo png for YesPanchi", "png"],
		["generate a jpg poster for diwali sale", "jpg"],
		["make a flowchart diagram of the login process", "png"],
		["give me a csv of 20 indian cities and population", "csv"],
	];
	it.each(cases)("%s → %s", (text, kind) => {
		expect(extractFileGeneration(text)?.kind).toBe(kind);
	});

	it("questions are not file requests", () => {
		expect(extractFileGeneration("how to make a ppt in python")).toBeNull();
		expect(extractFileGeneration("what is excel")).toBeNull();
	});

	it("follow-up edits revise the last file", () => {
		const prev = { kind: "pptx" as const, title: "Deck", markdown: "x", csv: "", json: '{"slides":[]}' };
		const r = extractFileRequest("change the theme to green and add a slide on pricing", prev);
		expect(r?.revise).toBe(true);
		expect(r?.kind).toBe("pptx");
	});
});

describe("model JSON → structured file", () => {
	it("deck JSON (with fences / trailing commas)", () => {
		const raw =
			'```json\n{"title":"Solar","theme":{"primary":"#0A5"},"slides":[{"layout":"title","title":"Solar 101"},{"title":"Why","bullets":["cheap","clean",]}],}\n```';
		const deck = structuredFromModel(raw, "pptx");
		expect(deck && !Array.isArray(deck) && deck.slides.length).toBe(2);
	});

	it("workbook JSON with multiple sheets", () => {
		const raw = '{"title":"Budget","sheets":[{"name":"Data","rows":[["Item","Cost"],["Rent",1200]]},{"name":"Summary","rows":[["Total","=SUM(Data!B2:B2)"]]}]}';
		const sheets = structuredFromModel(raw, "xlsx");
		expect(Array.isArray(sheets) && sheets.length).toBe(2);
	});

	it("format-specific prompts describe the right shape", () => {
		expect(studioSystemPrompt("pptx", false)).toContain('"slides"');
		expect(studioSystemPrompt("xlsx", false)).toContain('"sheets"');
		expect(studioSystemPrompt("png", false)).toContain("<svg");
		expect(studioSystemPrompt("docx", true)).toContain("EDIT");
		expect(studioSystemPrompt("pdf", false)).toMatch(/Follow the user's request exactly/);
	});
});

describe("real files", () => {
	it("typedCell keeps numbers, formulas and text", () => {
		expect(typedCell("1,234.50")).toBe(1234.5);
		expect(typedCell("42")).toBe(42);
		expect(typedCell("007")).toBe("007");
		expect(typedCell("=SUM(A1:A3)")).toEqual({ f: "SUM(A1:A3)" });
		expect(typedCell("Rent")).toBe("Rent");
	});

	it("workbook: named sheets, numeric cells, formulas", async () => {
		const buf = await buildWorkbook([
			{ name: "Data", rows: [["Item", "Cost"], ["Rent", "1200"], ["Food", 300]] },
			{ name: "Summary", rows: [["Total", "=SUM(Data!B2:B3)"]] },
		]);
		const XLSX = await import("xlsx");
		const wb = XLSX.read(buf, { type: "array", cellFormula: true });
		expect(wb.SheetNames).toEqual(["Data", "Summary"]);
		expect(wb.Sheets.Data.B2.v).toBe(1200);
		expect(wb.Sheets.Data.B2.t).toBe("n");
		expect(wb.Sheets.Summary.B1.f).toBe("SUM(Data!B2:B3)");
	});

	it("presentation: real .pptx with every slide and notes", async () => {
		const blob = await buildPresentation({
			title: "Solar",
			theme: { primary: "#004D40", accent: "#FFB300" },
			slides: [
				{ layout: "title", title: "Solar Energy", subtitle: "2026 outlook" },
				{ title: "Benefits", bullets: ["Cheap", "  - falling prices", "Clean"], notes: "Say hi" },
				{ layout: "two-column", title: "Pros vs Cons", left: { heading: "Pros", bullets: ["a"] }, right: { heading: "Cons", bullets: ["b"] } },
				{ layout: "table", title: "Costs", table: { headers: ["Year", "Cost"], rows: [["2024", 1], ["2025", 0.8]] } },
				{ layout: "closing", title: "Thank you" },
			],
		});
		const zip = await JSZip.loadAsync(await blob.arrayBuffer());
		const slideFiles = Object.keys(zip.files).filter((f) => /^ppt\/slides\/slide\d+\.xml$/.test(f));
		expect(slideFiles.length).toBe(5);
		const s2 = await zip.file("ppt/slides/slide2.xml")!.async("string");
		expect(s2).toContain("Benefits");
		expect(Object.keys(zip.files).some((f) => /notesSlide/.test(f))).toBe(true);
	});

	it("plain chat answer still becomes a deck", () => {
		const deck = deckFromMarkdown("Solar is cheap.\n- point one\n- point two\n- point three");
		expect(deck.slides.length).toBeGreaterThanOrEqual(2);
		expect(deck.slides[0].layout).toBe("title");
	});

	it("markdown slides keep titles and speaker notes", () => {
		const deck = deckFromMarkdown("# Slide 1: Intro\n- a\n- b\nPresenter Notes: hello\n# Slide 2: End\n- c");
		expect(deck.slides.map((s) => s.title)).toEqual(["Intro", "End"]);
		expect(deck.slides[0].notes).toBe("hello");
	});

	it("side-panel preview shows the deck outline", () => {
		const p = studioPreview("pptx", { slides: [{ title: "Intro", bullets: ["a"] }] }, "", "");
		expect(p.markdown).toContain("Slide 1: Intro");
	});
});
