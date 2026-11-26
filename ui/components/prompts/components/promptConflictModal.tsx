import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scrollArea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Message, MessageType } from "@/lib/message";
import { PromptVersionConflict } from "@/lib/types/prompts";
import { AlertTriangle, Copy, GitCommit, RefreshCw, ShieldAlert, Sparkles } from "lucide-react";
import { useMemo, useState } from "react";

interface PromptConflictModalProps {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	conflict: PromptVersionConflict | null;
	currentDraftMessages: Message[];
	promptName?: string;
	onLoadLatest: () => void;
	onForceOverwrite: () => Promise<void> | void;
	onSaveAsCopy: () => Promise<void> | void;
	isSubmitting?: boolean;
}

export function PromptConflictModal({
	open,
	onOpenChange,
	conflict,
	currentDraftMessages,
	promptName = "Prompt",
	onLoadLatest,
	onForceOverwrite,
	onSaveAsCopy,
	isSubmitting = false,
}: PromptConflictModalProps) {
	const [activeTab, setActiveTab] = useState<string>("compare");

	// Deserialize conflict version messages for comparison
	const teammateMessages = useMemo(() => {
		if (!conflict?.latest_messages) return [];
		return conflict.latest_messages.map((m, i) => {
			try {
				const parsed = typeof m.message === "string" ? JSON.parse(m.message) : m.message;
				return Message.fromLegacy(parsed, i);
			} catch {
				return Message.request(String(m.message || ""), i);
			}
		});
	}, [conflict?.latest_messages]);

	if (!conflict) return null;

	const formattedDate = conflict.latest_created_at
		? new Date(conflict.latest_created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
		: "just now";

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="max-w-3xl overflow-hidden p-6">
				<DialogHeader className="space-y-2">
					<div className="flex items-center gap-2">
						<div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-amber-500/10 text-amber-500">
							<AlertTriangle className="h-5 w-5" />
						</div>
						<div className="flex-1">
							<div className="flex items-center gap-2">
								<DialogTitle className="text-lg font-semibold">Concurrent Edit Conflict Detected</DialogTitle>
								<Badge variant="outline" className="border-amber-500/30 bg-amber-500/10 text-amber-600 dark:text-amber-400">
									Version Conflict
								</Badge>
							</div>
							<DialogDescription className="text-xs text-muted-foreground mt-0.5">
								Another team member published changes to <strong>{promptName}</strong> while you were editing.
							</DialogDescription>
						</div>
					</div>
				</DialogHeader>

				<Alert className="border-amber-500/30 bg-amber-500/5 text-amber-800 dark:text-amber-200 py-3">
					<ShieldAlert className="h-4 w-4 text-amber-500" />
					<AlertTitle className="text-sm font-semibold">Teammate Published Version {conflict.latest_version_number}</AlertTitle>
					<AlertDescription className="text-xs space-y-1">
						<p>
							Commit message: <em>&ldquo;{conflict.latest_commit_message || "Updated prompt"}&rdquo;</em> (published around {formattedDate})
						</p>
						<p className="text-muted-foreground">
							Saving directly now would overwrite your teammate&apos;s published version (Last-Write-Wins conflict). Choose how you would like to proceed:
						</p>
					</AlertDescription>
				</Alert>

				{/* Comparison Tabs */}
				<Tabs defaultValue="compare" value={activeTab} onValueChange={setActiveTab} className="w-full">
					<TabsList className="grid w-full grid-cols-2">
						<TabsTrigger value="compare" className="text-xs">
							Side-by-Side Review
						</TabsTrigger>
						<TabsTrigger value="teammate" className="text-xs">
							Teammate Version (v{conflict.latest_version_number})
						</TabsTrigger>
					</TabsList>

					<TabsContent value="compare" className="mt-3">
						<div className="grid grid-cols-2 gap-3 text-xs">
							{/* Teammate Published */}
							<div className="rounded-md border p-3 bg-muted/20">
								<div className="flex items-center justify-between pb-2 mb-2 border-b">
									<span className="font-semibold text-foreground flex items-center gap-1.5">
										<GitCommit className="h-3.5 w-3.5 text-blue-500" />
										Teammate v{conflict.latest_version_number}
									</span>
									<span className="text-[10px] text-muted-foreground">{teammateMessages.length} message(s)</span>
								</div>
								<ScrollArea className="h-56 pr-2">
									<div className="space-y-2">
										{teammateMessages.map((msg, i) => (
											<div key={i} className="rounded bg-background p-2 border">
												<span className="text-[10px] uppercase font-bold text-muted-foreground block">{msg.role}</span>
												<p className="mt-1 font-mono text-[11px] whitespace-pre-wrap line-clamp-6">{msg.content || "(No text)"}</p>
											</div>
										))}
									</div>
								</ScrollArea>
							</div>

							{/* Your Local Draft */}
							<div className="rounded-md border border-amber-500/30 p-3 bg-amber-500/5">
								<div className="flex items-center justify-between pb-2 mb-2 border-b border-amber-500/20">
									<span className="font-semibold text-amber-600 dark:text-amber-400 flex items-center gap-1.5">
										<Sparkles className="h-3.5 w-3.5" />
										Your Uncommitted Draft
									</span>
									<span className="text-[10px] text-muted-foreground">{currentDraftMessages.length} message(s)</span>
								</div>
								<ScrollArea className="h-56 pr-2">
									<div className="space-y-2">
										{currentDraftMessages.map((msg, i) => (
											<div key={i} className="rounded bg-background p-2 border border-amber-500/20">
												<span className="text-[10px] uppercase font-bold text-muted-foreground block">{msg.role}</span>
												<p className="mt-1 font-mono text-[11px] whitespace-pre-wrap line-clamp-6">{msg.content || "(No text)"}</p>
											</div>
										))}
									</div>
								</ScrollArea>
							</div>
						</div>
					</TabsContent>

					<TabsContent value="teammate" className="mt-3">
						<ScrollArea className="h-56 rounded-md border p-3">
							<div className="space-y-3">
								<div className="text-xs text-muted-foreground flex gap-4">
									<span>Model: <strong>{conflict.latest_model || "default"}</strong></span>
									<span>Provider: <strong>{conflict.latest_provider || "default"}</strong></span>
								</div>
								{teammateMessages.map((msg, i) => (
									<div key={i} className="rounded-md border p-2.5">
										<span className="text-xs font-semibold uppercase">{msg.role}</span>
										<pre className="mt-1 text-xs whitespace-pre-wrap font-mono text-muted-foreground">{msg.content}</pre>
									</div>
								))}
							</div>
						</ScrollArea>
					</TabsContent>
				</Tabs>

				{/* Resolution Choices */}
				<DialogFooter className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-2 pt-2 border-t">
					<Button
						type="button"
						variant="ghost"
						size="sm"
						onClick={() => onOpenChange(false)}
						disabled={isSubmitting}
						className="text-xs"
					>
						Keep Editing Locally
					</Button>

					<div className="flex flex-wrap items-center gap-2">
						{/* Option 1: Load Teammate Version (Review & Merge) */}
						<Button
							type="button"
							variant="outline"
							size="sm"
							onClick={onLoadLatest}
							disabled={isSubmitting}
							className="text-xs gap-1.5"
							title="Load teammate's changes into your editor"
						>
							<RefreshCw className="h-3.5 w-3.5 text-blue-500" />
							Review & Load Latest
						</Button>

						{/* Option 2: Save as New Copy (Branching) */}
						<Button
							type="button"
							variant="outline"
							size="sm"
							onClick={onSaveAsCopy}
							disabled={isSubmitting}
							className="text-xs gap-1.5 border-emerald-500/30 text-emerald-600 hover:bg-emerald-500/10 dark:text-emerald-400"
							title="Save your changes to a new prompt so both versions are kept"
						>
							<Copy className="h-3.5 w-3.5" />
							Save as New Copy
						</Button>

						{/* Option 3: Force Overwrite (Intentional Overwrite) */}
						<Button
							type="button"
							variant="destructive"
							size="sm"
							onClick={onForceOverwrite}
							disabled={isSubmitting}
							className="text-xs gap-1.5"
							title="Overwrite teammate's version with your draft"
						>
							<AlertTriangle className="h-3.5 w-3.5" />
							Force Overwrite
						</Button>
					</div>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}
