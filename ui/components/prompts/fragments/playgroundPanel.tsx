import { ScrollArea } from "@/components/ui/scrollArea";
import { MessagesView } from "../components/messagesView/rootMessageView";
import { NewMessageInputView } from "../components/newMessageInputView";
import { FileGenerationStatus } from "./fileGenerationStatus";
import { FileStudioPanel } from "./fileStudioPanel";
import { cn } from "@/lib/utils";
import { UploadCloud } from "lucide-react";
import { useCallback, useRef, useState } from "react";

export function PlaygroundPanel() {
	const [isDragging, setIsDragging] = useState(false);
	const [studioOpen, setStudioOpen] = useState(false);
	const dragCounterRef = useRef(0);

	const handleDragEnter = useCallback((e: React.DragEvent) => {
		e.preventDefault();
		e.stopPropagation();
		dragCounterRef.current++;
		if (e.dataTransfer.types.includes("Files")) {
			setIsDragging(true);
		}
	}, []);

	const handleDragLeave = useCallback((e: React.DragEvent) => {
		e.preventDefault();
		e.stopPropagation();
		dragCounterRef.current--;
		if (dragCounterRef.current <= 0) {
			dragCounterRef.current = 0;
			setIsDragging(false);
		}
	}, []);

	const handleDragOver = useCallback((e: React.DragEvent) => {
		e.preventDefault();
		e.stopPropagation();
	}, []);

	const handleDrop = useCallback((e: React.DragEvent) => {
		e.preventDefault();
		e.stopPropagation();
		dragCounterRef.current = 0;
		setIsDragging(false);

		const files = e.dataTransfer.files;
		if (files && files.length > 0) {
			window.dispatchEvent(
				new CustomEvent("prompt-repo:attach-files", {
					detail: Array.from(files),
				}),
			);
		}
	}, []);

	const handleStudioOpenChange = useCallback((open: boolean) => {
		setStudioOpen(open);
	}, []);

	return (
		<div
			className="custom-scrollbar relative flex h-full min-h-0 flex-1 overflow-hidden overscroll-none"
			onDragEnter={handleDragEnter}
			onDragLeave={handleDragLeave}
			onDragOver={handleDragOver}
			onDrop={handleDrop}
		>
			{isDragging && (
				<div className="border-primary bg-background/85 animate-in fade-in-0 pointer-events-none absolute inset-0 z-50 flex flex-col items-center justify-center border-2 border-dashed backdrop-blur-md duration-200 select-none">
					<div className="border-primary/20 bg-card/90 flex max-w-md flex-col items-center gap-3 rounded-2xl border p-8 text-center shadow-2xl">
						<div className="border-primary/30 bg-primary/10 text-primary rounded-full border p-4 shadow-md">
							<UploadCloud className="h-10 w-10 animate-bounce" />
						</div>
						<div>
							<h3 className="text-foreground text-base font-semibold">Drop files anywhere to attach</h3>
							<p className="text-muted-foreground mt-1 text-xs leading-relaxed">
								Supports Code, Images, PDFs, Word, Excel, PowerPoint, Audio, and Zip archives
							</p>
						</div>
					</div>
				</div>
			)}

			{/* Chat column — shrinks when preview opens so the file stays inside the same UI */}
			<div className={cn("flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden", studioOpen && "max-md:pb-[min(72vh,640px)]")}>
				<ScrollArea className="min-h-0 flex-1 scroll-mb-12 overflow-y-auto" viewportClassName="no-table">
					<MessagesView />
				</ScrollArea>
				{/* Avoid a second floating status strip while the in-UI preview panel is open */}
				{!studioOpen ? <FileGenerationStatus /> : null}
				<NewMessageInputView />
			</div>

			{/* Mobile dimmer behind the preview sheet */}
			{studioOpen ? (
				<button
					type="button"
					aria-label="Close file preview"
					className="fixed inset-0 z-40 bg-black/30 md:hidden"
					onClick={() => window.dispatchEvent(new CustomEvent("prompt-repo:studio", { detail: { phase: "close" } }))}
				/>
			) : null}

			{/* Integrated preview column (sheet on mobile, side panel on desktop) */}
			<FileStudioPanel onOpenChange={handleStudioOpenChange} />
		</div>
	);
}
