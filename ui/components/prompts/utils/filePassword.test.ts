import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { extractPromptFileText } from "./extractFileText";
import {
	requestFilePassword,
	setMockPasswordProvider,
	subscribePasswordModal,
	submitFilePassword,
} from "./filePasswordService";

describe("encrypted / password-protected files support", () => {
	beforeEach(() => {
		setMockPasswordProvider(null);
	});

	afterEach(() => {
		setMockPasswordProvider(null);
	});

	it("decrypts and extracts password-protected XLSX spreadsheet using user-entered password", async () => {
		const oc = await import("officecrypto-tool");
		const officeCrypto = oc.default ?? oc;
		const XLSXmod = await import("xlsx");
		const XLSX = XLSXmod.default ?? XLSXmod;

		// 1. Create a clean Excel sheet
		const wb = XLSX.utils.book_new();
		const ws = XLSX.utils.aoa_to_sheet([
			["Employee", "Role", "Department"],
			["Sakthi", "Principal Engineer", "AI Safety"],
			["Raksha", "Security Guard", "Knowledge Audit"],
		]);
		XLSX.utils.book_append_sheet(wb, ws, "Employees");
		const rawBuffer = XLSX.write(wb, { type: "buffer", bookType: "xlsx" });

		// 2. Encrypt it with a password
		const encryptedBuffer = officeCrypto.encrypt(rawBuffer, { password: "TopSecretPassword2026" });
		expect(officeCrypto.isEncrypted(encryptedBuffer)).toBe(true);

		const encryptedFile = new File([new Uint8Array(encryptedBuffer)], "confidential_payroll.xlsx", {
			type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
		});

		// 3. Configure mock password prompt to provide the correct password
		let promptCount = 0;
		setMockPasswordProvider((fileName) => {
			promptCount += 1;
			expect(fileName).toBe("confidential_payroll.xlsx");
			return "TopSecretPassword2026";
		});

		// 4. Extract text
		const extracted = await extractPromptFileText(encryptedFile, encryptedFile.type);
		expect(promptCount).toBe(1);
		expect(extracted).toContain("Employee,Role,Department");
		expect(extracted).toContain("Sakthi,Principal Engineer,AI Safety");
		expect(extracted).toContain("Raksha,Security Guard,Knowledge Audit");
	}, 30000);

	it("decrypts and extracts password-protected DOCX document using user-entered password", async () => {
		const oc = await import("officecrypto-tool");
		const officeCrypto = oc.default ?? oc;
		const JSzipMod = await import("jszip");
		const JSZip = JSzipMod.default ?? JSzipMod;

		// 1. Create a minimal DOCX OpenXML package
		const docxZip = new JSZip();
		docxZip.file(
			"word/document.xml",
			'<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Strictly Confidential Strategic Plan 2027</w:t></w:r></w:p></w:body></w:document>',
		);
		docxZip.file(
			"[Content_Types].xml",
			'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>',
		);
		const rawBuffer = await docxZip.generateAsync({ type: "nodebuffer" });

		// 2. Encrypt it with a password
		const encryptedBuffer = officeCrypto.encrypt(rawBuffer, { password: "DocxPassword123" });
		expect(officeCrypto.isEncrypted(encryptedBuffer)).toBe(true);

		const encryptedFile = new File([new Uint8Array(encryptedBuffer)], "strategic_plan.docx", {
			type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
		});

		// 3. Configure mock prompt
		setMockPasswordProvider((fileName) => {
			expect(fileName).toBe("strategic_plan.docx");
			return "DocxPassword123";
		});

		// 4. Extract text
		const extracted = await extractPromptFileText(encryptedFile, encryptedFile.type);
		expect(extracted).toContain("Strictly Confidential Strategic Plan 2027");
	}, 30000);

	it("gracefully handles user cancellation when prompted for password", async () => {
		const oc = await import("officecrypto-tool");
		const officeCrypto = oc.default ?? oc;
		const XLSXmod = await import("xlsx");
		const XLSX = XLSXmod.default ?? XLSXmod;

		const wb = XLSX.utils.book_new();
		const ws = XLSX.utils.aoa_to_sheet([["Data", 123]]);
		XLSX.utils.book_append_sheet(wb, ws, "Sheet1");
		const rawBuffer = XLSX.write(wb, { type: "buffer", bookType: "xlsx" });
		const encryptedBuffer = officeCrypto.encrypt(rawBuffer, { password: "Secret" });

		const encryptedFile = new File([new Uint8Array(encryptedBuffer)], "locked.xlsx", {
			type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
		});

		// User clicks Cancel / Skip (returns null)
		setMockPasswordProvider(() => null);

		const extracted = await extractPromptFileText(encryptedFile, encryptedFile.type);
		expect(extracted).toContain("Password entry cancelled by user");
	}, 30000);

	it("retries on incorrect password and succeeds when correct password is provided on attempt 2", async () => {
		const oc = await import("officecrypto-tool");
		const officeCrypto = oc.default ?? oc;
		const XLSXmod = await import("xlsx");
		const XLSX = XLSXmod.default ?? XLSXmod;

		const wb = XLSX.utils.book_new();
		const ws = XLSX.utils.aoa_to_sheet([["Code", "PASS"]]);
		XLSX.utils.book_append_sheet(wb, ws, "Sheet1");
		const rawBuffer = XLSX.write(wb, { type: "buffer", bookType: "xlsx" });
		const encryptedBuffer = officeCrypto.encrypt(rawBuffer, { password: "RightPassword" });

		const encryptedFile = new File([new Uint8Array(encryptedBuffer)], "retry.xlsx", {
			type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
		});

		let attempts = 0;
		setMockPasswordProvider((_, reason) => {
			attempts += 1;
			if (attempts === 1) {
				expect(reason).toBe("need_password");
				return "WrongPassword";
			}
			expect(reason).toBe("incorrect_password");
			return "RightPassword";
		});

		const extracted = await extractPromptFileText(encryptedFile, encryptedFile.type);
		expect(attempts).toBe(2);
		expect(extracted).toContain("Code,PASS");
	}, 30000);

	it("handles modal subscription and password submission correctly", async () => {
		let capturedRequestId = "";
		let capturedFileName = "";

		const unsubscribe = subscribePasswordModal((req) => {
			if (req) {
				capturedRequestId = req.id;
				capturedFileName = req.fileName;
			}
		});

		const requestPromise = requestFilePassword({
			fileName: "user_document.pdf",
			fileType: "pdf",
		});

		expect(capturedFileName).toBe("user_document.pdf");
		expect(capturedRequestId).toBeTruthy();

		submitFilePassword(capturedRequestId, "unlocked123");

		const result = await requestPromise;
		expect(result).toBe("unlocked123");

		unsubscribe();
	});
});
