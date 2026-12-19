import { QueryErrorBanner } from "@/components/queryErrorBanner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuLabel,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/components/ui/dropdownMenu";
import { Input } from "@/components/ui/input";
import { SplitButton } from "@/components/ui/splitButton";
import { Message, MessageRole } from "@/lib/message";
import { getErrorMessage, useIsAuthEnabledQuery, useGetProviderGovernanceQuery } from "@/lib/store";
import {
	useCreateSessionMutation,
	useDeleteSessionMutation,
	useGetAssignableVirtualKeysQuery,
	useGetSessionsQuery,
	useGetVersionsQuery,
	useRenameSessionMutation,
	useUpdateSessionMutation,
} from "@/lib/store/apis/promptsApi";
import { ModelParams, PromptSession } from "@/lib/types/prompts";
import { cn } from "@/lib/utils";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
	Check,
	Eye,
	GitCommit,
	History,
	MoreHorizontal,
	PanelLeftClose,
	PanelLeftOpen,
	PencilIcon,
	Save,
	ShieldCheck,
	SlidersHorizontal,
	Trash2,
} from "lucide-react";
import { parseAsInteger, useQueryStates } from "nuqs";
import { useCallback, useEffect, useRef, useState, useMemo } from "react";
import { useHotkeys } from "react-hotkeys-hook";
import { toast } from "sonner";
import { usePromptContext } from "../context";
import { isPromptMemberRole } from "../utils/memberRole";
import { isVkSelection, toPromptVirtualKey } from "../utils/promptVirtualKeys";
import PromptHistoryControls from "./promptHistoryControls";

export default function PromptsViewHeader() {
	const {
		selectedPrompt,
		messages,
		setMessages: onMessagesChange,
		setCommitSheet,
		setDeletePromptDialog,
		setPromptAccessDialog,
		virtualKeyId,
		skillId,
		allowedProviders,
		allowedModels,
		allowedVirtualKeys,
		allowedSkills,
		mcpIncludeTools,
		modelParams,
		provider,
		model,
		variables,
		hasChanges,
		hasVersionChanges,
		hasSessionChanges,
		isStreaming,
		canUpdate,
		canDelete,
		selectedSession: fullSelectedSession,
		isSidebarOpen,
		toggleSidebar,
		isSettingsOpen,
		toggleSettings,
		teammateConflict,
		dismissTeammateConflict,
		loadLatestVersion,
	} = usePromptContext();

	const POLL_MS = 5000;
	const [authPollMs, setAuthPollMs] = useState(POLL_MS);
	const [vkPollMs, setVkPollMs] = useState(POLL_MS);
	const [provGovPollMs, setProvGovPollMs] = useState(POLL_MS);
	const { data: authStatus, error: authError } = useIsAuthEnabledQuery(undefined, { pollingInterval: authPollMs });
	const isUserRole = isPromptMemberRole(authStatus?.role);

	// Secret-free list of the Virtual Keys this login may use (see /api/prompt-repo/assignable-virtual-keys).
	const { data: assignableVks, error: vkError } = useGetAssignableVirtualKeysQuery(selectedPrompt?.id, {
		pollingInterval: vkPollMs,
	});
	const virtualKeysData = useMemo(
		() => ({ virtual_keys: (assignableVks?.virtual_keys ?? []).map(toPromptVirtualKey) }),
		[assignableVks],
	);

	const { data: providerGovData, error: provGovError } = useGetProviderGovernanceQuery(
		{ fromMemory: true },
		{
			pollingInterval: provGovPollMs,
		},
	);

	useEffect(() => {
		setAuthPollMs(authError ? 0 : POLL_MS);
	}, [authError]);
	useEffect(() => {
		setVkPollMs(vkError ? 0 : POLL_MS);
	}, [vkError]);
	useEffect(() => {
		setProvGovPollMs(provGovError ? 0 : POLL_MS);
	}, [provGovError]);

	const selectedVK = useMemo(
		() =>
			(virtualKeysData?.virtual_keys ?? []).find((vk) => vk.id === virtualKeyId),
		[virtualKeysData?.virtual_keys, virtualKeyId],
	);
	const vkScopeLabel = useMemo(() => {
		if (!selectedVK) return null;
		const cName = selectedVK.customer?.name || selectedVK.customers?.[0]?.name;
		const tName = selectedVK.team?.name || selectedVK.teams?.[0]?.name;
		if (cName) return `Customer: ${cName}`;
		if (tName) return `Team: ${tName}`;
		return null;
	}, [selectedVK]);

	const vkBudget = useMemo(() => selectedVK?.budgets?.[0], [selectedVK]);

	const providerBudget = useMemo(() => {
		if (!provider) return undefined;
		const targetProvider = provider.trim().toLowerCase();
		const gov = (providerGovData?.providers ?? []).find((p) => p.provider?.trim().toLowerCase() === targetProvider);
		if (!gov) return undefined;
		if (gov.budgets && gov.budgets.length > 0) return gov.budgets[0];
		return gov.budget;
	}, [providerGovData, provider]);

	const formatCost = (v?: number) => {
		const n = v ?? 0;
		if (n === 0) return "$0.00";
		if (n < 0.001) return `$${n.toFixed(5)}`;
		if (n < 1000) return `$${n.toFixed(4)}`;
		if (n >= 1_000_000) return `$${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
		return `$${n.toFixed(2)}`;
	};
	const formatLimit = (v?: number) => {
		const n = v ?? 0;
		if (n <= 0) return "Unlimited";
		if (n >= 1_000_000_000) return `$${(n / 1_000_000_000).toFixed(0)}B`;
		if (n >= 1_000_000) return `$${(n / 1_000_000).toFixed(0)}M`;
		if (n >= 1_000) return `$${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
		return `$${n.toFixed(2)}`;
	};

	const committedLabel = useMemo(() => {
		const version = selectedPrompt?.latest_version;
		const p = (model && provider) || version?.provider || provider;
		const m = model || version?.model;
		if (p && m) return `${String(p).toUpperCase()} — ${m}`;
		if (m) return m;
		return "No model selected";
	}, [selectedPrompt?.latest_version, provider, model]);

	const settingsAssigned = useMemo(() => {
		if (isUserRole) return true;
		const version = selectedPrompt?.latest_version;
		if (!version) return false;
		if ((version.provider || "") !== (provider || "") || (version.model || "") !== (model || "")) return false;
		const params = version.model_params || {};
		const savedVk = typeof params.virtual_key_id === "string" ? params.virtual_key_id : "";
		const currentVk = virtualKeyId && virtualKeyId !== "__auto__" && virtualKeyId !== "__none__" ? virtualKeyId : "";
		if (savedVk !== currentVk) return false;
		const sameList = (saved: unknown, current: string[] | null) => {
			const left = Array.isArray(saved) ? saved.filter((item): item is string => typeof item === "string").slice().sort() : [];
			const right = (current ?? []).slice().sort();
			return JSON.stringify(left) === JSON.stringify(right);
		};
		return (
			sameList(params.prompt_allowed_providers, allowedProviders) &&
			sameList(params.prompt_allowed_models, allowedModels) &&
			sameList(params.prompt_allowed_virtual_keys, allowedVirtualKeys)
		);
	}, [isUserRole, selectedPrompt?.latest_version, provider, model, virtualKeyId, allowedProviders, allowedModels, allowedVirtualKeys]);

	const [sessionsOpen, setSessionsOpen] = useState(false);
	const [retrieveOpen, setRetrieveOpen] = useState(false);

	const onSessionSaved = useCallback(
		(session: PromptSession) => {
			setCommitSheet({ open: true, session });
		},
		[setCommitSheet],
	);
	// UI state — persisted in URL query params
	const [{ sessionId: selectedSessionId, versionId: selectedVersionId }, setUrlState] = useQueryStates(
		{
			sessionId: parseAsInteger,
			versionId: parseAsInteger,
		},
		{ history: "replace" },
	);

	// Fetch versions and sessions for selected prompt
	const {
		data: versionsData,
		isError: versionsFailed,
		error: versionsError,
	} = useGetVersionsQuery(selectedPrompt?.id ?? "", { skip: !selectedPrompt?.id });
	const {
		data: sessionsData,
		isError: sessionsFailed,
		error: sessionsError,
	} = useGetSessionsQuery(selectedPrompt?.id ?? "", { skip: !selectedPrompt?.id });

	// Mutations
	const [createSession, { isLoading: isCreatingSession }] = useCreateSessionMutation();
	const [updateSession, { isLoading: isUpdatingSession }] = useUpdateSessionMutation();
	const [renameSession] = useRenameSessionMutation();
	const [deleteSession] = useDeleteSessionMutation();

	const handleDeleteSession = useCallback(
		async (sessionId: number) => {
			if (!selectedPrompt) return;
			try {
				await deleteSession({ id: sessionId, promptId: selectedPrompt.id }).unwrap();
				if (selectedSessionId === sessionId) {
					setUrlState({ sessionId: null, versionId: null });
				}
				toast.success("Chat deleted");
			} catch (err) {
				toast.error("Failed to delete chat", { description: getErrorMessage(err) });
			}
		},
		[selectedPrompt, deleteSession, selectedSessionId, setUrlState],
	);

	const versions = versionsData?.versions ?? [];
	const sessions = sessionsData?.sessions ?? [];

	const handleSelectVersion = useCallback(
		(versionId: number) => {
			setUrlState({ versionId, sessionId: null });
		},
		[setUrlState],
	);

	// Build model_params for persistence: VK id only (never a secret, never a direct API key).
	const buildSaveParams = useCallback((): ModelParams => {
		const { api_key_id: _legacyApiKeyId, prompt_allowed_api_keys: _legacyAllowedApiKeys, ...params } = { ...modelParams } as ModelParams;
		if (isVkSelection(virtualKeyId)) {
			params.virtual_key_id = virtualKeyId;
		}
		if (skillId.trim()) {
			params.skill_id = skillId.trim();
		}
		if (allowedProviders !== null) params.prompt_allowed_providers = [...allowedProviders];
		else if (provider) params.prompt_allowed_providers = [provider];

		if (allowedModels !== null) params.prompt_allowed_models = [...allowedModels];
		else if (model) params.prompt_allowed_models = [model];

		if (allowedVirtualKeys !== null) params.prompt_allowed_virtual_keys = [...allowedVirtualKeys];
		else if (isVkSelection(virtualKeyId)) params.prompt_allowed_virtual_keys = [virtualKeyId];

		if (allowedSkills) params.prompt_allowed_skills = allowedSkills;
		if (mcpIncludeTools) params.prompt_allowed_mcp_tools = mcpIncludeTools;
		return params;
	}, [
		modelParams,
		virtualKeyId,
		skillId,
		allowedProviders,
		provider,
		allowedModels,
		model,
		allowedVirtualKeys,
		allowedSkills,
		mcpIncludeTools,
	]);

	const handleSaveSession = useCallback(async () => {
		const needsAssignment = !isUserRole && !settingsAssigned;
		if (!selectedPrompt || (!hasChanges && !needsAssignment) || isStreaming) return;
		const data = {
			messages: Message.serializeForStorage(messages),
			model_params: buildSaveParams(),
			provider,
			model,
			variables: Object.keys(variables).length > 0 ? variables : undefined,
			assign_settings: !isUserRole,
		};
		try {
			if (selectedSessionId) {
				await updateSession({
					id: selectedSessionId,
					promptId: selectedPrompt.id,
					data: {
						...data,
						expected_updated_at: fullSelectedSession?.updated_at,
					},
				}).unwrap();
				toast.success(isUserRole ? "Session saved" : "Saved and assigned to the user");
			} else {
				const result = await createSession({
					promptId: selectedPrompt.id,
					data,
				}).unwrap();
				setUrlState({ sessionId: result.session.id, versionId: null });
				toast.success(isUserRole ? "Session saved" : "Saved and assigned to the user");
			}
		} catch (err: any) {
			const status = err?.status ?? err?.data?.status_code;
			if (status === 409) {
				toast.warning("Concurrent edit conflict", {
					description: "This session was modified by another user. Reload the latest session before saving.",
				});
				return;
			}
			toast.error("Failed to save session", { description: getErrorMessage(err) });
		}
	}, [
		selectedPrompt?.id,
		selectedSessionId,
		messages,
		buildSaveParams,
		provider,
		model,
		variables,
		createSession,
		updateSession,
		setUrlState,
		hasChanges,
		isStreaming,
		isUserRole,
		settingsAssigned,
	]);

	// Cmd+S / Ctrl+S to save session
	useHotkeys(
		"mod+s",
		() => handleSaveSession(),
		{
			preventDefault: true,
			enableOnFormTags: ["input", "textarea", "select"],
			enabled: !!selectedPrompt && !isCreatingSession && !isUpdatingSession && !isStreaming,
		},
		[handleSaveSession, selectedPrompt, isCreatingSession, isUpdatingSession, isStreaming],
	);

	const handleCommitVersion = useCallback(async () => {
		if (!selectedPrompt) return;
		if (!hasChanges) {
			if (fullSelectedSession && fullSelectedSession.id === selectedSessionId) {
				onSessionSaved(fullSelectedSession);
			}
			return;
		}
		try {
			// Always create a new session with current state before committing
			const result = await createSession({
				promptId: selectedPrompt.id,
				data: {
					messages: Message.serializeForStorage(messages),
					model_params: buildSaveParams(),
					provider,
					model,
					variables: Object.keys(variables).length > 0 ? variables : undefined,
				},
			}).unwrap();
			setUrlState({ sessionId: result.session.id, versionId: null });
			onSessionSaved(result.session);
		} catch (err) {
			toast.error("Failed to save session", { description: getErrorMessage(err) });
		}
	}, [
		selectedPrompt?.id,
		messages,
		buildSaveParams,
		provider,
		model,
		variables,
		createSession,
		setUrlState,
		onSessionSaved,
		hasChanges,
		fullSelectedSession,
		selectedSessionId,
	]);

	const handleRenameSession = useCallback(
		async (sessionId: number, name: string) => {
			if (!selectedPrompt) return;
			try {
				await renameSession({ id: sessionId, promptId: selectedPrompt.id, data: { name } }).unwrap();
			} catch (err) {
				toast.error("Failed to rename session", { description: getErrorMessage(err) });
			}
		},
		[selectedPrompt?.id, renameSession],
	);

	const handleClearConversation = useCallback(() => {
		const firstMsg = messages[0];
		if (firstMsg?.role === MessageRole.SYSTEM) {
			onMessagesChange([firstMsg]);
		} else {
			onMessagesChange([Message.system("")]);
		}
	}, [messages]);

	const selectedVersion = versions.find((v) => v.id === selectedVersionId);
	const latestVersion = versions.find((v) => v.is_latest);
	const displayVersion = selectedVersion ?? latestVersion;

	return (
		<div className="flex flex-col border-b">
			{teammateConflict ? (
				<div className="flex items-center justify-between gap-3 border-b border-amber-500/20 bg-amber-500/10 px-4 py-2 text-xs text-amber-800 dark:text-amber-300">
					<div className="flex min-w-0 items-center gap-2">
						<span className="flex h-2 w-2 animate-pulse rounded-full bg-amber-500" />
						<span className="truncate">
							<strong>Teammate update:</strong> Version {teammateConflict.latest_version_number}{" "}
							<em>(&quot;{teammateConflict.latest_commit_message}&quot;)</em> was published by another user. Review changes before saving.
						</span>
					</div>
					<div className="flex shrink-0 items-center gap-2">
						<Button
							variant="outline"
							size="sm"
							className="h-6 border-amber-500/30 px-2 text-[11px] text-amber-900 hover:bg-amber-500/20 dark:text-amber-200"
							onClick={loadLatestVersion}
						>
							Review & Load Latest
						</Button>
						<button
							type="button"
							className="px-1 text-[11px] text-amber-700 hover:text-amber-900 dark:text-amber-400 dark:hover:text-amber-100"
							onClick={dismissTeammateConflict}
						>
							Dismiss
						</button>
					</div>
				</div>
			) : null}
			{versionsFailed || sessionsFailed ? (
				<div className="px-4 pt-2">
					<QueryErrorBanner
						testId="prompts-header-query-error"
						message={getErrorMessage(versionsError || sessionsError) || "Failed to load versions or sessions."}
					/>
				</div>
			) : null}
			{/* Title and actions are stacked so badges never paint over the toolbar
			    (narrow widths used to overlap "Unpublished Changes" onto Clear/Files). */}
			<div className="flex flex-col gap-2 px-4 py-3">
				<div className="flex min-w-0 items-center gap-3 overflow-hidden">
					<Tooltip>
						<TooltipTrigger asChild>
							<Button
								variant="outline"
								size="icon"
								className="text-muted-foreground hover:text-foreground h-8 w-8 shrink-0"
								onClick={toggleSidebar}
								data-testid="header-toggle-sidebar"
								aria-label={isSidebarOpen ? "Collapse sidebar" : "Expand sidebar"}
							>
								{isSidebarOpen ? <PanelLeftClose className="h-4 w-4" /> : <PanelLeftOpen className="h-4 w-4" />}
							</Button>
						</TooltipTrigger>
						<TooltipContent side="bottom">{isSidebarOpen ? "Collapse prompts sidebar" : "Expand prompts sidebar"}</TooltipContent>
					</Tooltip>
					<h3 className="min-w-0 truncate font-semibold">
						{selectedPrompt?.name || "Playground"}
						{!isUserRole && hasChanges && <span className="text-destructive ml-1">*</span>}
					</h3>

					{/* Version Badge for Admin */}
					{!isUserRole && displayVersion && (
						<Badge variant={"secondary"} className="shrink-0">
							v{displayVersion.version_number}
						</Badge>
					)}
					{!isUserRole && hasVersionChanges && versions.length > 0 && (
						<Badge variant="outline" className="max-w-[12rem] shrink truncate" title="Unpublished Changes">
							Unpublished Changes
						</Badge>
					)}
					{!canUpdate && (
						<Badge
							variant="outline"
							className="gap-1 shrink-0 border-amber-500/40 bg-amber-500/10 text-xs text-amber-600 dark:text-amber-400"
							data-testid="prompt-view-only-badge"
						>
							<Eye className="h-3 w-3" />
							View Only
						</Badge>
					)}
				</div>
				<div className="flex flex-wrap items-center gap-2">
					{messages.length > 1 && (
						<Button
							variant="ghost"
							size="sm"
							className="h-8 gap-1.5"
							data-testid="header-clear"
							onClick={handleClearConversation}
							disabled={isStreaming}
						>
							<Trash2 className="h-4 w-4" />
							Clear Chat
						</Button>
					)}
					<PromptHistoryControls />
					<DropdownMenu open={retrieveOpen} onOpenChange={setRetrieveOpen}>
						<DropdownMenuTrigger asChild>
							<Button
								variant="outline"
								size="sm"
								className="h-8 gap-1.5 bg-transparent"
								data-testid="header-retrieve-chat"
								disabled={!selectedPrompt || isStreaming}
							>
								<History className="h-4 w-4" />
								Retrieve Chat
							</Button>
						</DropdownMenuTrigger>
						<DropdownMenuContent align="end" className="w-[22rem] p-0">
							<div className="border-b px-3 py-2">
								<p className="text-sm font-medium">Retrieve Chat</p>
								<p className="text-muted-foreground text-xs">Search, open, rename, or delete a previous chat.</p>
							</div>
							<Command>
								<CommandInput placeholder="Search by name, date, or user..." data-testid="header-retrieve-chat-search" />
								<CommandList className="max-h-72">
									<CommandEmpty>{sessions.length === 0 ? "No saved chats yet. Save a session first." : "No matching chats."}</CommandEmpty>
									<CommandGroup>
										{[...sessions].reverse().map((session) => (
											<SessionItem
												key={session.id}
												session={session}
												isSelected={selectedSessionId === session.id}
												showPreview
												onSelect={() => {
													setUrlState({ sessionId: session.id, versionId: null });
													setRetrieveOpen(false);
													toast.success("Chat retrieved");
												}}
												onRename={canUpdate ? (name) => handleRenameSession(session.id, name) : undefined}
												onDelete={canUpdate || canDelete ? () => handleDeleteSession(session.id) : undefined}
											/>
										))}
									</CommandGroup>
								</CommandList>
							</Command>
						</DropdownMenuContent>
					</DropdownMenu>
					{!isUserRole && (
						<>
							<SplitButton
								onClick={handleSaveSession}
								disabled={isCreatingSession || isUpdatingSession || isStreaming || !canUpdate}
								isLoading={isCreatingSession || isUpdatingSession}
								dropdownContent={{
									className: "w-72 p-0",
									open: sessionsOpen,
									onOpenChange: setSessionsOpen,
									children: (
										<Command>
											<CommandInput placeholder="Search sessions..." data-testid="header-sessions-search" />
											<CommandList>
												<CommandEmpty>No sessions found.</CommandEmpty>
												<CommandGroup>
													{sessions.map((session) => (
														<SessionItem
															key={session.id}
															session={session}
															isSelected={selectedSessionId === session.id}
															onSelect={() => {
																setUrlState({ sessionId: session.id, versionId: null });
																setSessionsOpen(false);
															}}
															onRename={canUpdate ? (name) => handleRenameSession(session.id, name) : undefined}
														/>
													))}
												</CommandGroup>
											</CommandList>
										</Command>
									),
								}}
								variant={"outline"}
								dropdownTrigger={{
									className: cn("bg-transparent"),
								}}
								button={{
									dataTestId: "header-save-session",
									className: "bg-transparent disabled:opacity-100 disabled:text-muted-foreground",
									disabled: (!hasChanges && (isUserRole || settingsAssigned)) || !canUpdate,
								}}
							>
								<Save className="h-4 w-4" />
								Save Session
							</SplitButton>
							<SplitButton
								onClick={handleCommitVersion}
								disabled={isCreatingSession || isStreaming || !canUpdate}
								dropdownContent={{
									className: "w-64 max-h-72 overflow-y-auto",
									children: (
										<>
											<DropdownMenuLabel>Versions</DropdownMenuLabel>
											<DropdownMenuSeparator />
											{versions.length === 0 ? (
												<div className="text-muted-foreground px-2 py-3 text-center text-sm">No versions yet</div>
											) : (
												versions.map((version) => (
													<DropdownMenuItem
														key={version.id}
														onClick={() => handleSelectVersion(version.id)}
														className="flex items-center justify-between gap-2"
													>
														<div className="flex min-w-0 flex-col">
															<span className="truncate text-sm">
																v{version.version_number}
																{version.is_latest && <span className="text-primary ml-1.5 text-xs">(latest)</span>}
															</span>
															<span className="text-muted-foreground truncate text-xs">
																{version.commit_message || "No commit message"}
															</span>
															<span className="text-muted-foreground text-xs">{formatSessionDate(version.created_at)}</span>
														</div>
														{selectedVersionId === version.id && <Check className="text-primary h-4 w-4 shrink-0" />}
													</DropdownMenuItem>
												))
											)}
										</>
									),
								}}
								variant={"outline"}
								dropdownTrigger={{
									className: cn("bg-transparent"),
								}}
								button={{
									dataTestId: "header-commit-version",
									className: "bg-transparent disabled:opacity-100 disabled:text-muted-foreground",
									disabled: !hasVersionChanges || !canUpdate,
								}}
							>
								<GitCommit className="h-4 w-4" />
								Commit Version
							</SplitButton>
							{!isUserRole && canUpdate && selectedPrompt && (
								<Button
									variant="outline"
									size="sm"
									className="h-8 gap-1.5 bg-transparent"
									data-testid="header-prompt-access-btn"
									onClick={() => setPromptAccessDialog({ open: true, prompt: selectedPrompt })}
								>
									<ShieldCheck className="text-primary h-4 w-4" />
									Access
								</Button>
							)}
							{selectedPrompt && ((!isUserRole && canUpdate) || canDelete) && (
								<DropdownMenu>
									<DropdownMenuTrigger asChild>
										<Button
											variant="outline"
											size="icon"
											className="h-8 w-8 bg-transparent"
											data-testid="header-prompt-actions"
											aria-label="Prompt actions"
										>
											<MoreHorizontal className="h-4 w-4" />
										</Button>
									</DropdownMenuTrigger>
									<DropdownMenuContent align="end">
										{!isUserRole && canUpdate && (
											<DropdownMenuItem
												className="cursor-pointer"
												data-testid="header-prompt-access"
												onClick={() => setPromptAccessDialog({ open: true, prompt: selectedPrompt })}
											>
												<ShieldCheck className="mr-2 h-4 w-4" />
												Manage Access
											</DropdownMenuItem>
										)}
										{canDelete && (
											<DropdownMenuItem
												variant="destructive"
												className="text-destructive focus:text-destructive cursor-pointer"
												data-testid="header-prompt-delete"
												onClick={() => setDeletePromptDialog({ open: true, prompt: selectedPrompt })}
											>
												<Trash2 className="mr-2 h-4 w-4" />
												Delete Prompt
											</DropdownMenuItem>
										)}
									</DropdownMenuContent>
								</DropdownMenu>
							)}
						</>
					)}
					<Tooltip>
						<TooltipTrigger asChild>
							<Button
								variant={isSettingsOpen ? "secondary" : "ghost"}
								size="icon"
								className="text-muted-foreground hover:text-foreground h-8 w-8 shrink-0"
								onClick={toggleSettings}
								data-testid="header-toggle-settings"
								aria-label={isSettingsOpen ? "Hide Settings panel" : "Show Settings panel"}
							>
								<SlidersHorizontal className="h-4 w-4" />
							</Button>
						</TooltipTrigger>
						<TooltipContent side="bottom">{isSettingsOpen ? "Hide Settings panel" : "Show Settings panel"}</TooltipContent>
					</Tooltip>
				</div>
			</div>
		</div>
	);
}

function formatSessionDate(dateStr: string): string {
	const date = new Date(dateStr);
	const month = date.toLocaleString("en-US", { month: "short" });
	const day = date.getDate();
	const hours = date.getHours();
	const minutes = date.getMinutes().toString().padStart(2, "0");
	const ampm = hours >= 12 ? "pm" : "am";
	const displayHours = (hours % 12 || 12).toString().padStart(2, "0");
	return `${month} ${day}, ${displayHours}:${minutes}${ampm}`;
}

function sessionPreview(session: PromptSession): string {
	const messages = Message.deserializeAll((session.messages || []).map((entry) => entry.message));
	for (const message of messages) {
		const content = message.content.trim();
		if (message.role === MessageRole.USER && content) return content.slice(0, 90);
	}
	for (const message of messages) {
		const content = message.content.trim();
		if (content) return content.slice(0, 90);
	}
	return session.model ? `${session.provider}/${session.model}` : "No messages yet";
}

function SessionItem({
	session,
	isSelected,
	onSelect,
	onRename,
	onDelete,
	showPreview = false,
}: {
	session: PromptSession;
	isSelected: boolean;
	onSelect: () => void;
	onRename?: (name: string) => void;
	onDelete?: () => void;
	showPreview?: boolean;
}) {
	const [isEditing, setIsEditing] = useState(false);
	const inputRef = useRef<HTMLInputElement>(null);

	const handleRenameSubmit = () => {
		const newName = inputRef.current?.value.trim() ?? "";
		if (!newName || newName === session.name) {
			setIsEditing(false);
			return;
		}
		onRename?.(newName);
		setIsEditing(false);
	};

	const dateLabel = formatSessionDate(session.created_at);
	const preview = showPreview ? sessionPreview(session) : "";

	if (isEditing) {
		return (
			<div className="flex items-center gap-2 rounded-sm px-2 py-1.5" onKeyDown={(e) => e.stopPropagation()}>
				<Input
					ref={inputRef}
					defaultValue={session.name}
					placeholder="Session name"
					className="h-auto border-none bg-transparent p-0 text-sm shadow-none focus-visible:border-none focus-visible:ring-0"
					data-testid="session-rename-input"
					autoFocus
					onKeyDown={(e) => {
						if (e.key === "Enter") handleRenameSubmit();
						if (e.key === "Escape") setIsEditing(false);
					}}
					onBlur={handleRenameSubmit}
				/>
			</div>
		);
	}

	return (
		<CommandItem
			value={`${session.id}-${dateLabel}-${session.name}-${session.user_id || ""}-${preview}`}
			onSelect={onSelect}
			className="group/item flex items-start justify-between gap-2 py-2"
		>
			<div className="flex min-w-0 flex-col gap-0.5">
				<span className="flex items-center gap-1.5 truncate text-sm">
					<span className="text-muted-foreground">{dateLabel}</span>
					{session.name && <span className="font-medium">{session.name}</span>}
					{session.user_id && (
						<span
							className="bg-muted text-muted-foreground max-w-[120px] truncate rounded px-1.5 py-0.5 text-[10px]"
							title={`User: ${session.user_id}`}
						>
							{session.user_id}
						</span>
					)}
				</span>
				{showPreview && preview ? <span className="text-muted-foreground line-clamp-2 text-[11px] leading-snug">{preview}</span> : null}
			</div>
			<div className="flex shrink-0 items-center gap-0.5 pt-0.5">
				{onRename && (
					<button
						type="button"
						aria-label="Rename session"
						data-testid="session-rename"
						onPointerDown={(e) => {
							e.preventDefault();
							e.stopPropagation();
						}}
						onClick={(e) => {
							e.preventDefault();
							e.stopPropagation();
							setIsEditing(true);
						}}
						className="hover:bg-muted focus:bg-muted rounded-sm p-1 opacity-0 transition-opacity group-hover/item:opacity-100 focus:opacity-100"
					>
						<PencilIcon className="text-muted-foreground hover:text-foreground h-3.5 w-3.5 cursor-pointer" />
					</button>
				)}
				{onDelete && (
					<button
						type="button"
						aria-label="Delete session"
						data-testid="session-delete"
						onPointerDown={(e) => {
							e.preventDefault();
							e.stopPropagation();
						}}
						onClick={(e) => {
							e.preventDefault();
							e.stopPropagation();
							onDelete();
						}}
						className="hover:bg-muted focus:bg-muted rounded-sm p-1 opacity-0 transition-opacity group-hover/item:opacity-100 focus:opacity-100"
					>
						<Trash2 className="text-muted-foreground hover:text-destructive h-3.5 w-3.5 cursor-pointer" />
					</button>
				)}
				{isSelected && <Check className="text-primary h-4 w-4" />}
			</div>
		</CommandItem>
	);
}
