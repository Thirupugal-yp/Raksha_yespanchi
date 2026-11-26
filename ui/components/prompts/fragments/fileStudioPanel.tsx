import { useEffect, useMemo, useState } from "react";
import { Download, FileText, LoaderCircle, X } from "lucide-react";
import type { StudioEvent, StudioFileKind } from "../utils/fileStudio";
import { loadOfficePreview, type OfficePreviewResult } from "../utils/officePreview";

function kindLabel(kind?: StudioFileKind): string {
	switch (kind) {
		case "pdf":
			return "PDF document";
		case "docx":
			return "Word document";
		case "xlsx":
			return "Excel spreadsheet";
		case "pptx":
			return "PowerPoint";
		case "png":
		case "jpg":
			return "Image";
		default:
			return "Document";
	}
}

function previewMode(kind?: StudioFileKind, downloadUrl?: string): "pdf" | "image" | "office" | "page" | null {
	if (!downloadUrl || (!downloadUrl.startsWith("/api/prompt-repo/files/") && !downloadUrl.startsWith("/api/prompt-repo/library/files/")))
		return null;
	if (kind === "pdf") return "pdf";
	if (kind === "png" || kind === "jpg") return "image";
	if (kind === "docx" || kind === "xlsx" || kind === "pptx") return "office";
	return "page";
}

type FileStudioPanelProps = {
	onOpenChange?: (open: boolean) => void;
};

export function FileStudioPanel({ onOpenChange }: FileStudioPanelProps) {
	const [event, setEvent] = useState<StudioEvent | null>(null);
	const [officePreview, setOfficePreview] = useState<OfficePreviewResult | null>(null);
	const [officeLoading, setOfficeLoading] = useState(false);

	useEffect(() => {
		const onStudio = (ev: Event) => {
			const detail = (ev as CustomEvent<StudioEvent>).detail;
			if (!detail) return;
			if (detail.phase === "close") {
				setEvent(null);
				return;
			}
			setEvent((previous) => (detail.phase === "open" ? detail : { ...previous, ...detail }));
		};
		window.addEventListener("prompt-repo:studio", onStudio);
		return () => window.removeEventListener("prompt-repo:studio", onStudio);
	}, []);

	useEffect(() => {
		onOpenChange?.(Boolean(event));
	}, [event, onOpenChange]);

	const isReady = Boolean(
		event?.phase === "done" &&
		event.downloadUrl &&
		(event.downloadUrl.startsWith("/api/prompt-repo/files/") || event.downloadUrl.startsWith("/api/prompt-repo/library/files/")),
	);
	const mode = useMemo(() => previewMode(event?.kind, event?.downloadUrl), [event?.kind, event?.downloadUrl]);
	const inlinePreviewUrl = useMemo(() => {
		if (!isReady || !event?.downloadUrl) return "";
		const join = event.downloadUrl.includes("?") ? "&" : "?";
		return `${event.downloadUrl}${join}inline=1`;
	}, [isReady, event?.downloadUrl]);

	useEffect(() => {
		if (!isReady || mode !== "office" || !event?.downloadUrl) {
			setOfficePreview(null);
			setOfficeLoading(false);
			return;
		}
		const kind = event.kind as "docx" | "xlsx" | "pptx";
		const controller = new AbortController();
		setOfficeLoading(true);
		setOfficePreview(null);
		void loadOfficePreview({ url: event.downloadUrl, kind, signal: controller.signal }).then((result) => {
			if (controller.signal.aborted) return;
			setOfficePreview(result);
			setOfficeLoading(false);
		});
		return () => controller.abort();
	}, [isReady, mode, event?.downloadUrl, event?.kind]);

	if (!event) return null;

	return (
		<section className="border-border text-foreground flex h-full min-h-0 flex-col bg-[#eceff3] max-md:fixed max-md:inset-x-0 max-md:top-[18%] max-md:bottom-0 max-md:z-50 max-md:w-full max-md:rounded-t-2xl max-md:border-t max-md:shadow-2xl md:w-[min(460px,46%)] md:shrink-0 md:border-l">
			<div className="border-border/80 flex items-center justify-between border-b bg-white px-3 py-2.5 max-md:rounded-t-2xl">
				<div className="min-w-0">
					<p className="text-muted-foreground text-[11px] font-medium tracking-wide uppercase">Preview</p>
					<p className="text-foreground truncate text-sm font-semibold">{event.title || "Preparing file"}</p>
				</div>
				<button
					type="button"
					className="text-muted-foreground hover:bg-muted hover:text-foreground rounded-md p-1.5"
					onClick={() => setEvent(null)}
					aria-label="Close file panel"
				>
					<X className="size-4" />
				</button>
			</div>

			<div className="flex min-h-0 flex-1 flex-col p-3">
				{event.phase === "error" ? (
					<div className="ring-border/50 flex h-full items-center justify-center rounded-sm bg-white p-6 text-center shadow-sm ring-1">
						<p className="text-destructive text-sm">{event.log || "The file could not be created."}</p>
					</div>
				) : isReady && mode === "pdf" ? (
					<div className="h-full min-h-0 overflow-hidden rounded-sm bg-white shadow-[0_1px_2px_rgba(15,23,42,0.06),0_8px_24px_rgba(15,23,42,0.08)] ring-1 ring-black/5">
						<iframe title={event.title || "PDF preview"} src={inlinePreviewUrl} className="h-full w-full border-0 bg-white" />
					</div>
				) : isReady && mode === "image" ? (
					<div className="flex h-full min-h-0 items-center justify-center overflow-auto rounded-sm bg-white p-4 shadow-[0_1px_2px_rgba(15,23,42,0.06),0_8px_24px_rgba(15,23,42,0.08)] ring-1 ring-black/5">
						<img src={inlinePreviewUrl} alt={event.title || "Generated image"} className="max-h-full max-w-full object-contain" />
					</div>
				) : isReady && mode === "office" ? (
					<div className="h-full min-h-0 overflow-auto rounded-sm bg-white p-4 shadow-[0_1px_2px_rgba(15,23,42,0.06),0_8px_24px_rgba(15,23,42,0.08)] ring-1 ring-black/5">
						{officeLoading ? (
							<div className="flex h-full min-h-[160px] flex-col items-center justify-center gap-2 text-center">
								<LoaderCircle className="text-primary size-5 animate-spin" />
								<p className="text-sm text-zinc-600">Loading preview…</p>
							</div>
						) : officePreview?.error ? (
							<p className="text-destructive text-sm">{officePreview.error}</p>
						) : officePreview?.kind === "docx" && officePreview.html ? (
							<div
								className="prose prose-sm max-w-none text-zinc-800 [&_img]:max-w-full"
								dangerouslySetInnerHTML={{ __html: officePreview.html }}
							/>
						) : officePreview?.kind === "xlsx" && officePreview.sheets ? (
							<div className="space-y-5">
								{officePreview.sheets.map((sheet) => (
									<div key={sheet.name}>
										<p className="mb-2 text-xs font-semibold tracking-wide text-zinc-500 uppercase">{sheet.name}</p>
										<div className="overflow-x-auto">
											<table className="min-w-full border-collapse text-left text-xs text-zinc-800">
												<tbody>
													{sheet.rows.map((row, ri) => (
														<tr key={ri} className="border-b border-zinc-100">
															{row.map((cell, ci) => (
																<td key={ci} className="max-w-[180px] truncate px-2 py-1.5 align-top whitespace-nowrap">
																	{cell}
																</td>
															))}
														</tr>
													))}
												</tbody>
											</table>
										</div>
									</div>
								))}
							</div>
						) : officePreview?.kind === "pptx" && officePreview.slides ? (
							<div className="space-y-3">
								{officePreview.slides.map((slide, i) => (
									<div key={i} className="rounded-md border border-zinc-200 bg-zinc-50/80 px-3 py-3">
										<p className="text-[11px] font-medium tracking-wide text-zinc-400 uppercase">Slide {i + 1}</p>
										<p className="mt-1 text-sm font-semibold text-zinc-900">{slide.title}</p>
										{slide.bullets.length > 0 ? (
											<ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-5 text-zinc-700">
												{slide.bullets.map((b, bi) => (
													<li key={bi}>{b}</li>
												))}
											</ul>
										) : null}
									</div>
								))}
							</div>
						) : (
							<p className="text-sm text-zinc-500">No preview content.</p>
						)}
					</div>
				) : isReady ? (
					<div className="relative mx-auto flex h-full w-full max-w-[380px] items-stretch justify-center">
						<div aria-hidden className="absolute inset-x-3 top-3 bottom-2 rounded-sm bg-white/70 ring-1 ring-black/5" />
						<div aria-hidden className="absolute inset-x-1.5 top-5 bottom-1 rounded-sm bg-white/85 ring-1 ring-black/5" />
						<div className="relative z-10 flex h-[calc(100%-0.5rem)] w-full flex-col rounded-sm bg-white px-6 py-7 shadow-[0_1px_2px_rgba(15,23,42,0.06),0_10px_28px_rgba(15,23,42,0.1)] ring-1 ring-black/10">
							<div className="text-muted-foreground mb-5 flex items-center gap-2">
								<FileText className="size-4" />
								<span className="text-xs tracking-wide uppercase">{kindLabel(event.kind)}</span>
							</div>
							<p className="text-lg font-semibold text-zinc-900">{event.title || "Document"}</p>
							<p className="mt-3 text-sm leading-relaxed text-zinc-600">{event.log || "Your file is ready inside this preview."}</p>
							{event.previewMarkdown ? (
								<pre className="mt-5 min-h-0 flex-1 overflow-auto border-t border-zinc-100 pt-4 font-sans text-xs leading-5 whitespace-pre-wrap text-zinc-700">
									{event.previewMarkdown.slice(0, 1200)}
								</pre>
							) : (
								<div className="mt-8 space-y-3">
									<div className="h-2 w-11/12 rounded bg-zinc-100" />
									<div className="h-2 w-10/12 rounded bg-zinc-100" />
									<div className="h-2 w-9/12 rounded bg-zinc-100" />
									<div className="h-2 w-8/12 rounded bg-zinc-100" />
								</div>
							)}
						</div>
					</div>
				) : (
					<div className="relative mx-auto flex h-full w-full max-w-[380px] items-center justify-center">
						<div aria-hidden className="absolute inset-x-4 top-[14%] bottom-[12%] rounded-sm bg-white/70 ring-1 ring-black/5" />
						<div className="relative z-10 flex h-[74%] w-full flex-col items-center justify-center gap-3 rounded-sm bg-white px-6 text-center shadow-[0_1px_2px_rgba(15,23,42,0.06),0_10px_28px_rgba(15,23,42,0.1)] ring-1 ring-black/10">
							<LoaderCircle className="text-primary size-5 animate-spin" />
							<p className="text-sm font-medium text-zinc-800">{event.log || "Creating your pages…"}</p>
							<p className="text-xs text-zinc-500">{kindLabel(event.kind)}</p>
						</div>
					</div>
				)}
			</div>

			<div className="border-border/80 border-t bg-white px-3 py-3">
				{event.libraryFileId ? <p className="mb-2 text-center text-xs font-medium text-emerald-700">Saved in Files</p> : null}
				{event.libraryError ? <p className="mb-2 text-center text-xs text-amber-700">{event.libraryError}</p> : null}
				{isReady && event.downloadUrl ? (
						<a
							href={event.downloadUrl}
							download={event.title || undefined}
						className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-emerald-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-emerald-500"
						>
							<Download className="size-4" />
							Download {event.title || "file"}
						</a>
				) : (
					<p className="text-muted-foreground text-center text-xs">File preview stays in this panel — not a separate window.</p>
				)}
			</div>
		</section>
	);
}
