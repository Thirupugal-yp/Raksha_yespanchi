import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scrollArea";
import { Skeleton } from "@/components/ui/skeleton";
import { Message } from "@/lib/message";
import { useGetPromptVersionQuery } from "@/lib/store";
import { GitCommit, RefreshCw, Save, Sparkles } from "lucide-react";
import { useMemo } from "react";

interface ReviewLatestVersionDialogProps {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	promptName?: string;
	latestVersionId?: number;
	latestVersionNumber?: number;
	latestCommitMessage?: string;
	latestCreatedAt?: string;
	currentMessages: Message[];
	currentProvider?: string;
	currentModel?: string;
	hasUnsavedChanges: boolean;
	onLoadLatest: () => void;
	onSaveAndLoadLatest?: () => Promise<void>;
	isSubmitting?: boolean;
}

export function ReviewLatestVersionDialog({
	open,
	onOpenChange,
	promptName = "Prompt",
	latestVersionId,
	latestVersionNumber,
	latestCommitMessage,
	latestCreatedAt,
	currentMessages,
	currentProvider,
	currentModel,
	hasUnsavedChanges,
	onLoadLatest,
	onSaveAndLoadLatest,
	isSubmitting = false,
}: ReviewLatestVersionDialogProps) {
	const { data: versionData, isLoading } = useGetPromptVersionQuery(latestVersionId ?? 0, {
		skip: !open || !latestVersionId,
	});

	const version = versionData?.version;
	const latestMessages = useMemo(() => {
		if (!version?.messages) return [];
		return version.messages.map((m, i) => {
			try {
				const parsed = typeof m.message === "string" ? JSON.parse(m.message) : m.message;
				return Message.fromLegacy(parsed, i);
			} catch {
				return Message.request(String(m.message || ""), i);
			}
		});
	}, [version?.messages]);

	const formattedDate = latestCreatedAt
		? new Date(latestCreatedAt).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
		: "";

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="max-w-3xl overflow-hidden p-6" data-testid="review-latest-version-dialog">
				<DialogHeader className="space-y-1.5">
					<div className="flex items-center gap-2">
						<DialogTitle className="text-lg font-semibold">Review Latest Published Version</DialogTitle>
						{latestVersionNumber !== undefined && (
							<Badge variant="outline" className="border-amber-500/30 bg-amber-500/10 text-amber-600 dark:text-amber-400">
								v{latestVersionNumber}
							</Badge>
						)}
					</div>
					<DialogDescription className="text-muted-foreground text-xs">
						Compare the latest published version of <strong>{promptName}</strong> with your current session before loading it. Your existing
						saved chats in Chat History will remain preserved.
					</DialogDescription>
				</DialogHeader>

				<Alert className="border-amber-500/30 bg-amber-500/5 py-2.5 text-amber-800 dark:text-amber-200">
					<GitCommit className="h-4 w-4 text-amber-500" />
					<AlertTitle className="text-xs font-semibold">
						Version {latestVersionNumber ?? "?"}: &ldquo;{latestCommitMessage || "Updated prompt"}&rdquo;
						{formattedDate ? ` · ${formattedDate}` : ""}
					</AlertTitle>
					<AlertDescription className="text-muted-foreground text-xs">
						{hasUnsavedChanges
							? "You have unsaved changes in your current session. You can save them before loading the latest version, or keep editing."
							: "Loading the latest version will switch your editor to v" + (latestVersionNumber ?? "") + " without deleting your previous saved sessions."}
					</AlertDescription>
				</Alert>

				<div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
					<div className="bg-muted/20 rounded-md border p-3">
						<div className="mb-2 flex items-center justify-between border-b pb-2">
							<span className="text-foreground flex items-center gap-1.5 font-semibold">
								<GitCommit className="h-3.5 w-3.5 text-blue-500" />
								Latest (v{latestVersionNumber ?? "?"})
							</span>
							<span className="text-muted-foreground text-[10px]">
								{[version?.provider, version?.model].filter(Boolean).join(" / ") || "default"}
							</span>
						</div>
						<ScrollArea className="h-56 pr-2">
							{isLoading ? (
								<div className="space-y-2">
									<Skeleton className="h-14 w-full" />
									<Skeleton className="h-14 w-full" />
								</div>
							) : latestMessages.length === 0 ? (
								<div className="text-muted-foreground py-6 text-center">No messages in this version.</div>
							) : (
								<div className="space-y-2">
									{latestMessages.map((msg, i) => (
										<div key={i} className="bg-background rounded border p-2">
											<span className="text-muted-foreground block text-[10px] font-bold uppercase">{msg.role}</span>
											<p className="mt-1 font-mono text-[11px] whitespace-pre-wrap">{msg.content || "(No text)"}</p>
										</div>
									))}
								</div>
							)}
						</ScrollArea>
					</div>

					<div className="rounded-md border border-amber-500/30 bg-amber-500/5 p-3">
						<div className="mb-2 flex items-center justify-between border-b border-amber-500/20 pb-2">
							<span className="flex items-center gap-1.5 font-semibold text-amber-600 dark:text-amber-400">
								<Sparkles className="h-3.5 w-3.5" />
								Your Current Session
								{hasUnsavedChanges && (
									<Badge variant="secondary" className="px-1.5 py-0 text-[10px]">
										Unsaved
									</Badge>
								)}
							</span>
							<span className="text-muted-foreground text-[10px]">
								{[currentProvider, currentModel].filter(Boolean).join(" / ") || "default"}
							</span>
						</div>
						<ScrollArea className="h-56 pr-2">
							<div className="space-y-2">
								{currentMessages.map((msg, i) => (
									<div key={i} className="bg-background rounded border border-amber-500/20 p-2">
										<span className="text-muted-foreground block text-[10px] font-bold uppercase">{msg.role}</span>
										<p className="mt-1 font-mono text-[11px] whitespace-pre-wrap">{msg.content || "(No text)"}</p>
									</div>
								))}
							</div>
						</ScrollArea>
					</div>
				</div>

				<DialogFooter className="flex flex-col items-stretch justify-between gap-2 border-t pt-3 sm:flex-row sm:items-center">
					<Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)} disabled={isSubmitting} className="text-xs">
						Keep Current Session
					</Button>
					<div className="flex flex-wrap items-center gap-2">
						{hasUnsavedChanges && onSaveAndLoadLatest && (
							<Button
								type="button"
								variant="outline"
								size="sm"
								onClick={() => void onSaveAndLoadLatest()}
								disabled={isSubmitting || isLoading}
								className="gap-1.5 text-xs"
							>
								<Save className="h-3.5 w-3.5" />
								Save Current & Load Latest
							</Button>
						)}
						<Button
							type="button"
							variant="default"
							size="sm"
							onClick={() => {
								onLoadLatest();
								onOpenChange(false);
							}}
							disabled={isSubmitting || isLoading}
							className="gap-1.5 text-xs"
						>
							<RefreshCw className="h-3.5 w-3.5" />
							{hasUnsavedChanges ? "Discard Unsaved & Load Latest" : "Load Latest Version"}
						</Button>
					</div>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}
