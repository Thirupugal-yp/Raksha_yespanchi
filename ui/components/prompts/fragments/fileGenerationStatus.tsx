import { CheckCircle2, Download, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import type { StudioEvent } from "../utils/fileStudio";

type GenerationStatus = {
	phase: "running" | "complete" | "submitted" | "failed";
	title: string;
	log: string;
	startedAt: number;
	finishedAt?: number;
	elapsedMs?: number;
	downloadUrl?: string;
};

const KIND_LABELS: Record<string, string> = {
	pdf: "PDF",
	docx: "Word document",
	xlsx: "Excel spreadsheet",
	pptx: "PowerPoint",
	png: "Image",
	jpg: "Image",
	csv: "CSV file",
	html: "HTML file",
	json: "JSON file",
	md: "Markdown file",
	txt: "Text file",
	svg: "SVG image",
};

function formatElapsed(ms: number): string {
	const totalSeconds = Math.max(0, Math.floor(ms / 1000));
	const minutes = Math.floor(totalSeconds / 60).toString().padStart(2, "0");
	const seconds = (totalSeconds % 60).toString().padStart(2, "0");
	return `${minutes}:${seconds}`;
}

export function FileGenerationStatus() {
	const [status, setStatus] = useState<GenerationStatus | null>(null);
	const [now, setNow] = useState(Date.now());

	useEffect(() => {
		let hideTimer: ReturnType<typeof setTimeout> | undefined;
		const onStudio = (ev: Event) => {
			const detail = (ev as CustomEvent<StudioEvent>).detail;
			if (!detail) return;
			if (hideTimer) clearTimeout(hideTimer);

			if (detail.phase === "close") {
				setStatus(null);
				return;
			}
			if (detail.phase === "open") {
				setStatus({
					phase: "running",
					title: KIND_LABELS[detail.kind || ""] || detail.title || "File",
					log: detail.log || "Preparing your file…",
					startedAt: Date.now(),
				});
				return;
			}
			if (detail.phase === "run" || detail.phase === "code") {
				setStatus((previous) => ({
					phase: "running",
					title: KIND_LABELS[detail.kind || ""] || detail.title || previous?.title || "File",
					log: detail.log || "Creating and checking your file…",
					startedAt: previous?.startedAt || Date.now(),
				}));
				return;
			}
			if (detail.phase === "done" || detail.phase === "submitted" || detail.phase === "error") {
				const downloadUrl =
					detail.phase === "done" && detail.downloadUrl?.startsWith("/api/prompt-repo/files/")
						? detail.downloadUrl
						: undefined;
				setStatus((previous) => {
					if (!previous) return null;
					const finishedAt = Date.now();
					const phase = detail.phase === "done" ? "complete" : detail.phase === "submitted" ? "submitted" : "failed";
					return {
						...previous,
						phase,
						title: KIND_LABELS[detail.kind || ""] || previous.title,
						log: detail.log || (phase === "complete" ? "Your file is ready." : phase === "submitted" ? "The provider accepted your request." : "See the response below for details."),
						finishedAt,
						elapsedMs: finishedAt - previous.startedAt,
						downloadUrl,
					};
				});
				// Keep download visible longer when a file link is ready.
				hideTimer = setTimeout(() => setStatus(null), downloadUrl ? 20000 : 4000);
			}
		};

		window.addEventListener("prompt-repo:studio", onStudio);
		return () => {
			window.removeEventListener("prompt-repo:studio", onStudio);
			if (hideTimer) clearTimeout(hideTimer);
		};
	}, []);

	useEffect(() => {
		if (!status || status.phase !== "running") return;
		const timer = setInterval(() => setNow(Date.now()), 1000);
		return () => clearInterval(timer);
	}, [status?.phase, status?.startedAt]);

	if (!status) return null;
	const elapsed = status.elapsedMs ?? now - status.startedAt;

	return (
		<div className="mx-auto w-full max-w-5xl px-4 pb-2">
			<div className="flex items-center gap-3 rounded-xl border border-border/70 bg-card px-3 py-2 shadow-sm">
				{status.phase !== "running" ? (
					<CheckCircle2 className="size-4 shrink-0 text-emerald-600" />
				) : (
					<LoaderCircle className="size-4 shrink-0 animate-spin text-primary" />
				)}
				<div className="min-w-0 flex-1">
					<p className="text-sm font-medium text-foreground" role="status" aria-live="polite">
						{status.phase === "complete"
							? `${status.title} ready`
							: status.phase === "submitted"
								? `${status.title} request submitted`
								: status.phase === "failed"
									? `${status.title} generation stopped`
									: `Creating your ${status.title.toLowerCase()}…`}
					</p>
					<p className="truncate text-xs text-muted-foreground">{status.log}</p>
				</div>
				{status.phase === "complete" && status.downloadUrl ? (
					<a
						href={status.downloadUrl}
						download
						className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
					>
						<Download className="size-3.5" />
						Download
					</a>
				) : null}
				<p className="shrink-0 text-xs tabular-nums text-muted-foreground" aria-live="off">
					{status.phase === "running" ? "Elapsed" : status.phase === "submitted" ? "Submitted in" : status.phase === "failed" ? "Stopped after" : "Time taken"}: {formatElapsed(elapsed)}
				</p>
			</div>
		</div>
	);
}
