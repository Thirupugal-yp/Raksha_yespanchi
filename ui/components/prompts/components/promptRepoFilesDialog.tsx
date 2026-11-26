import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Download, FileText, Files, LoaderCircle, Paperclip, Search, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import type { StudioFileKind } from "../utils/fileStudio";

type LibraryFile = {
	id: string;
	filename: string;
	mime_type: string;
	size_bytes: number;
	source: "uploaded" | "generated";
	created_at: string;
};

type LibraryResponse = {
	files: LibraryFile[];
	total: number;
	limit: number;
	offset: number;
};

type PromptRepoFilesDialogProps = {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	canAttach?: boolean;
};

const PAGE_SIZE = 50;

function fileKind(filename: string): StudioFileKind {
	const extension = filename.split(".").pop()?.toLowerCase() || "";
	if (["pdf", "docx", "xlsx", "pptx", "png", "jpg", "csv", "html", "json", "md", "txt", "svg"].includes(extension)) {
		return extension as StudioFileKind;
	}
	if (extension === "jpeg" || extension === "webp" || extension === "gif") return "jpg";
	return "txt";
}

function formatBytes(bytes: number): string {
	if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
	const units = ["B", "KB", "MB", "GB"];
	const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
	return `${(bytes / 1024 ** index).toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

function formatDate(value: string): string {
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString();
}

async function responseError(response: Response): Promise<string> {
	try {
		const body = (await response.json()) as { error?: unknown; message?: unknown };
		if (typeof body.error === "string") return body.error;
		if (body.error && typeof body.error === "object" && "message" in body.error) {
			const message = (body.error as { message?: unknown }).message;
			if (typeof message === "string") return message;
		}
		if (typeof body.message === "string") return body.message;
	} catch {
		// Use the status-based fallback below.
	}
	return `Request failed (${response.status}).`;
}

export function PromptRepoFilesDialog({ open, onOpenChange, canAttach = true }: PromptRepoFilesDialogProps) {
	const [files, setFiles] = useState<LibraryFile[]>([]);
	const [total, setTotal] = useState(0);
	const [search, setSearch] = useState("");
	const [loading, setLoading] = useState(false);
	const [uploading, setUploading] = useState(false);
	const [workingFileID, setWorkingFileID] = useState("");
	const inputRef = useRef<HTMLInputElement>(null);

	const loadFiles = useCallback(
		async (offset = 0, append = false) => {
			setLoading(true);
			try {
				const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
				if (search.trim()) params.set("search", search.trim());
				const response = await fetch(`/api/prompt-repo/library/files?${params}`, { credentials: "include" });
				if (!response.ok) throw new Error(await responseError(response));
				const data = (await response.json()) as LibraryResponse;
				setFiles((previous) => (append ? [...previous, ...(data.files || [])] : data.files || []));
				setTotal(Number(data.total) || 0);
			} catch (error) {
				if (!append) setFiles([]);
				toast.error("Could not load Files", { description: error instanceof Error ? error.message : String(error) });
			} finally {
				setLoading(false);
			}
		},
		[search],
	);

	useEffect(() => {
		if (!open) return;
		const timer = setTimeout(() => void loadFiles(), search ? 180 : 0);
		return () => clearTimeout(timer);
	}, [open, search, loadFiles]);

	const visibleFiles = useMemo(() => files, [files]);

	const handleUpload = useCallback(
		async (selected: FileList | null) => {
			if (!selected?.length) return;
			setUploading(true);
			let uploaded = 0;
			try {
				for (const file of Array.from(selected)) {
					const body = new FormData();
					body.append("file", file);
					const response = await fetch("/api/prompt-repo/library/files", {
						method: "POST",
						credentials: "include",
						body,
					});
					if (!response.ok) throw new Error(`${file.name}: ${await responseError(response)}`);
					uploaded++;
				}
				toast.success(uploaded === 1 ? "File added to Files" : `${uploaded} files added to Files`);
				await loadFiles();
			} catch (error) {
				if (uploaded > 0) await loadFiles();
				toast.error("Upload did not finish", { description: error instanceof Error ? error.message : String(error) });
			} finally {
				setUploading(false);
				if (inputRef.current) inputRef.current.value = "";
			}
		},
		[loadFiles],
	);

	const downloadUrl = useCallback((file: LibraryFile, inline = false) => {
		const url = `/api/prompt-repo/library/files/${encodeURIComponent(file.id)}/download`;
		return inline ? `${url}?inline=1` : url;
	}, []);

	const handlePreview = useCallback(
		(file: LibraryFile) => {
			window.dispatchEvent(
				new CustomEvent("prompt-repo:studio", {
					detail: {
						phase: "done",
						title: file.filename,
						kind: fileKind(file.filename),
						downloadUrl: downloadUrl(file, true),
						log: "Saved file preview",
					},
				}),
			);
			onOpenChange(false);
		},
		[downloadUrl, onOpenChange],
	);

	const handleAttach = useCallback(
		async (file: LibraryFile) => {
			setWorkingFileID(file.id);
			try {
				const response = await fetch(downloadUrl(file), { credentials: "include" });
				if (!response.ok) throw new Error(await responseError(response));
				const blob = await response.blob();
				const attached = new File([blob], file.filename, { type: file.mime_type || blob.type || "application/octet-stream" });
				window.dispatchEvent(new CustomEvent("prompt-repo:attach-files", { detail: [attached] }));
				onOpenChange(false);
				toast.success("File attached to the chat");
			} catch (error) {
				toast.error("Could not attach file", { description: error instanceof Error ? error.message : String(error) });
			} finally {
				setWorkingFileID("");
			}
		},
		[downloadUrl, onOpenChange],
	);

	const handleDelete = useCallback(async (file: LibraryFile) => {
		if (!window.confirm(`Delete ${file.filename} from Files?`)) return;
		setWorkingFileID(file.id);
		try {
			const response = await fetch(`/api/prompt-repo/library/files/${encodeURIComponent(file.id)}`, {
				method: "DELETE",
				credentials: "include",
			});
			if (!response.ok) throw new Error(await responseError(response));
			setFiles((previous) => previous.filter((item) => item.id !== file.id));
			setTotal((previous) => Math.max(0, previous - 1));
			toast.success("File deleted");
		} catch (error) {
			toast.error("Could not delete file", { description: error instanceof Error ? error.message : String(error) });
		} finally {
			setWorkingFileID("");
		}
	}, []);

	const handleLoadMore = useCallback(() => {
		void loadFiles(files.length, true);
	}, [files.length, loadFiles]);

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="flex max-h-[85vh] max-w-4xl flex-col overflow-hidden">
				<DialogHeader className="shrink-0 pb-1">
					<div className="flex items-center gap-2">
						<Files className="text-primary size-5" />
						<DialogTitle>Files</DialogTitle>
					</div>
					<DialogDescription>
						Keep uploaded and generated files here. Attach a saved file to a chat when you need it again.
					</DialogDescription>
				</DialogHeader>

				<div className="flex shrink-0 flex-col gap-2 sm:flex-row">
					<div className="relative min-w-0 flex-1">
						<Search className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
						<Input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search files..." className="h-9 pl-8" />
					</div>
					<input ref={inputRef} type="file" multiple className="hidden" onChange={(event) => void handleUpload(event.target.files)} />
					<Button type="button" className="h-9 gap-2" onClick={() => inputRef.current?.click()} disabled={uploading}>
						{uploading ? <LoaderCircle className="size-4 animate-spin" /> : <Upload className="size-4" />}
						{uploading ? "Uploading…" : "Upload files"}
					</Button>
				</div>

				<div className="min-h-0 flex-1 overflow-y-auto rounded-md border">
					{loading && visibleFiles.length === 0 ? (
						<div className="text-muted-foreground flex min-h-44 items-center justify-center gap-2 text-sm">
							<LoaderCircle className="size-4 animate-spin" /> Loading files…
						</div>
					) : visibleFiles.length === 0 ? (
						<div className="flex min-h-44 flex-col items-center justify-center gap-2 px-6 text-center">
							<FileText className="text-muted-foreground/60 size-8" />
							<p className="text-sm font-medium">{search ? "No files match that search" : "No files saved yet"}</p>
							<p className="text-muted-foreground text-xs">Upload a file here, or generate one in the chat and it will appear here.</p>
						</div>
					) : (
						<ul className="divide-y">
							{visibleFiles.map((file) => {
								const busy = workingFileID === file.id;
								return (
									<li key={file.id} className="flex flex-col gap-2 px-3 py-3 sm:flex-row sm:items-center">
										<button type="button" className="flex min-w-0 flex-1 items-center gap-3 text-left" onClick={() => handlePreview(file)}>
											<FileText className="text-primary size-5 shrink-0" />
											<span className="min-w-0 flex-1">
												<span className="block truncate text-sm font-medium" title={file.filename}>
													{file.filename}
												</span>
												<span className="text-muted-foreground mt-0.5 flex flex-wrap items-center gap-x-2 text-xs">
													<span>{formatBytes(file.size_bytes)}</span>
													<span>{formatDate(file.created_at)}</span>
													<span>{file.source === "generated" ? "Generated" : "Uploaded"}</span>
												</span>
											</span>
										</button>
										<div className="flex shrink-0 items-center justify-end gap-1">
											<Button
												type="button"
												size="sm"
												variant="outline"
												className="h-8 gap-1.5"
												onClick={() => void handleAttach(file)}
												disabled={busy || !canAttach}
												title={canAttach ? "Attach file to the current chat" : "Open a prompt before attaching a file"}
											>
												{busy ? <LoaderCircle className="size-3.5 animate-spin" /> : <Paperclip className="size-3.5" />}
												Attach
											</Button>
											<a
												href={downloadUrl(file)}
												download={file.filename}
												className="hover:bg-muted inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium"
											>
												<Download className="size-3.5" /> Download
											</a>
											<Button
												type="button"
												size="icon"
												variant="ghost"
												className="text-muted-foreground hover:text-destructive size-8"
												aria-label={`Delete ${file.filename}`}
												onClick={() => void handleDelete(file)}
												disabled={busy}
											>
												{busy ? <LoaderCircle className="size-4 animate-spin" /> : <Trash2 className="size-4" />}
											</Button>
										</div>
									</li>
								);
							})}
						</ul>
					)}
				</div>

				<div className="text-muted-foreground flex shrink-0 items-center justify-between text-xs">
					<span>
						{visibleFiles.length} of {total} files • Up to 50 MB per upload
					</span>
					{files.length < total ? (
						<Button type="button" size="sm" variant="ghost" onClick={handleLoadMore} disabled={loading}>
							Load more
						</Button>
					) : null}
				</div>
			</DialogContent>
		</Dialog>
	);
}
