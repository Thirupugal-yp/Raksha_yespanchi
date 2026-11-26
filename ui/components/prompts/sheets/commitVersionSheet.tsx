import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scrollArea";
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Message, MessageType } from "@/lib/message";
import { getErrorMessage } from "@/lib/store";
import { useCommitSessionMutation, useCreatePromptMutation, useCreateVersionMutation } from "@/lib/store/apis/promptsApi";
import { PromptSession, PromptSessionMessage, PromptVersionConflict } from "@/lib/types/prompts";
import { lazy, Suspense, useCallback, useEffect, useMemo, useState, type ComponentProps } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { usePromptContext } from "../context";
import { PromptConflictModal } from "../components/promptConflictModal";

const LazyMarkdown = lazy(() => import("@/components/ui/markdown").then((m) => ({ default: m.Markdown })));
const Markdown = (props: ComponentProps<typeof LazyMarkdown>) => (
	<Suspense fallback={null}>
		<LazyMarkdown {...props} />
	</Suspense>
);

interface CommitVersionFormData {
	commitMessage: string;
}

interface CommitVersionSheetProps {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	session: PromptSession;
	onCommitted: (versionId: number) => void;
}

function MessagePreview({
	sessionMessage,
	selected,
	onToggle,
}: {
	sessionMessage: PromptSessionMessage;
	selected: boolean;
	onToggle: () => void;
}) {
	const msg = useMemo(() => Message.deserialize(sessionMessage.message), [sessionMessage.message]);
	const role = msg.role;
	const content = msg.content;
	const hasToolCalls = msg.type === MessageType.CompletionResult && msg.toolCalls && msg.toolCalls.length > 0;

	return (
		<label
			className={cn(
				"group flex items-start gap-3 rounded-md border px-3 py-2.5 cursor-pointer transition-colors",
				selected ? "border-border" : "border-transparent",
			)}
		>
			<Checkbox checked={selected} onCheckedChange={onToggle} className="mt-1 shrink-0" />
			<div className="min-w-0 flex-1">
				<span className="text-xs font-medium uppercase">{role}</span>
				<div className="text-muted-foreground mt-1 line-clamp-3 text-sm">
					{hasToolCalls && !content ? (
						<span className="italic">Tool call: {msg.toolCalls!.map((tc) => tc.function.name).join(", ")}</span>
					) : content ? (
						<Markdown content={content} className="text-muted-foreground [&_*]:text-sm" />
					) : (
						<span className="italic">Empty message</span>
					)}
				</div>
			</div>
		</label>
	);
}

export function CommitVersionSheet({ open, onOpenChange, session, onCommitted }: CommitVersionSheetProps) {
	const { selectedPrompt, baseVersionId, loadLatestVersion, setUrlState, messages: currentDraftMessages } = usePromptContext();
	const [commitSession, { isLoading }] = useCommitSessionMutation();
	const [createPrompt, { isLoading: isCreatingPrompt }] = useCreatePromptMutation();
	const [createVersion, { isLoading: isCreatingVersion }] = useCreateVersionMutation();

	const [conflictData, setConflictData] = useState<PromptVersionConflict | null>(null);
	const [isConflictModalOpen, setIsConflictModalOpen] = useState(false);
	const [lastCommitData, setLastCommitData] = useState<{ commit_message: string; message_indices?: number[]; base_version_id?: number } | null>(null);

	const [selectedIndices, setSelectedIndices] = useState<Set<number>>(new Set());

	const {
		register,
		handleSubmit,
		reset,
		formState: { errors },
	} = useForm<CommitVersionFormData>({
		defaultValues: { commitMessage: "" },
	});

	// Reset form and select only the first message when sheet opens
	useEffect(() => {
		if (open) {
			reset({ commitMessage: "" });
			setSelectedIndices(new Set(session.messages.length > 0 ? [0] : []));
			setConflictData(null);
			setIsConflictModalOpen(false);
		}
	}, [open, reset, session?.messages?.length]);

	const toggleMessage = useCallback((index: number) => {
		setSelectedIndices((prev) => {
			const next = new Set(prev);
			if (next.has(index)) {
				next.delete(index);
			} else {
				next.add(index);
			}
			return next;
		});
	}, []);

	const allSelected = selectedIndices.size === session.messages.length;

	const toggleAll = useCallback(() => {
		if (allSelected) {
			setSelectedIndices(new Set());
		} else {
			setSelectedIndices(new Set(session.messages.map((_, i) => i)));
		}
	}, [allSelected, session.messages]);

	async function onSubmit(data: CommitVersionFormData) {
		if (selectedIndices.size === 0) {
			toast.error("Please select at least one message to commit");
			return;
		}
		const sortedIndices = Array.from(selectedIndices).sort((a, b) => a - b);
		const commitData: { commit_message: string; message_indices?: number[]; base_version_id?: number; force?: boolean } = {
			commit_message: data.commitMessage.trim(),
			base_version_id: session.version_id ?? baseVersionId ?? undefined,
		};
		// Only send message_indices if not all messages are selected
		if (!allSelected) {
			commitData.message_indices = sortedIndices;
		}
		setLastCommitData(commitData);

		try {
			const result = await commitSession({
				id: session.id,
				promptId: session.prompt_id,
				data: commitData,
			}).unwrap();
			toast.success("Version committed");
			reset();
			onCommitted(result.version.id);
			onOpenChange(false);
		} catch (err: any) {
			const status = err?.status ?? err?.data?.status_code;
			if (status === 409) {
				const conflict = (err?.data?.conflict || {}) as PromptVersionConflict;
				setConflictData(conflict);
				setIsConflictModalOpen(true);
				return;
			}
			toast.error("Failed to commit version", {
				description: getErrorMessage(err),
			});
		}
	}

	const handleConflictLoadLatest = useCallback(() => {
		setIsConflictModalOpen(false);
		onOpenChange(false);
		loadLatestVersion();
	}, [loadLatestVersion, onOpenChange]);

	const handleConflictForceOverwrite = useCallback(async () => {
		if (!lastCommitData) return;
		try {
			const result = await commitSession({
				id: session.id,
				promptId: session.prompt_id,
				data: {
					...lastCommitData,
					force: true,
					base_version_id: conflictData?.latest_version_id,
				},
			}).unwrap();
			toast.success("Version committed (overwritten)");
			setIsConflictModalOpen(false);
			reset();
			onCommitted(result.version.id);
			onOpenChange(false);
		} catch (err) {
			toast.error("Failed to overwrite version", { description: getErrorMessage(err) });
		}
	}, [commitSession, session.id, session.prompt_id, lastCommitData, conflictData, reset, onCommitted, onOpenChange]);

	const handleConflictSaveAsCopy = useCallback(async () => {
		try {
			const copyName = `${selectedPrompt?.name || "Prompt"} (My Version)`;
			const promptRes = await createPrompt({
				name: copyName,
				folder_id: selectedPrompt?.folder_id,
			}).unwrap();

			const sortedIndices = Array.from(selectedIndices).sort((a, b) => a - b);
			const msgsToCommit = (allSelected ? session.messages : sortedIndices.map((i) => session.messages[i])).map((m) => m.message);

			const verRes = await createVersion({
				promptId: promptRes.prompt.id,
				data: {
					commit_message: lastCommitData?.commit_message || "Copied version",
					messages: msgsToCommit,
					model_params: session.model_params,
					provider: session.provider,
					model: session.model,
				},
			}).unwrap();

			toast.success(`Saved as new prompt "${copyName}"`);
			setIsConflictModalOpen(false);
			onOpenChange(false);
			setUrlState({ promptId: promptRes.prompt.id, versionId: verRes.version.id, sessionId: null });
		} catch (err) {
			toast.error("Failed to save copy", { description: getErrorMessage(err) });
		}
	}, [selectedPrompt, createPrompt, session, selectedIndices, allSelected, lastCommitData, createVersion, onOpenChange, setUrlState]);

	return (
		<>
			<PromptConflictModal
				open={isConflictModalOpen}
				onOpenChange={setIsConflictModalOpen}
				conflict={conflictData}
				currentDraftMessages={currentDraftMessages}
				promptName={selectedPrompt?.name}
				onLoadLatest={handleConflictLoadLatest}
				onForceOverwrite={handleConflictForceOverwrite}
				onSaveAsCopy={handleConflictSaveAsCopy}
				isSubmitting={isLoading || isCreatingPrompt || isCreatingVersion}
			/>
			<Sheet open={open} onOpenChange={onOpenChange}>
			<SheetContent
				className="flex h-full flex-col p-8"
				onOpenAutoFocus={(e) => {
					e.preventDefault();
					document.getElementById("commitMessage")?.focus();
				}}
			>
				<form onSubmit={handleSubmit(onSubmit)} className="flex flex-1 flex-col overflow-hidden">
					<SheetHeader className="flex flex-col items-start">
						<SheetTitle>Commit as Version</SheetTitle>
						<SheetDescription>Select the messages to include in this version. Uncheck any messages you want to exclude.</SheetDescription>
					</SheetHeader>

					{/* Messages selection - scrollable */}
					<div className="mt-4 flex flex-1 flex-col overflow-hidden">
						<div className="mb-2 flex items-center justify-between">
							<Label className="text-sm">
								Messages ({selectedIndices.size}/{session.messages.length})
							</Label>
							<button type="button" onClick={toggleAll} className="text-muted-foreground hover:text-foreground text-xs transition-colors">
								{allSelected ? "Deselect all" : "Select all"}
							</button>
						</div>
						<ScrollArea className="flex-1 overflow-y-auto rounded-md border">
							<div className="space-y-1 p-2">
								{session.messages.map((sessionMsg, index) => (
									<MessagePreview
										key={sessionMsg.id}
										sessionMessage={sessionMsg}
										selected={selectedIndices.has(index)}
										onToggle={() => toggleMessage(index)}
									/>
								))}
							</div>
						</ScrollArea>
					</div>

					{/* Commit message + CTAs - always visible at bottom */}
					<div className="mt-4 shrink-0 space-y-4">
						<div className="space-y-2">
							<Label htmlFor="commitMessage">Commit Message</Label>
							<Input
								id="commitMessage"
								data-testid="commit-version-message"
								placeholder="Added system message for better context..."
								{...register("commitMessage", {
									required: "Commit message is required",
									validate: (v) => v.trim().length > 0 || "Commit message cannot be blank",
								})}
								autoFocus
							/>
							{errors.commitMessage ? (
								<p className="text-destructive text-xs">{errors.commitMessage.message}</p>
							) : (
								<p className="text-muted-foreground text-xs">
									Describe what changed in this version (e.g., &quot;Added error handling instructions&quot;)
								</p>
							)}
						</div>

						<SheetFooter className="flex flex-row items-center justify-end gap-2 p-0">
							<Button type="button" variant="outline" data-testid="commit-version-cancel" onClick={() => onOpenChange(false)}>
								Cancel
							</Button>
							<Button
								type="submit"
								data-testid="commit-version-submit"
								disabled={isLoading || selectedIndices.size === 0}
								className={selectedIndices.size === 0 ? "opacity-50" : ""}
							>
								{isLoading ? "Committing..." : "Commit Version"}
							</Button>
						</SheetFooter>
					</div>
				</form>
			</SheetContent>
		</Sheet>
		</>
	);
}