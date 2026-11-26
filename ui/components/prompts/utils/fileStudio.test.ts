import { beforeEach, describe, expect, it, vi } from "vitest";

const { exportToPdf, triggerBlobDownload } = vi.hoisted(() => ({
	exportToPdf: vi.fn(),
	triggerBlobDownload: vi.fn(),
}));

vi.mock("./generateFiles", async (importOriginal) => {
	const actual = await importOriginal<typeof import("./generateFiles")>();
	return {
		...actual,
		exportToExcel: vi.fn().mockResolvedValue(true),
		exportToPdf,
		exportToWordDocx: vi.fn().mockResolvedValue(true),
		triggerBlobDownload,
	};
});

import {
	artifactIdFromDownloadUrl,
	documentFromModel,
	extractContextAsLastFile,
	extractFileGeneration,
	extractFileRequest,
	lastFile,
	normalizeBackendFileResult,
	rememberFile,
	runDocumentStudio,
} from "./fileStudio";

const storageMap = new Map<string, string>();
if (typeof globalThis.sessionStorage === "undefined") {
	(globalThis as unknown as { sessionStorage: unknown }).sessionStorage = {
		getItem: (key: string) => storageMap.get(key) ?? null,
		setItem: (key: string, val: string) => storageMap.set(key, String(val)),
		removeItem: (key: string) => storageMap.delete(key),
		clear: () => storageMap.clear(),
	};
}

describe("document studio file generation and alteration", () => {
	beforeEach(() => {
		sessionStorage.clear();
		exportToPdf.mockReset().mockResolvedValue(true);
		triggerBlobDownload.mockReset();
	});

	describe("extractFileGeneration - intent and language detection", () => {
		it("detects standard English file generation requests for all formats", () => {
			expect(extractFileGeneration("generate a sales report in excel")?.kind).toBe("xlsx");
			expect(extractFileGeneration("create an invoice pdf for customer")?.kind).toBe("pdf");
			expect(extractFileGeneration("export summary to docx")?.kind).toBe("docx");
			expect(extractFileGeneration("build a presentation slide deck for review")?.kind).toBe("pptx");
			expect(extractFileGeneration("download employee list as csv")?.kind).toBe("csv");
			expect(extractFileGeneration("render interactive html dashboard")?.kind).toBe("html");
			expect(extractFileGeneration("produce users.json file")?.kind).toBe("json");
			expect(extractFileGeneration("make an svg vector diagram")?.kind).toBe("svg");
			expect(extractFileGeneration("draft notes in markdown file")?.kind).toBe("md");
			expect(extractFileGeneration("write log in text file")?.kind).toBe("txt");
		});

		it("detects spreadsheet synonyms (sheet, sheets, workbook, table)", () => {
			expect(extractFileGeneration("create a spreadsheet for quarterly budget")?.kind).toBe("xlsx");
			expect(extractFileGeneration("make a sheet with monthly revenue")?.kind).toBe("xlsx");
			expect(extractFileGeneration("build a workbook containing inventory")?.kind).toBe("xlsx");
			expect(extractFileGeneration("generate a table of top performers")?.kind).toBe("xlsx");
		});

		it("detects Tanglish and Tamil prompts", () => {
			expect(extractFileGeneration("excel file generate pannu")?.kind).toBe("xlsx");
			expect(extractFileGeneration("sales report pdf kudu")?.kind).toBe("pdf");
			expect(extractFileGeneration("budget table create panu")?.kind).toBe("xlsx");
			expect(extractFileGeneration("intha data va excel format la மாற்று")?.kind).toBe("xlsx");
			expect(extractFileGeneration("presentation slides தயார் பண்ணு")?.kind).toBe("pptx");
			expect(extractFileGeneration("csv file download sei")?.kind).toBe("csv");
			expect(extractFileGeneration("word document venum")?.kind).toBe("docx");
		});

		it("handles common typos in generation verbs", () => {
			expect(extractFileGeneration("sales excel file genetaion")?.kind).toBe("xlsx");
			expect(extractFileGeneration("monthly report pdf genetauion")?.kind).toBe("pdf");
			expect(extractFileGeneration("cretae docx report")?.kind).toBe("docx");
			expect(extractFileGeneration("geneate one pdf for like python handbook")?.kind).toBe("pdf");
			expect(extractFileGeneration("i need one python handbook")?.kind).toBe("pdf");
			expect(extractFileGeneration("make a file about sales Q1")?.kind).toBe("docx");
			expect(extractFileGeneration("create an invoice for the client")?.kind).toBe("pdf");
		});

		it("filters out educational and programming questions", () => {
			expect(extractFileGeneration("how to generate a pdf in python")).toBeNull();
			expect(extractFileGeneration("how do i create an excel sheet in react")).toBeNull();
			expect(extractFileGeneration("explain what is json")).toBeNull();
			expect(extractFileGeneration("tutorial on making svg animations")).toBeNull();
		});
	});

	describe("normalizeBackendFileResult - snake_case and camelCase API payloads", () => {
		it("accepts snake_case fields from the Go API", () => {
			expect(
				normalizeBackendFileResult({
					filename: "sales.pdf",
					artifact_id: "123_abc",
					download_url: "/api/prompt-repo/files/123_abc/sales.pdf",
					summary: "ready",
				}),
			).toEqual({
				filename: "sales.pdf",
				artifactId: "123_abc",
				downloadUrl: "/api/prompt-repo/files/123_abc/sales.pdf",
				summary: "ready",
			});
		});

		it("accepts camelCase fields", () => {
			expect(
				normalizeBackendFileResult({
					filename: "deck.pptx",
					artifactId: "456_def",
					downloadUrl: "/api/prompt-repo/files/456_def/deck.pptx",
				}),
			).toEqual({
				filename: "deck.pptx",
				artifactId: "456_def",
				downloadUrl: "/api/prompt-repo/files/456_def/deck.pptx",
			});
		});

		it("rejects invalid download links", () => {
			expect(() =>
				normalizeBackendFileResult({
					filename: "x.pdf",
					artifact_id: "1",
					download_url: "https://evil.example/x.pdf",
				}),
			).toThrow(/invalid download link/i);
		});

		it("extracts artifact ids from download URLs for follow-up edits", () => {
			expect(artifactIdFromDownloadUrl("/api/prompt-repo/files/999_uid/report.xlsx")).toBe("999_uid");
			expect(artifactIdFromDownloadUrl("https://other/path")).toBeUndefined();
		});
	});

	describe("extractFileRequest - alteration, editing, and attachments", () => {
		it("detects alteration requests when previous file exists in session", () => {
			rememberFile({
				kind: "xlsx",
				title: "Sales Report",
				markdown: "# Sales Report\n| Item | Cost |\n| --- | --- |\n| Widget | $10 |",
				csv: "Item,Cost\nWidget,10",
			});

			const req1 = extractFileRequest("alter this file, add a column for 18% GST");
			expect(req1).not.toBeNull();
			expect(req1?.kind).toBe("xlsx");
			expect(req1?.revise).toBe(true);

			const req2 = extractFileRequest("intha file ah edit pannu");
			expect(req2?.kind).toBe("xlsx");
			expect(req2?.revise).toBe(true);

			const req3 = extractFileRequest("modify the table, recalculate total");
			expect(req3?.kind).toBe("xlsx");
			expect(req3?.revise).toBe(true);
		});

		it("detects alteration on uploaded attachment when session storage has no prior file", () => {
			const fallbackAttachment = {
				kind: "xlsx" as const,
				title: "uploaded_expenses",
				markdown: "Expense,Amount\nRent,2000\nUtilities,500",
				csv: "Expense,Amount\nRent,2000\nUtilities,500",
			};

			const req = extractFileRequest("alter this file and add a tax column", fallbackAttachment);
			expect(req).not.toBeNull();
			expect(req?.kind).toBe("xlsx");
			expect(req?.revise).toBe(true);
		});

		it("allows changing target format during alteration", () => {
			rememberFile({
				kind: "docx",
				title: "Annual Report",
				markdown: "# Annual Report\nCompany grew 20% this year.",
				csv: "",
			});

			const req = extractFileRequest("convert this file into a pdf document");
			expect(req?.kind).toBe("pdf");
			expect(req?.revise).toBe(true);
		});
	});

	describe("extractContextAsLastFile", () => {
		it("extracts LastFile from text attachment", () => {
			const messages = [
				{
					role: "user",
					content: "Here is the data",
					attachments: [
						{
							type: "text",
							text: "Attached file: Q3_Results.xlsx\n\n--- extracted content ---\nQuarter,Revenue\nQ1,50000\nQ2,65000",
						},
					],
				},
			];

			const extracted = extractContextAsLastFile(messages);
			expect(extracted).not.toBeNull();
			expect(extracted?.kind).toBe("xlsx");
			expect(extracted?.title).toBe("Q3_Results");
			expect(extracted?.markdown).toContain("Quarter,Revenue");
		});

		it("extracts LastFile from assistant markdown table", () => {
			const messages = [
				{
					role: "user",
					content: "Show me employee salaries",
				},
				{
					role: "assistant",
					content: "Here is the table:\n\n| Employee | Salary |\n| --- | --- |\n| Alice | 80000 |\n| Bob | 90000 |",
				},
			];

			const extracted = extractContextAsLastFile(messages);
			expect(extracted).not.toBeNull();
			expect(extracted?.kind).toBe("xlsx");
			expect(extracted?.csv).toContain('"Employee","Salary"');
			expect(extracted?.csv).toContain('"Alice","80000"');
		});
	});

	describe("documentFromModel - robust parsing", () => {
		it("extracts from well-formed JSON", () => {
			const json = JSON.stringify({
				title: "Financial Plan",
				content: "# Plan\nDetails here",
				csv: "Month,Budget\nJan,1000",
			});
			const res = documentFromModel(json, "xlsx");
			expect(res.title).toBe("Financial Plan");
			expect(res.body).toBe("# Plan\nDetails here");
			expect(res.csv).toBe("Month,Budget\nJan,1000");
		});

		it("extracts from fenced CSV blocks", () => {
			const fenced = "```csv\nProduct,Price,Quantity\nLaptop,1200,5\nMouse,25,20\n```";
			const res = documentFromModel(fenced, "csv");
			expect(res.body).toContain("Laptop,1200,5");
			expect(res.csv).toContain("Laptop,1200,5");
		});

		it("extracts and converts markdown table to CSV for spreadsheet targets", () => {
			const markdown = "# Summary\n| Name | Role |\n| --- | --- |\n| Alice | Lead |\n| Bob | Dev |";
			const res = documentFromModel(markdown, "xlsx");
			expect(res.body).toContain("# Summary");
			expect(res.csv).toContain('"Name","Role"');
			expect(res.csv).toContain('"Alice","Lead"');
		});

		it("extracts valid standalone SVG markup", () => {
			const svg = 'Here is the diagram:\n```xml\n<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="blue"/></svg>\n```';
			const res = documentFromModel(svg, "svg");
			expect(res.svg).toContain("<svg");
			expect(res.svg).toContain("</svg>");
		});
	});

	describe("runDocumentStudio execution", () => {
		it("does not turn an unusable model response into a fake file", async () => {
			const askModel = vi.fn().mockResolvedValue("I could not create that file.");

			await expect(
				runDocumentStudio({ kind: "pdf", instruction: "Generate a report PDF", context: "", askModel }),
			).rejects.toThrow("did not return usable file content");
			expect(askModel).toHaveBeenCalledTimes(2);
			expect(exportToPdf).not.toHaveBeenCalled();
		});

		it("does not report success when the file exporter fails", async () => {
			exportToPdf.mockReset().mockResolvedValue(false);
			const askModel = vi
				.fn()
				.mockResolvedValue(JSON.stringify({ title: "Report", content: "# Report\n\nA completed report." }));

			await expect(
				runDocumentStudio({ kind: "pdf", instruction: "Generate a report PDF", context: "", askModel }),
			).rejects.toThrow("PDF could not be generated");
		});

		it("propagates cancellation instead of reporting a generation failure", async () => {
			const abortError = Object.assign(new Error("Cancelled"), { name: "AbortError" });
			const askModel = vi.fn().mockRejectedValue(abortError);

			await expect(
				runDocumentStudio({ kind: "pdf", instruction: "Generate a report PDF", context: "", askModel }),
			).rejects.toBe(abortError);
			expect(exportToPdf).not.toHaveBeenCalled();
		});

		it("rejects unsafe SVG output instead of downloading it", async () => {
			const askModel = vi.fn().mockResolvedValue(
				JSON.stringify({ title: "Artwork", svg: '<svg><image onerror="alert(1)"/></svg>' }),
			);

			await expect(
				runDocumentStudio({ kind: "svg", instruction: "Create an SVG", context: "", askModel }),
			).rejects.toThrow("valid SVG");
			expect(triggerBlobDownload).not.toHaveBeenCalled();
		});

		it("successfully runs revision and remembers the altered file", async () => {
			const initialFile = {
				kind: "xlsx" as const,
				title: "Sales Data",
				markdown: "# Sales Data\n| Item | Price |\n| --- | --- |\n| Pen | 2 |",
				csv: "Item,Price\nPen,2",
			};

			const askModel = vi.fn().mockResolvedValue(
				JSON.stringify({
					title: "Sales Data Updated",
					content: "# Sales Data\n| Item | Price | Tax |\n| --- | --- | --- |\n| Pen | 2 | 0.36 |",
					csv: "Item,Price,Tax\nPen,2,0.36",
				}),
			);

			const filename = await runDocumentStudio({
				kind: "xlsx",
				instruction: "alter this file, add tax column",
				context: "",
				revise: true,
				previous: initialFile,
				askModel,
			});

			expect(filename).toBe("Sales Data Updated.xlsx");
			const stored = lastFile();
			expect(stored).not.toBeNull();
			expect(stored?.title).toBe("Sales Data Updated");
			expect(stored?.csv).toContain("Tax");
		});
	});
});
