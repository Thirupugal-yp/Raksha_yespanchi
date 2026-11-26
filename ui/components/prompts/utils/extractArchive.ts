/** Unpack zip, tar, gzip, 7z, and rar archives for Prompt Repo import with password decryption support. */

import { toast } from "sonner";
import { isMemoryPressureHigh, MEMORY_BUDGETS, yieldToMainThread } from "./browserMemoryGuard";
import { extractZipInnerFiles } from "./extractZip";
import { requestFilePassword } from "./filePasswordService";

const MAX_ARCHIVE_ENTRIES = MEMORY_BUDGETS.MAX_SAFE_ARCHIVE_ENTRIES;
const MAX_ARCHIVE_BYTES = 500 * 1024 * 1024;
const SKIP_NAME_RE = /(^|\/)(__MACOSX|\.DS_Store|Thumbs\.db)(\/|$)/i;

export interface ArchiveExtractionOptions {
	password?: string;
	requestPassword?: (fileName: string, reason?: "need_password" | "incorrect_password") => Promise<string | null>;
}

function baseName(path: string): string {
	const parts = path.replace(/\\/g, "/").split("/");
	return parts[parts.length - 1] || path;
}

type ArchiveCtor = {
	init: (opts: { workerUrl: string }) => void;
	open: (file: File) => Promise<{
		extractFiles: () => Promise<unknown>;
		hasEncryptedData?: () => Promise<boolean | null>;
		usePassword?: (password: string) => Promise<void>;
	}>;
};

let archiveLoader: Promise<ArchiveCtor> | null = null;

async function loadArchiveReader(): Promise<ArchiveCtor> {
	if (!archiveLoader) {
		archiveLoader = (async () => {
			const workerMod = await import("libarchive.js/dist/worker-bundle.js?raw");
			const wasmMod = await import("libarchive.js/dist/libarchive.wasm?url");
			const wasmUrl = new URL(wasmMod.default, window.location.href).toString();
			const source = String(workerMod.default).replaceAll('new URL("libarchive.wasm",import.meta.url).href', JSON.stringify(wasmUrl));
			if (source === String(workerMod.default)) {
				throw new Error("Archive reader could not locate its decoder");
			}
			const workerUrl = URL.createObjectURL(new Blob([source], { type: "text/javascript" }));
			const mod = (await import("libarchive.js")) as { Archive: ArchiveCtor };
			mod.Archive.init({ workerUrl });
			return mod.Archive;
		})();
	}
	return archiveLoader;
}

function flattenExtracted(node: unknown, out: File[]) {
	if (!node || typeof node !== "object") return;
	if (typeof File !== "undefined" && node instanceof File) {
		const name = node.name || "file";
		if (!baseName(name) || SKIP_NAME_RE.test(name)) return;
		out.push(node);
		return;
	}
	for (const value of Object.values(node as Record<string, unknown>)) {
		flattenExtracted(value, out);
	}
}

async function extractWithLibarchive(
	file: File,
	opts?: ArchiveExtractionOptions,
): Promise<{ files: File[]; skipped: number; errors: string[] }> {
	const Archive = await loadArchiveReader();
	const opened = await Archive.open(file);
	let isEncrypted = false;
	try {
		if (typeof opened.hasEncryptedData === "function") {
			isEncrypted = Boolean(await opened.hasEncryptedData());
		}
	} catch {
		/* ignore */
	}

	let currentPassword = opts?.password;
	let attempt = 0;
	const maxAttempts = 3;

	while (isEncrypted && attempt < maxAttempts) {
		if (!currentPassword) {
			const reqFn =
				opts?.requestPassword ||
				((name: string, reason?: "need_password" | "incorrect_password") =>
					requestFilePassword({ fileName: name, fileType: "archive", reason }));
			const entered = await reqFn(file.name, attempt === 0 ? "need_password" : "incorrect_password");
			if (!entered) {
				return { files: [], skipped: 1, errors: [`Decryption cancelled for ${file.name}`] };
			}
			currentPassword = entered;
		}

		try {
			if (typeof opened.usePassword === "function") {
				await opened.usePassword(currentPassword);
				toast.success(`Unlocked encrypted archive: ${file.name}`);
			}
			break;
		} catch {
			attempt += 1;
			currentPassword = undefined;
			if (attempt >= maxAttempts) {
				return { files: [], skipped: 1, errors: [`Incorrect password for archive ${file.name}`] };
			}
		}
	}

	let tree: unknown;
	try {
		tree = await opened.extractFiles();
	} catch (err: unknown) {
		const errStr = String(err);
		if (/password|encrypted/i.test(errStr) && attempt < maxAttempts) {
			const reqFn =
				opts?.requestPassword ||
				((name: string, reason?: "need_password" | "incorrect_password") =>
					requestFilePassword({ fileName: name, fileType: "archive", reason }));
			const entered = await reqFn(file.name, "need_password");
			if (entered && typeof opened.usePassword === "function") {
				await opened.usePassword(entered);
				tree = await opened.extractFiles();
			}
		}
		if (!tree) throw err;
	}

	const flat: File[] = [];
	flattenExtracted(tree, flat);
	const files: File[] = [];
	const errors: string[] = [];
	let skipped = 0;
	if (flat.length > MAX_ARCHIVE_ENTRIES) {
		errors.push(`Archive contains ${flat.length} files. Capped to first ${MAX_ARCHIVE_ENTRIES} files to prevent browser memory exhaustion.`);
	}
	for (let i = 0; i < flat.length; i++) {
		const inner = flat[i];
		if (i > 0 && i % 20 === 0) {
			await yieldToMainThread();
			if (isMemoryPressureHigh()) {
				errors.push(`Archive extraction stopped at ${files.length} files: browser memory limit reached.`);
				skipped += (flat.length - files.length);
				break;
			}
		}
		if (files.length >= MAX_ARCHIVE_ENTRIES) {
			skipped += 1;
			continue;
		}
		if (inner.size <= 0) {
			skipped += 1;
			continue;
		}
		files.push(inner);
	}
	return { files, skipped, errors };
}

export function isPromptArchive(file: File, mimeType: string): boolean {
	const name = file.name.toLowerCase();
	const mime = (mimeType || "").toLowerCase();
	return (
		/\.(zip|tar|tar\.gz|tgz|gz|gzip|bz2|xz|7z|rar|tbz2|txz|cab|iso|jar|war|apk|ear|zst|tzst|whl|nupkg|msix|appx|appxbundle|aab|cbz|dmg|img|wim|msi|deb|rpm|appimage|pkg|lzh|lha|z|sfx)$/i.test(
			name,
		) ||
		mime === "application/zip" ||
		mime === "application/x-zip-compressed" ||
		mime.includes("gzip") ||
		mime.includes("x-tar") ||
		mime.includes("x-7z") ||
		mime.includes("rar") ||
		mime.includes("bzip") ||
		mime.includes("x-xz") ||
		mime.includes("x-iso9660") ||
		mime.includes("apple-diskimage") ||
		mime.includes("x-msi") ||
		mime.includes("debian.binary") ||
		mime.includes("x-rpm") ||
		mime.includes("lzh-compressed") ||
		mime.includes("java-archive") ||
		mime.includes("vnd.android.package") ||
		mime.includes("msix") ||
		mime.includes("appx")
	);
}

/** Inner files from a zip (JSZip) or from tar/gzip/7z/rar (libarchive). Supports encrypted archives. */
export async function extractArchiveInnerFiles(
	file: File,
	detectedMimeType?: string,
	opts?: ArchiveExtractionOptions,
): Promise<{
	files: File[];
	skipped: number;
	errors: string[];
}> {
	if (file.size > MAX_ARCHIVE_BYTES) {
		return {
			files: [],
			skipped: 1,
			errors: [`${file.name} exceeds the ${Math.round(MAX_ARCHIVE_BYTES / (1024 * 1024))} MB safe archive limit`],
		};
	}
	const lower = file.name.toLowerCase();
	const mime = (detectedMimeType || file.type || "").toLowerCase();
	const zipPackage = /\.(zip|jar|war|apk|ear|whl|nupkg|msix|appx|appxbundle|aab|cbz)$/i.test(lower);
	if (zipPackage || mime === "application/zip" || mime === "application/x-zip-compressed" || mime.includes("java-archive")) {
		const res = await extractZipInnerFiles(file);
		const hasEncrypted = res.errors.some((e) => /encrypted|password/i.test(e));
		if (hasEncrypted || (res.files.length === 0 && res.errors.length > 0)) {
			return extractWithLibarchive(file, opts);
		}
		return res;
	}
	return extractWithLibarchive(file, opts);
}
