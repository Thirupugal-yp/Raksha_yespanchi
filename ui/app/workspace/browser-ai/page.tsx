import React, { useState, useEffect, useMemo, useRef, useCallback } from "react";
import { parseAsStringLiteral, useQueryState } from "nuqs";
import {
	Globe,
	RefreshCw,
	Shield,
	ShieldCheck,
	Plus,
	Search,
	CheckCircle2,
	AlertTriangle,
	AlertCircle,
	Copy,
	Check,
	Eye,
	EyeOff,
	Download,
	ExternalLink,
	Activity,
	Terminal,
	FileText,
	ChevronLeft,
	ChevronRight,
	CornerDownRight,
	Trash2,
	RotateCcw,
	Pencil,
	X,
	SlidersHorizontal,
	Zap,
	BrainCircuit,
	Radio,
	FileKey,
	Upload,
	Bot,
	Save,
	Paperclip,
	Loader2,
	Compass,
	ChevronDown,
	MoreHorizontal,
	PowerOff,
	PauseCircle,
	PlayCircle,
	Pause,
	Play,
	HardDriveDownload,
	Mail,
	Send,
	FileSpreadsheet,
	KeyRound,
	Clock,
	Building2,
	ArrowUpDown,
	ArrowUp,
	ArrowDown,
	Camera,
	FileCode,
	Server,
	Sparkles,
} from "lucide-react";
import { PRODUCT_NAME, GUARD_LOCAL_BASE } from "@/lib/constants/config";
import { BrowserAiScopeSidebar } from "@/components/filters/browserAiScopeSidebar";
import {
	DEFAULT_BROWSER_AI_SCOPE,
	isCommonScope,
	rowIsInheritedCommon,
	rowsVisibleInScope,
	scopeActiveLabel,
	scopeNeedsEntityPick,
	scopePayloadFromSelection,
	type BrowserAiScopeSelection,
} from "./browserAiScope";
import { getDeploymentOrigin } from "@/lib/utils/port";
import { getProviderLabel } from "@/lib/constants/logs";
import { useGetProvidersQuery, useGetAllKeysQuery } from "@/lib/store/apis/providersApi";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
	AlertDialog,
	AlertDialogAction,
	AlertDialogCancel,
	AlertDialogContent,
	AlertDialogDescription,
	AlertDialogFooter,
	AlertDialogHeader,
	AlertDialogTitle,
} from "@/components/ui/alertDialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent } from "@/components/ui/tabs";
import { DataTablePagination } from "@/components/table/dataTablePagination";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import {
	DropdownMenu,
	DropdownMenuCheckboxItem,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuLabel,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/components/ui/dropdownMenu";
import { Textarea } from "@/components/ui/textarea";
import { PolicyTargetWebsitesSelector } from "./PolicyTargetWebsitesSelector";
import { normalizeTargetDomain, groupTargetsByParent, relatedHostsForDomain, relatedHostOptions, HOST_ROLE_OPTIONS, hostRoleLabel, type HostRole } from "./relatedHosts";
import { buildAttachmentPreview, type AttachmentPreviewKind, type AttachmentSheetPreview } from "./attachmentPreview";
import type { RelatedHostEntry } from "./browserAiTypes";
import {
	predictReasonLabel,
	logFileStatusLine,
	logExtractedTextFromPrompt,
	logExtractedText,
	isFileUploadLog,
	logHasStoredAttachment,
	parseBrowserAiLogMetadata,
	logMonitorLabel,
	logMatchedWords,
	logMatchedWordsForView,
	logAttachmentLabel,
	logUserCaption,
	securityVerdictFromLog,
	isClipboardLog,
	isClipboardCopyLog,
	logClipboardPromptText,
	isDragDropLog,
	logDragDropPromptText,
	isScreenshotLog,
	logScreenshotPromptText,
	isDownloadLog,
	logDownloadPromptText,
	normalizeLogAction,
} from "./browserAiLogHelpers";
import {
	guardRuleNoticeCopy,
	guardRuleActionHint,
} from "./browserAiGuardHelpers";
import { ExportFormatsDropdown } from "@/components/exportFormatsDropdown";
import type { ExportFormatsPayload } from "@/components/exportFormatsDropdown";

import { useToast } from "@/hooks/use-toast";
import {
	useGetBrowserAiLogsQuery,
	useGetBrowserAiOverviewDashboardQuery,
	useClearBrowserAiLogsMutation,
	useDeleteBrowserAiLogsMutation,
	useGetBrowserAiSearchLogsQuery,
	useClearBrowserAiSearchLogsMutation,
	useDeleteBrowserAiSearchLogsMutation,
	useGetBrowserAiRulesQuery,
	useCreateBrowserAiRuleMutation,
	useUpdateBrowserAiRuleMutation,
	useDeleteBrowserAiRuleMutation,
	useGenerateBrowserAiRegexFromPolicyMutation,
	useGetBrowserAiControlsQuery,
	useUpdateBrowserAiControlsMutation,
	useResetBrowserAiControlsMutation,
	useGetOllamaStatusQuery,
	useGetBrowserAiTargetsQuery,
	useCreateBrowserAiTargetMutation,
	useUpdateBrowserAiTargetMutation,
	useDeleteBrowserAiTargetMutation,
	useGetBrowserAiAgentsQuery,
	useGetBrowserAiAgentExtensionHistoryQuery,
	useClearBrowserAiAgentExtensionHistoryMutation,
	useGetBrowserAiSetupInfoQuery,
	useGetBrowserAiRebuildHistoryQuery,
	useGetBrowserAiAgentSettingsQuery,
	useSaveBrowserAiUninstallKeyMutation,
	useBulkDeleteBrowserAiAgentsMutation,
	useRemoteUninstallBrowserAiAgentMutation,
	usePauseBrowserAiAgentMutation,
	useResumeBrowserAiAgentMutation,
	useClearBrowserAiAgentTamperMutation,
	useAllowReinstallBrowserAiAgentMutation,
	useLazyGetBrowserAiAgentUninstallKeyQuery,
	useRotateBrowserAiAgentUninstallKeyMutation,
	useDeleteBrowserAiAgentMutation,
	useSendBrowserAiWarningEmailMutation,
	useAuthorizeAiSessionMutation,
	AuthorizeAISessionResponse,
	useGetBrowserAiInsightStatsQuery,
	useUpdateBrowserAiAgentContactEmailMutation,
	useGetBrowserAiAgentEmailsQuery,
	BrowserAILogEntry,
	BrowserAISearchLogEntry,
	BrowserGuardRule,
	BrowserControlSettings,
	BrowserTargetWebsite,
	BrowserAIAgent,
	BrowserAIAgentExtensionStatusEvent,
	BrowserAIAgentExtensionInstance,
} from "@/lib/store/apis/browserAiApi";
import { getErrorMessage, useGetSMTPConfigQuery } from "@/lib/store";
import { getApiBaseUrl } from "@/lib/utils/port";
import { GuardBotOutsourceModelPicker } from "./guardBotModelPickers";
import { logActionBadge, getPlatformBadge } from "./logBadges";
import { LogPromptPreviewCell } from "./logPromptPreviewCell";
import { formatLogDate, formatLogTime } from "./browserAiFormat";
import { RegexLiveTestPanel } from "./regexLiveTestPanel";
import { GuardRuleImportDialog, downloadGuardRulesTemplate } from "./guardRuleImportDialog";
import { TargetImportDialog, downloadTargetsTemplate } from "./targetImportDialog";
import { CorporateAIWorkspaceCard } from "./CorporateAIWorkspaceCard";
import { OverviewDashboard, type OverviewWindow } from "./overviewDashboard";
import {
	TargetDesktopApps,
	type DesktopAppFlagUpdates,
	findTargetForDesktopApp,
	type TargetDesktopAppDef,
} from "./TargetDesktopApps";

const BROWSER_AI_TABS = ["overview", "targets", "target-apps", "rules", "logs", "search-logs", "setup", "agents", "telemetry", "settings"] as const;
type BrowserAiTab = (typeof BROWSER_AI_TABS)[number];

function formatExtensionDuration(milliseconds: number): string {
	const totalSeconds = Math.max(0, Math.floor(milliseconds / 1000));
	const days = Math.floor(totalSeconds / 86400);
	const hours = Math.floor((totalSeconds % 86400) / 3600);
	const minutes = Math.floor((totalSeconds % 3600) / 60);
	const seconds = totalSeconds % 60;
	const parts = [
		days ? `${days}d` : "",
		hours ? `${hours}h` : "",
		minutes ? `${minutes}m` : "",
	].filter(Boolean);
	if (parts.length === 0 || days === 0) parts.push(`${seconds}s`);
	return parts.join(" ");
}

const EXT_BROWSER_LABELS: Record<string, string> = {
	chrome: "Chrome", edge: "Edge", brave: "Brave", opera: "Opera",
	vivaldi: "Vivaldi", firefox: "Firefox", safari: "Safari",
};

/**
 * Live window for extension copies. Wide on purpose: agents poll is ~10s and keepalive
 * gaps used to flip Connected ↔ Chrome:On every refresh (looked like "moving").
 */
const EXT_LIVE_CONNECTED_SEC = 180;

function isLiveConnectedCopy(c: BrowserAIAgentExtensionInstance, nowMs: number): boolean {
	if ((c.status || "").toLowerCase() !== "connected") return false;
	const lastSec = Number(c.last_seen || 0);
	// Trust status alone when last_seen missing — still Connected on Guard.
	if (!lastSec) return true;
	return nowMs / 1000 - lastSec <= EXT_LIVE_CONNECTED_SEC;
}

/** Compact static timestamp for Extension / Guard cells (no live ticking). */
function formatSinceShort(ms: number): string {
	if (!ms || Number.isNaN(ms)) return "";
	return new Date(ms).toLocaleString([], {
		day: "numeric",
		month: "short",
		hour: "2-digit",
		minute: "2-digit",
	});
}

/**
 * Guard Agents table: live-connected extension copies (deduped).
 * Display rule (callers):
 * - 0 copies → fall through to Connected / Off / Installed badges
 * - 1 copy  → show single "Connected" (not per-browser list)
 * - 2+ copies → show each browser copy (never the generic Connected badge)
 */
function extensionCopies(
	agent?: { extension_instances?: BrowserAIAgentExtensionInstance[] } | null,
	nowMs: number = Date.now(),
): BrowserAIAgentExtensionInstance[] {
	const rawList = agent?.extension_instances;
	if (!Array.isArray(rawList)) return [];
	const valid = rawList.filter((c) => c && c.id);
	const live = valid.filter((c) => isLiveConnectedCopy(c, nowMs));
	if (live.length === 0) return [];

	// Dedupe identical ids; keep distinct live install copies (multi-profile / multi-browser OK).
	const byId = new Map<string, BrowserAIAgentExtensionInstance>();
	for (const c of live) {
		const prev = byId.get(c.id);
		if (!prev || Number(c.last_seen || 0) >= Number(prev.last_seen || 0)) {
			byId.set(c.id, c);
		}
	}
	return [...byId.values()].sort((a, b) => {
		const ba = (a.browser || "").toLowerCase();
		const bb = (b.browser || "").toLowerCase();
		if (ba !== bb) return ba.localeCompare(bb);
		return Number(a.status_since || a.last_seen || 0) - Number(b.status_since || b.last_seen || 0);
	});
}

function extensionCopyLabels(copies: BrowserAIAgentExtensionInstance[]): string[] {
	const seen: Record<string, number> = {};
	return copies.map((c) => {
		const key = (c.browser || "").toLowerCase();
		const base = EXT_BROWSER_LABELS[key] || (c.browser ? c.browser : "Browser");
		seen[key] = (seen[key] || 0) + 1;
		return seen[key] > 1 ? `${base} (${seen[key]})` : base;
	});
}

/** Multi-extension Connected list only (2+). Single Connected uses the generic badge. */
function ExtensionCopiesList({ agent, now }: { agent: BrowserAIAgent; now: number }) {
	const copies = extensionCopies(agent, now);
	if (copies.length < 2) return null;
	const labels = extensionCopyLabels(copies);
	return (
		<div className="flex flex-col gap-1.5">
			{copies.map((c, i) => {
				const since = c.status_since ? c.status_since * 1000 : 0;
				const sinceLabel = since ? formatSinceShort(since) : "";
				const title = [
					`${labels[i]} extension — On (live)`,
					c.version ? `v${c.version}` : "",
					since ? `since ${new Date(since).toLocaleString()}` : "",
					`copy id ${c.id.slice(0, 8)}`,
				].filter(Boolean).join(" · ");
				return (
					<div key={c.id} className="flex flex-col items-start gap-0.5" title={title}>
						<Badge
							variant="outline"
							className="border-foreground/40 bg-foreground text-background flex items-center gap-1 w-fit font-medium text-[10px] py-0 px-1.5 shrink-0"
						>
							<span className="h-1 w-1 rounded-full bg-background inline-block" />
							{labels[i]}: On
						</Badge>
						{sinceLabel ? (
							<span className="font-mono text-[9px] leading-none text-muted-foreground pl-0.5">
								since {sinceLabel}
							</span>
						) : null}
					</div>
				);
			})}
		</div>
	);
}

function extensionStatusLabel(status?: string): string {
	switch ((status || "").toLowerCase()) {
		case "connected": return "Connected";
		case "off": return "Off / disconnected";
		case "installed": return "Installed, not connected";
		case "not_installed": return "Not installed";
		case "uninstalled": return "Uninstalled";
		default: return status || "Unknown";
	}
}

function agentEmailSourceLabel(source?: string): string {
	switch ((source || "").toLowerCase()) {
		case "contact": return "Contact (warning mail)";
		case "directory": return "Directory / AD";
		case "browser_profile": return "Chrome / Google account (extension profile)";
		case "ai_session": return "AI account (ChatGPT / Claude / …)";
		case "prompt": return "Prompt log";
		default: return source || "Email";
	}
}

function AgentEmailsDialog({
	agent,
	open,
	onOpenChange,
}: {
	agent: BrowserAIAgent | null;
	open: boolean;
	onOpenChange: (open: boolean) => void;
}) {
	const agentId = agent?.id || "";
	const { data, isLoading, isFetching, isError, refetch } = useGetBrowserAiAgentEmailsQuery(agentId, {
		skip: !open || !agentId,
		pollingInterval: open ? 10000 : undefined,
	});
	const emails = data?.emails || [];
	const primary = emails.find((e) => e.primary) || (data?.primary_email
		? { email: data.primary_email, primary: true, source: "contact" as const }
		: null);
	const secondary = emails.filter((e) => !e.primary && (!primary || e.email !== primary.email));
	const host = agent?.hostname || data?.hostname || "Guard";

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="max-w-lg bg-card border-border text-foreground">
				<DialogHeader>
					<DialogTitle className="text-base font-semibold">Email IDs — {host}</DialogTitle>
					<DialogDescription className="text-xs text-muted-foreground">
						Primary is the Guard user email. Secondary includes the Chrome/Google account where the extension is installed, plus AI login emails (ChatGPT, Claude, …).
					</DialogDescription>
				</DialogHeader>
				<div className="max-h-[400px] space-y-3 overflow-y-auto">
					{isLoading || isFetching ? (
						<div className="rounded-md border border-border px-3 py-6 text-center text-xs text-muted-foreground">
							Loading email IDs…
						</div>
					) : isError ? (
						<div className="rounded-md border border-border px-3 py-6 text-center text-xs text-muted-foreground">
							Could not load emails.{" "}
							<button type="button" className="underline" onClick={() => refetch()}>
								Retry
							</button>
						</div>
					) : !primary && secondary.length === 0 ? (
						<div className="rounded-md border border-border px-3 py-6 text-center text-xs text-muted-foreground">
							No email IDs recorded yet.
						</div>
					) : (
						<>
							<section className="rounded-md border border-border">
								<div className="border-b border-border px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
									Primary
								</div>
								{primary ? (
									<div className="px-3 py-2.5">
										<div className="flex items-start justify-between gap-2">
											<div className="font-mono text-xs break-all">{primary.email}</div>
											<span className="shrink-0 rounded border border-foreground/30 px-1.5 py-0.5 text-[10px] font-medium">
												Primary
											</span>
										</div>
										<div className="mt-0.5 text-[10px] text-muted-foreground">
											{agentEmailSourceLabel(primary.source)} · Guard user / warning-mail recipient
										</div>
									</div>
								) : (
									<div className="px-3 py-3 text-xs text-muted-foreground">No primary email selected.</div>
								)}
							</section>
							<section className="rounded-md border border-border">
								<div className="border-b border-border px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
									Secondary {secondary.length > 0 ? `(${secondary.length})` : ""}
								</div>
								{secondary.length === 0 ? (
									<div className="px-3 py-3 text-xs text-muted-foreground">No other emails seen yet.</div>
								) : (
									<ul className="divide-y divide-border">
										{secondary.map((row) => (
											<li key={`sec-${row.email}`} className="px-3 py-2.5">
												<div className="flex items-start justify-between gap-2">
													<div className="font-mono text-xs break-all">{row.email}</div>
													<span className="shrink-0 rounded border border-border px-1.5 py-0.5 text-[10px] text-muted-foreground">
														Secondary
													</span>
												</div>
												<div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted-foreground">
													<span>{agentEmailSourceLabel(row.source)}</span>
													{row.platform ? <span>· {row.platform}</span> : null}
													{row.last_seen_at ? (
														<span>· {new Date(row.last_seen_at).toLocaleString()}</span>
													) : null}
												</div>
											</li>
										))}
									</ul>
								)}
							</section>
						</>
					)}
				</div>
				<DialogFooter className="sm:justify-between">
					<span className="text-[11px] text-muted-foreground">
						{emails.length} {emails.length === 1 ? "email" : "emails"}
						{typeof data?.secondary_count === "number" ? ` · ${data.secondary_count} secondary` : ""}
					</span>
					<button
						type="button"
						className="text-xs underline text-muted-foreground hover:text-foreground"
						onClick={() => onOpenChange(false)}
					>
						Close
					</button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

function extensionStatusClass(_status?: string): string {
	// Neutral black/white blocks only — no status colors.
	return "border-foreground/80 bg-foreground text-background";
}

function formatExtensionTimestamp(value?: string | null): string {
	if (!value) return "—";
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return "—";
	return date.toLocaleString([], { month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function AgentExtensionStatusHistory({ agentId, agentType }: { agentId: string; agentType?: string }) {
	const { data, isLoading, isFetching, isError, refetch } = useGetBrowserAiAgentExtensionHistoryQuery(agentId, {
		pollingInterval: 15000,
		skip: (agentType || "").toLowerCase() === "network",
	});
	const events = data?.events || [];
	const online = data?.is_online === true;
	const lastSeenMs = data?.last_seen_at ? new Date(data.last_seen_at).getTime() : 0;
	const latest = events[0];
	const currentStatus = online ? (data?.current_status || latest?.status) : "unknown";
	const currentStartMs = latest ? new Date(latest.started_at).getTime() : 0;
	const clockMs = online ? Date.now() : (lastSeenMs || Date.now());
	const currentDuration = currentStartMs > 0
		? formatExtensionDuration(Math.max(0, clockMs - currentStartMs))
		: "";

	if ((agentType || "").toLowerCase() === "network") {
		return (
			<section className="rounded-lg border border-border bg-muted/20 p-3">
				<div className="flex items-center gap-2 text-sm font-semibold"><Clock className="h-4 w-4 text-muted-foreground" /> Extension Status History</div>
				<p className="mt-1 text-[11px] text-muted-foreground">Browser extension history applies to endpoint Guard agents. This network agent does not report a browser extension state.</p>
			</section>
		);
	}

	return (
		<section className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
			<div className="flex items-start justify-between gap-2">
				<div>
					<div className="flex items-center gap-2 text-sm font-semibold text-foreground">
						<Clock className="h-4 w-4 text-foreground" /> Extension Status History
					</div>
					<p className="mt-1 text-[11px] text-muted-foreground">Detected on/off periods with their start time, end time, and duration.</p>
				</div>
				<Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-[11px]" onClick={() => void refetch()} disabled={isFetching}>
					<RefreshCw className={`mr-1 h-3 w-3 ${isFetching ? "animate-spin" : ""}`} /> Refresh
				</Button>
			</div>

			{online && currentStartMs > 0 ? (
				<div className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-background px-2.5 py-2">
					<span className={`inline-flex rounded-md border px-2.5 py-1 text-[11px] font-bold tracking-wide ${extensionStatusClass(currentStatus)}`}>
						Now: {extensionStatusLabel(currentStatus)}
					</span>
					<span className="text-[11px] font-medium text-foreground">For {currentDuration}</span>
				</div>
			) : !online && data ? (
				<div className="rounded-md border border-foreground/30 bg-muted px-2.5 py-2 text-[11px] font-semibold text-foreground">
					Extension state is unknown because the Guard agent is not actively reporting. Last heartbeat: {formatExtensionTimestamp(data.last_seen_at)}. The duration below ends at that last report.
				</div>
			) : null}

			{isLoading ? (
				<div className="flex items-center gap-2 py-4 text-[11px] text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading extension history…</div>
			) : isError ? (
				<div className="rounded-md border border-foreground/40 bg-muted p-2.5 text-[11px] font-semibold text-foreground">
					Could not load extension history. Check your connection and select Refresh to try again.
				</div>
			) : events.length === 0 ? (
				<div className="rounded-md border border-dashed border-border p-3 text-[11px] text-muted-foreground">
					No extension history has been recorded yet. History starts when this Guard agent reports its first extension status after this feature is enabled.
				</div>
			) : (
				<div className="max-h-64 space-y-2 overflow-y-auto pr-1">
					{events.map((event: BrowserAIAgentExtensionStatusEvent) => {
						const startedMs = new Date(event.started_at).getTime();
						const endedMs = event.ended_at ? new Date(event.ended_at).getTime() : clockMs;
						const duration = formatExtensionDuration(Math.max(0, endedMs - startedMs));
						const ongoing = !event.ended_at;
						return (
							<div key={event.id} className="grid grid-cols-[minmax(140px,0.9fr)_minmax(0,1.6fr)] gap-x-3 gap-y-1 rounded-md border border-border bg-background px-2.5 py-2.5 text-[10px]">
								<div className="row-span-2 flex flex-col items-start gap-1.5">
									<span className={`inline-flex rounded-md border px-2.5 py-1 text-[11px] font-bold tracking-wide shadow-sm ${extensionStatusClass(event.status)}`}>
										{extensionStatusLabel(event.status)}
									</span>
									<span className="rounded-md border border-border bg-muted px-2 py-0.5 font-mono text-[10px] font-semibold text-foreground">
										{duration}{ongoing && online ? " · ongoing" : ongoing && !online ? " · last reported" : ""}
									</span>
								</div>
								<span className="font-medium text-muted-foreground">Started</span>
								<span className="text-right font-semibold text-foreground">{formatExtensionTimestamp(event.started_at)}</span>
								<span className="font-medium text-muted-foreground">Ended</span>
								<span className="text-right font-semibold text-foreground">{event.ended_at ? formatExtensionTimestamp(event.ended_at) : online ? "Ongoing" : "Last seen by Guard"}</span>
							</div>
						);
					})}
				</div>
			)}

			<p className="text-[10px] leading-relaxed text-muted-foreground">
				Times show when the gateway detected a state change reported by Guard; a short reporting delay is possible. “Installed, not connected” means the extension is installed but is not actively checking in. When Guard is not actively reporting, the extension state is unknown.
			</p>
		</section>
	);
}

function AgentExtensionHistoryModal({
	agent,
	open,
	onOpenChange,
}: {
	agent: BrowserAIAgent | null;
	open: boolean;
	onOpenChange: (open: boolean) => void;
}) {
	if (!agent) return null;
	const { data, isLoading, isFetching, isError, refetch } = useGetBrowserAiAgentExtensionHistoryQuery(agent.id, {
		pollingInterval: 5000,
		skip: !open,
	});
	const [clearHistory, { isLoading: isClearing }] = useClearBrowserAiAgentExtensionHistoryMutation();
	const [showClearConfirm, setShowClearConfirm] = useState(false);

	const events = data?.events || [];
	const online = data?.is_online === true;
	const lastSeenMs = data?.last_seen_at ? new Date(data.last_seen_at).getTime() : 0;
	const latest = events[0];
	const isAgentUninstalled = (agent.status || "").toLowerCase() === "uninstalled" || agent.uninstall_requested;
	const currentStatus = isAgentUninstalled
		? "uninstalled"
		: online
		? (data?.current_status || latest?.status || agent.extension_status || "off")
		: "off";
	const currentStartMs = latest ? new Date(latest.started_at).getTime() : (agent.extension_status_started_at ? new Date(agent.extension_status_started_at).getTime() : 0);
	// Snapshot at data arrival — no 1s ticker (keeps history modal visually still).
	const modalNow = online ? Date.now() : (lastSeenMs || Date.now());
	const currentDuration = currentStartMs > 0
		? formatExtensionDuration(Math.max(0, modalNow - currentStartMs))
		: "—";

	const handleClearHistory = async () => {
		try {
			await clearHistory(agent.id).unwrap();
			setShowClearConfirm(false);
			void refetch();
		} catch (e) {
			console.error("Failed to clear extension history:", e);
		}
	};

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="max-w-3xl bg-card border-border text-foreground">
				<DialogHeader>
					<div className="flex items-center justify-between gap-4 pr-6">
						<div>
							<DialogTitle className="flex items-center gap-2 text-base font-semibold">
								<Clock className="h-4 w-4 text-sky-400" />
								Extension Connection History &amp; Lifecycle Logs
							</DialogTitle>
							<DialogDescription className="mt-1 text-xs text-muted-foreground">
								Target Device: <span className="font-semibold text-foreground">{agent.hostname || "Device"}</span> · User: <span className="text-foreground">{agent.username || "—"}</span> · IP: <span className="font-mono text-foreground">{agent.ip_address}</span>
							</DialogDescription>
						</div>

						{/* 7-Days Auto-delete active badge */}
						<div className="flex items-center gap-2">
							<Badge
								variant="outline"
								className="border-emerald-500/40 bg-emerald-500/10 text-emerald-400 flex items-center gap-1.5 text-[11px] py-1 px-2.5 font-medium cursor-default"
								title="Lifecycle logs older than 7 days are automatically purged from the database."
							>
								<span className="h-1.5 w-1.5 rounded-full bg-emerald-400 inline-block" />
								Auto-delete: 7 days (Active)
							</Badge>
						</div>
					</div>
				</DialogHeader>

				{/* Summary Status Bar */}
				<div className="grid grid-cols-1 md:grid-cols-3 gap-3 rounded-lg border border-border bg-muted/20 p-3">
					<div className="space-y-1">
						<span className="text-[11px] text-muted-foreground">Current Extension Status</span>
						<div className="flex items-center gap-2">
							<span className={`inline-flex rounded-md border px-2.5 py-1 text-xs font-bold tracking-wide shadow-sm ${extensionStatusClass(currentStatus)}`}>
								{extensionStatusLabel(currentStatus)}
							</span>
							{online && currentStatus === "connected" ? (
								<span className="h-2 w-2 rounded-full bg-emerald-400" />
							) : null}
						</div>
					</div>
					<div className="space-y-1">
						<span className="text-[11px] text-muted-foreground">{currentStatus === "connected" ? "Active (On) Duration" : "Inactive (Off) Duration"}</span>
						<div className="text-sm font-semibold font-mono text-foreground">
							{currentDuration}
						</div>
					</div>
					<div className="space-y-1">
						<span className="text-[11px] text-muted-foreground">Retention Policy</span>
						<div className="text-xs text-muted-foreground flex items-center gap-1">
							<Trash2 className="h-3 w-3 text-muted-foreground" /> Auto-purged after 7 days
						</div>
					</div>
				</div>

				{/* Action Toolbar */}
				<div className="flex items-center justify-between pt-1">
					<div className="text-xs text-muted-foreground">
						Showing <span className="font-medium text-foreground">{events.length}</span> recorded lifecycle transition{events.length === 1 ? "" : "s"}
					</div>
					<div className="flex items-center gap-2">
						<Button
							type="button"
							variant="outline"
							size="sm"
							className="h-8 text-xs gap-1.5"
							onClick={() => void refetch()}
							disabled={isFetching}
						>
							<RefreshCw className={`h-3 w-3 ${isFetching ? "animate-spin" : ""}`} /> Refresh
						</Button>

						<Button
							type="button"
							variant="outline"
							size="sm"
							className="h-8 text-xs gap-1.5 text-rose-400 border-rose-500/30 hover:bg-rose-500/10 hover:text-rose-300"
							onClick={() => setShowClearConfirm(true)}
							disabled={isClearing || events.length === 0}
						>
							<Trash2 className="h-3 w-3" /> Clear History
						</Button>
					</div>
				</div>

				{/* Confirm Clear Alert */}
				{showClearConfirm && (
					<div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 space-y-2">
						<div className="text-xs font-semibold text-rose-300 flex items-center gap-1.5">
							<AlertTriangle className="h-3.5 w-3.5" /> Permanently delete all extension history for this agent?
						</div>
						<div className="flex items-center gap-2 justify-end">
							<Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setShowClearConfirm(false)} disabled={isClearing}>
								Cancel
							</Button>
							<Button size="sm" variant="destructive" className="h-7 text-xs" onClick={() => void handleClearHistory()} disabled={isClearing}>
								{isClearing ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : null}
								Confirm Delete
							</Button>
						</div>
					</div>
				)}

				{/* History Logs Table (Log Page Style) */}
				<div className="rounded-md border border-border overflow-hidden">
					<div className="max-h-[340px] overflow-y-auto">
						{isLoading ? (
							<div className="flex items-center justify-center gap-2 py-12 text-xs text-muted-foreground">
								<Loader2 className="h-4 w-4 animate-spin text-sky-400" /> Loading extension lifecycle logs…
							</div>
						) : isError ? (
							<div className="p-4 text-center text-xs text-rose-400">
								Failed to load extension history. Check connection and click Refresh.
							</div>
						) : events.length === 0 ? (
							<div className="p-8 text-center text-xs text-muted-foreground">
								No history records yet. Lifecycle events are logged automatically when the extension connects, turns off, or disconnects.
							</div>
						) : (
							<Table>
								<TableHeader className="bg-muted/40 sticky top-0 z-10">
									<TableRow>
										<TableHead className="text-xs font-semibold">Status / State</TableHead>
										<TableHead className="text-xs font-semibold">Started At (Turned On/Off)</TableHead>
										<TableHead className="text-xs font-semibold">Ended At</TableHead>
										<TableHead className="text-xs font-semibold">Duration</TableHead>
										<TableHead className="text-xs font-semibold">Lifecycle Details</TableHead>
									</TableRow>
								</TableHeader>
								<TableBody>
									{events.map((event, idx) => {
										const startedMs = new Date(event.started_at).getTime();
										const endedMs = event.ended_at ? new Date(event.ended_at).getTime() : (!online ? (lastSeenMs || modalNow) : modalNow);
										const duration = formatExtensionDuration(Math.max(0, endedMs - startedMs));
										const ongoing = !event.ended_at;
										const isConn = (event.status || "").toLowerCase() === "connected";
										return (
											<TableRow key={event.id || idx} className="hover:bg-muted/30 text-xs">
												<TableCell className="align-middle">
													<div className="flex items-center gap-1.5">
														<span className={`inline-flex rounded-md border px-2.5 py-1 text-[11px] font-bold tracking-wide shadow-sm ${extensionStatusClass(event.status)}`}>
															{extensionStatusLabel(event.status)}
														</span>
														{ongoing && online && isConn && (
															<span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
														)}
													</div>
												</TableCell>
												<TableCell className="align-middle font-mono text-[11px] text-foreground">
													{formatExtensionTimestamp(event.started_at)}
												</TableCell>
												<TableCell className="align-middle font-mono text-[11px] text-foreground">
													{event.ended_at ? (
														formatExtensionTimestamp(event.ended_at)
													) : online ? (
														<Badge variant="outline" className="text-[10px] border-emerald-500/30 bg-emerald-500/10 text-emerald-400">Ongoing (Live)</Badge>
													) : (
														<span className="text-muted-foreground">Last heartbeat</span>
													)}
												</TableCell>
												<TableCell className="align-middle font-mono font-medium text-foreground">
													{duration}
													{ongoing && online && <span className="text-emerald-400 text-[10px] ml-1">(live)</span>}
												</TableCell>
												<TableCell className="align-middle text-[11px] text-muted-foreground">
													{isConn
														? "Extension paired & actively monitoring AI traffic"
														: event.status === "uninstalled"
														? "Extension removed / uninstalled from browser"
														: "Extension turned off, disabled, or browser closed"}
												</TableCell>
											</TableRow>
										);
									})}
								</TableBody>
							</Table>
						)}
					</div>
				</div>

				<DialogFooter className="flex items-center justify-between sm:justify-between text-[11px] text-muted-foreground pt-1">
					<span>Auto-delete: Logs older than 7 days are automatically removed from database.</span>
					<Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
						Close
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

function SortHeader({
	label,
	sortKey,
	currentKey,
	currentDir,
	onSort,
	className = "",
}: {
	label: React.ReactNode;
	sortKey: string;
	currentKey: string;
	currentDir: "asc" | "desc";
	onSort: (key: string) => void;
	className?: string;
}) {
	const isActive = currentKey === sortKey;
	return (
		<div
			className={`inline-flex items-center gap-1 cursor-pointer select-none hover:text-foreground transition-colors ${
				isActive ? "text-foreground font-semibold" : "text-muted-foreground"
			} ${className}`}
			onClick={(e) => {
				e.stopPropagation();
				onSort(sortKey);
			}}
		>
			<span>{label}</span>
			{isActive ? (
				currentDir === "asc" ? (
					<ArrowUp className="h-3.5 w-3.5 shrink-0 text-primary" />
				) : (
					<ArrowDown className="h-3.5 w-3.5 shrink-0 text-primary" />
				)
			) : (
				<ArrowUpDown className="h-3 w-3 shrink-0 opacity-40 hover:opacity-100" />
			)}
		</div>
	);
}

// Guard Agents table columns. Default view keeps the table short (Host, User, IP,
// Extension, Guard, Installed + Actions); the rest can be turned on from "Columns".
const GUARD_AGENT_COLUMNS = [
	{ key: "host", label: "Host", width: 200, defaultVisible: true },
	{ key: "source", label: "Source", width: 90, defaultVisible: false },
	{ key: "user", label: "User", width: 170, defaultVisible: true },
	{ key: "email", label: "Email", width: 220, defaultVisible: true },
	{ key: "ip", label: "IP", width: 140, defaultVisible: true },
	{ key: "mac", label: "Physical address (MAC)", width: 180, defaultVisible: false },
	{ key: "transport", label: "Transport name", width: 200, defaultVisible: false },
	{ key: "version", label: "Version", width: 190, defaultVisible: false },
	{ key: "extension", label: "Extension", width: 150, defaultVisible: true },
	{ key: "guard", label: "Guard", width: 150, defaultVisible: true },
	{ key: "last_seen", label: "Last seen", width: 170, defaultVisible: false },
	{ key: "installed", label: "Installed", width: 170, defaultVisible: true },
] as const;
type GuardAgentColumnKey = (typeof GUARD_AGENT_COLUMNS)[number]["key"];
const GUARD_AGENT_COLUMNS_STORAGE_KEY = "browserAi.guardAgents.visibleColumns";
const defaultGuardAgentColumns = (): Set<GuardAgentColumnKey> =>
	new Set(GUARD_AGENT_COLUMNS.filter((c) => c.defaultVisible).map((c) => c.key));
function loadGuardAgentColumns(): Set<GuardAgentColumnKey> {
	try {
		const raw = window.localStorage.getItem(GUARD_AGENT_COLUMNS_STORAGE_KEY);
		if (!raw) return defaultGuardAgentColumns();
		const known = new Set<string>(GUARD_AGENT_COLUMNS.map((c) => c.key));
		const saved = (JSON.parse(raw) as unknown[]).filter((k): k is GuardAgentColumnKey => typeof k === "string" && known.has(k));
		return saved.length ? new Set(saved) : defaultGuardAgentColumns();
	} catch {
		return defaultGuardAgentColumns();
	}
}

// Prompt Log / Search Log column pickers (same idea as Guard Agents "Columns").
// Width is only used to size the table's minimum width.
type LogColumnDef = { key: string; label: string; width: number; defaultVisible: boolean };
const PROMPT_LOG_COLUMNS: LogColumnDef[] = [
	{ key: "date", label: "Date", width: 100, defaultVisible: true },
	{ key: "time", label: "Time", width: 100, defaultVisible: true },
	{ key: "host", label: "Desktop Name", width: 110, defaultVisible: true },
	{ key: "user", label: "User", width: 150, defaultVisible: true },
	{ key: "email", label: "Email", width: 200, defaultVisible: true },
	{ key: "monitor", label: "Monitor", width: 90, defaultVisible: true },
	{ key: "platform", label: "Platform", width: 100, defaultVisible: true },
	{ key: "prompt", label: "User Prompt", width: 260, defaultVisible: true },
	{ key: "tokens", label: "Tokens", width: 110, defaultVisible: true },
	{ key: "cost", label: "Cost", width: 80, defaultVisible: true },
	{ key: "action", label: "Action", width: 120, defaultVisible: true },
];
const SEARCH_LOG_COLUMNS: LogColumnDef[] = [
	{ key: "date", label: "Date", width: 100, defaultVisible: true },
	{ key: "time", label: "Time", width: 100, defaultVisible: true },
	{ key: "host", label: "Desktop Name", width: 140, defaultVisible: true },
	{ key: "user", label: "User", width: 150, defaultVisible: true },
	{ key: "email", label: "Email", width: 200, defaultVisible: true },
	{ key: "engine", label: "Search Engine", width: 130, defaultVisible: true },
	{ key: "browser", label: "Browser", width: 90, defaultVisible: true },
	{ key: "query", label: "Search Query / Prompt", width: 260, defaultVisible: true },
	{ key: "clicked", label: "Clicked Result Link", width: 200, defaultVisible: true },
	{ key: "risk", label: "Threat Risk", width: 140, defaultVisible: true },
];
const PROMPT_LOG_COLUMNS_STORAGE_KEY = "browserAi.promptLogs.visibleColumns";
const SEARCH_LOG_COLUMNS_STORAGE_KEY = "browserAi.searchLogs.visibleColumns";

function defaultLogColumns(columns: LogColumnDef[]): Set<string> {
	return new Set(columns.filter((c) => c.defaultVisible).map((c) => c.key));
}

function useLogColumnVisibility(storageKey: string, columns: LogColumnDef[]) {
	const [visible, setVisible] = useState<Set<string>>(() => {
		try {
			const raw = window.localStorage.getItem(storageKey);
			if (!raw) return defaultLogColumns(columns);
			const known = new Set(columns.map((c) => c.key));
			const saved = (JSON.parse(raw) as unknown[]).filter((k): k is string => typeof k === "string" && known.has(k));
			return saved.length ? new Set(saved) : defaultLogColumns(columns);
		} catch {
			return defaultLogColumns(columns);
		}
	});
	const update = (next: Set<string>) => {
		setVisible(next);
		try {
			window.localStorage.setItem(storageKey, JSON.stringify([...next]));
		} catch {
			// Storage blocked: the choice still applies for this visit.
		}
	};
	const toggle = (key: string, on: boolean) => {
		const next = new Set(visible);
		if (on) next.add(key);
		else if (next.size > 1) next.delete(key); // keep at least one data column
		update(next);
	};
	const show = (key: string) => visible.has(key);
	const minWidth = columns.reduce((sum, c) => sum + (visible.has(c.key) ? c.width : 0), 0);
	return { visible, show, toggle, update, minWidth };
}

function LogColumnsMenu({
	columns,
	visible,
	onToggle,
	onUpdate,
	testId,
}: {
	columns: LogColumnDef[];
	visible: Set<string>;
	onToggle: (key: string, on: boolean) => void;
	onUpdate: (next: Set<string>) => void;
	testId: string;
}) {
	return (
		<DropdownMenu>
			<DropdownMenuTrigger asChild>
				<Button variant="outline" className="gap-2 w-full sm:w-auto justify-self-end" data-testid={testId}>
					<SlidersHorizontal className="h-4 w-4" />
					Columns ({visible.size}/{columns.length})
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align="end" className="w-60">
				<DropdownMenuLabel>Show columns</DropdownMenuLabel>
				<DropdownMenuSeparator />
				{columns.map((col) => (
					<DropdownMenuCheckboxItem
						key={col.key}
						checked={visible.has(col.key)}
						disabled={visible.has(col.key) && visible.size === 1}
						onCheckedChange={(checked) => onToggle(col.key, checked === true)}
						onSelect={(e) => e.preventDefault()}
					>
						{col.label}
					</DropdownMenuCheckboxItem>
				))}
				<DropdownMenuSeparator />
				<DropdownMenuItem onSelect={() => onUpdate(defaultLogColumns(columns))}>Reset to default</DropdownMenuItem>
				<DropdownMenuItem onSelect={() => onUpdate(new Set(columns.map((c) => c.key)))}>Show all</DropdownMenuItem>
			</DropdownMenuContent>
		</DropdownMenu>
	);
}

export default function BrowserAiPage() {
	const [tabParam, setTabParam] = useQueryState(
		"tab",
		parseAsStringLiteral(BROWSER_AI_TABS).withDefault("overview"),
	);
	const activeTab: BrowserAiTab = tabParam;
	const setActiveTab = useCallback(
		(value: string) => {
			const next = (BROWSER_AI_TABS as readonly string[]).includes(value)
				? (value as BrowserAiTab)
				: "overview";
			void setTabParam(next);
		},
		[setTabParam],
	);

	// Live updates & Polling control
	const [liveUpdatesEnabled, setLiveUpdatesEnabled] = useState(true);

	// Pagination & Filters state
	const [searchQuery, setSearchQuery] = useState("");
	const [selectedPlatform, setSelectedPlatform] = useState("all");
	const [selectedAction, setSelectedAction] = useState("all");
	const [pageLimit, setPageLimit] = useState(25);
	const [pageOffset, setPageOffset] = useState(0);
	const [overviewWindow, setOverviewWindow] = useState<OverviewWindow>("7d");
	const [overviewPlatform, setOverviewPlatform] = useState("all");

	const [ruleSearch, setRuleSearch] = useState("");
	const [rulesPageLimit, setRulesPageLimit] = useState(10);
	const [rulesPageOffset, setRulesPageOffset] = useState(0);
	const [targetSearch, setTargetSearch] = useState("");
	const [targetPageLimit, setTargetPageLimit] = useState(10);
	const [targetPageOffset, setTargetPageOffset] = useState(0);
	const [governanceScope, setGovernanceScope] = useState<BrowserAiScopeSelection>(DEFAULT_BROWSER_AI_SCOPE);
	const [selectedLog, setSelectedLog] = useState<BrowserAILogEntry | null>(null);
	const [pdfViewerLog, setPdfViewerLog] = useState<BrowserAILogEntry | null>(null);
	const [pdfViewerTab, setPdfViewerTab] = useState<"preview" | "extracted" | "matched" | "details">("preview");
	const [pdfBlobUrl, setPdfBlobUrl] = useState<string | null>(null);
	const [attachmentPreviewKind, setAttachmentPreviewKind] = useState<AttachmentPreviewKind | null>(null);
	const [attachmentPreviewHtml, setAttachmentPreviewHtml] = useState("");
	const [attachmentPreviewText, setAttachmentPreviewText] = useState("");
	const [attachmentBlob, setAttachmentBlob] = useState<Blob | null>(null);
	const [attachmentSheets, setAttachmentSheets] = useState<AttachmentSheetPreview[]>([]);
	const [attachmentSheetIndex, setAttachmentSheetIndex] = useState(0);
	const [attachmentTruncated, setAttachmentTruncated] = useState(false);
	const [attachmentShowAll, setAttachmentShowAll] = useState(false);
	const [extractedTextExpanded, setExtractedTextExpanded] = useState(false);
	const [pdfLoading, setPdfLoading] = useState(false);
	const [pdfError, setPdfError] = useState("");
	const [copiedPrompt, setCopiedPrompt] = useState(false);
	const [downloadingWindows, setDownloadingWindows] = useState(false);
	const [downloadingMac, setDownloadingMac] = useState(false);
	const [downloadingExtension, setDownloadingExtension] = useState(false);
	const [downloadingSuite, setDownloadingSuite] = useState(false);
	const [rebuildingPackages, setRebuildingPackages] = useState(false);
	const [setupPackageError, setSetupPackageError] = useState("");
	const [uninstallKeyInput, setUninstallKeyInput] = useState("");
	const [uninstallKeyMessage, setUninstallKeyMessage] = useState("");
	const [uninstallKeyError, setUninstallKeyError] = useState("");
	// Plaintext company uninstall key, shown only after the admin asks. Not written to localStorage.
	const [savedUninstallKeyDisplay, setSavedUninstallKeyDisplay] = useState("");
	const [uninstallKeyEditing, setUninstallKeyEditing] = useState(false);
	const [showUninstallKey, setShowUninstallKey] = useState(false);

	// Enterprise Cryptographic License State
	const [licenseInfo, setLicenseInfo] = useState<{
		is_active: boolean;
		is_licensed: boolean;
		is_expired: boolean;
		license_id?: string;
		issuer?: string;
		product?: string;
		client_name: string;
		tier: string;
		max_seats: number;
		active_seats: number;
		remaining_seats: number;
		server_hardware_id?: string;
		host_hardware_id?: string;
		install_id?: string;
		revision?: number;
		authority_status?: string;
		is_hardware_bound?: boolean;
		expires_at: string;
		issued_at: string;
		features?: string[];
		status_message: string;
	} | null>(null);
	const [copiedServerID, setCopiedServerID] = useState(false);
	const [copiedInstallID, setCopiedInstallID] = useState(false);
	const [loadingLicense, setLoadingLicense] = useState(false);
	const [activatingLicense, setActivatingLicense] = useState(false);
	const [licenseMessage, setLicenseMessage] = useState("");
	const [licenseError, setLicenseError] = useState("");
	const [agentSearch, setAgentSearch] = useState("");
	// Browsers autofill the signed-in email into the first text field; unlock only on focus.
	const [agentSearchAutofillLock, setAgentSearchAutofillLock] = useState(true);
	const [agentStatusFilter, setAgentStatusFilter] = useState("all");
	const [agentTypeFilter, setAgentTypeFilter] = useState("all");
	const [agentPageOffset, setAgentPageOffset] = useState(0);
	const [agentPageLimit, setAgentPageLimit] = useState(25);
	const [selectedAgentIds, setSelectedAgentIds] = useState<Set<string>>(new Set());
	const [showAgentDeleteDialog, setShowAgentDeleteDialog] = useState(false);
	const [agentDeleteError, setAgentDeleteError] = useState("");
	const [agentBulkAction, setAgentBulkAction] = useState("");

	// Remote Uninstall / Turn Off Guard State
	// Extension Connection History Modal State
	const [historyAgentModal, setHistoryAgentModal] = useState<BrowserAIAgent | null>(null);
	// Frozen clock for agents UI — no 1s ticker (that made Extension timers/pulse look "moving").
	const [now, setNow] = useState(() => Date.now());

	const [remoteUninstallDialogOpen, setRemoteUninstallDialogOpen] = useState(false);
	const [targetAgentToUninstall, setTargetAgentToUninstall] = useState<BrowserAIAgent | null>(null);
	const [remoteUninstallKey, setRemoteUninstallKey] = useState("");
	const [remoteUninstallError, setRemoteUninstallError] = useState("");
	const [remoteUninstallSuccess, setRemoteUninstallSuccess] = useState("");
	const [showRemoteUninstallKey, setShowRemoteUninstallKey] = useState(false);

	// Telemetry Tab State
	const [telemetrySearch, setTelemetrySearch] = useState("");
	const [telemetryFilter, setTelemetryFilter] = useState<"all" | "allowed" | "blocked" | "warn" | "redact" | "active">("all");
	const [selectedTelemetryAgentId, setSelectedTelemetryAgentId] = useState<string | null>(null);

	// Dialog states
	const [ruleDialogOpen, setRuleDialogOpen] = useState(false);
	const [ruleImportDialogOpen, setRuleImportDialogOpen] = useState(false);
	const [targetDialogOpen, setTargetDialogOpen] = useState(false);
	const [targetImportDialogOpen, setTargetImportDialogOpen] = useState(false);
	const [ruleError, setRuleError] = useState("");
	const [targetError, setTargetError] = useState("");

	// New Rule Form
	const [newRuleName, setNewRuleName] = useState("");
	const [newRuleType, setNewRuleType] = useState<"regex" | "ai_bot">("regex");
	const [newRuleBotProvider, setNewRuleBotProvider] = useState("");
	const [newRuleBotModel, setNewRuleBotModel] = useState("");
	const [newRuleBotPrompt, setNewRuleBotPrompt] = useState("");
	const [newRuleBotReferenceImage, setNewRuleBotReferenceImage] = useState("");
	const [newRuleBotReferenceImageType, setNewRuleBotReferenceImageType] = useState("");
	const [newRuleBotReferenceImagePreview, setNewRuleBotReferenceImagePreview] = useState("");
	const [newRuleSeverity, setNewRuleSeverity] = useState<"CRITICAL" | "HIGH" | "MEDIUM">("CRITICAL");
	const [newRuleAction, setNewRuleAction] = useState<"BLOCK" | "REDACT" | "WARN">("BLOCK");
	const [newRulePattern, setNewRulePattern] = useState("");
	const [newRuleDescription, setNewRuleDescription] = useState("");
	const [newRuleWarningMessage, setNewRuleWarningMessage] = useState("");
	const [newRuleBotEvalMode, setNewRuleBotEvalMode] = useState<"ai" | "regex">("ai");
	const [newRuleGeneratedPattern, setNewRuleGeneratedPattern] = useState("");
	const [newRuleGenerateError, setNewRuleGenerateError] = useState("");
	const [newRuleRegexEngine, setNewRuleRegexEngine] = useState<"api_key" | "ollama">("ollama");

	// New Target Form
	const [newTargetDomain, setNewTargetDomain] = useState("");
	const [newTargetPlatform, setNewTargetPlatform] = useState("");
	const [newTargetHostRole, setNewTargetHostRole] = useState<HostRole>("");
	const [newTargetBlockSite, setNewTargetBlockSite] = useState(false);
	const [customRelatedHosts, setCustomRelatedHosts] = useState<RelatedHostEntry[]>([{ host: "", role: "" }]);
	const [extraHostDrafts, setExtraHostDrafts] = useState<Record<string, string>>({});
	const [extraHostRoleDrafts, setExtraHostRoleDrafts] = useState<Record<string, HostRole>>({});

	// Edit Target Form
	const [editTarget, setEditTarget] = useState<BrowserTargetWebsite | null>(null);
	const [editTargetDomain, setEditTargetDomain] = useState("");
	const [editTargetPlatform, setEditTargetPlatform] = useState("");
	const [editTargetBlockSite, setEditTargetBlockSite] = useState(false);
	const [editTargetHostRole, setEditTargetHostRole] = useState<HostRole>("");
	const [editTargetDialogOpen, setEditTargetDialogOpen] = useState(false);

	// Edit Rule Form
	const [editRule, setEditRule] = useState<BrowserGuardRule | null>(null);
	const [editRuleName, setEditRuleName] = useState("");
	const [editRuleType, setEditRuleType] = useState<"regex" | "ai_bot">("regex");
	const [editRuleBotProvider, setEditRuleBotProvider] = useState("");
	const [editRuleBotModel, setEditRuleBotModel] = useState("");
	const [editRuleBotPrompt, setEditRuleBotPrompt] = useState("");
	const [editRuleSeverity, setEditRuleSeverity] = useState<"CRITICAL" | "HIGH" | "MEDIUM">("CRITICAL");
	const [editRuleAction, setEditRuleAction] = useState<"BLOCK" | "REDACT" | "WARN">("BLOCK");
	const [editRulePattern, setEditRulePattern] = useState("");
	const [editRuleDescription, setEditRuleDescription] = useState("");
	const [editRuleWarningMessage, setEditRuleWarningMessage] = useState("");
	const [editRuleDialogOpen, setEditRuleDialogOpen] = useState(false);
	const [editRuleGenerateError, setEditRuleGenerateError] = useState("");
	const [editRuleRegexEngine, setEditRuleRegexEngine] = useState<"api_key" | "ollama">("ollama");

	// Live agents / extension Off must refresh near-instantly when Live Update is on.
	const [activePolling, setActivePolling] = useState<number | undefined>(liveUpdatesEnabled ? 1000 : undefined);

	// --- Violation Notification State ---
	const [violationToasts, setViolationToasts] = useState<
		Array<{ id: string; platform: string; reason: string; prompt: string; time: string }>
	>([]);
	const seenBlockedIds = useRef<Set<string>>(new Set());
	const notifPermission = useRef<NotificationPermission>("default");

	// Request browser notification permission on mount
	useEffect(() => {
		if (typeof window !== "undefined" && "Notification" in window) {
			Notification.requestPermission().then((perm) => {
				notifPermission.current = perm;
			});
		}
	}, []);

	// RTK Queries with auto-polling for real-time live updates
	const {
		data: logsData,
		refetch: refetchLogs,
		isFetching: logsLoading,
		isError: logsFailed,
		error: logsError,
	} = useGetBrowserAiLogsQuery(
		{
			platform: selectedPlatform !== "all" ? selectedPlatform : undefined,
			action: selectedAction !== "all" ? selectedAction : undefined,
			search: searchQuery || undefined,
			limit: pageLimit,
			offset: pageOffset,
		},
		{
			pollingInterval: activePolling,
			skip: activeTab !== "logs",
		}
	);
	// Overview report aggregates server-side (window + platform filters).
	const {
		data: overviewDashboard,
		isFetching: overviewDashboardLoading,
		isError: overviewStatsFailed,
		error: overviewStatsError,
		refetch: refetchOverviewDashboard,
	} = useGetBrowserAiOverviewDashboardQuery(
		{
			window: overviewWindow,
			platform: overviewPlatform !== "all" ? overviewPlatform : undefined,
		},
		{
			pollingInterval: activePolling,
			skip: activeTab !== "overview",
		}
	);
	const overviewStats = overviewDashboard;

	const { data: rulesData, refetch: refetchRules, isFetching: rulesLoading, isError: rulesFailed, error: rulesError } = useGetBrowserAiRulesQuery(undefined, { pollingInterval: activePolling });
	const { data: targetsData, refetch: refetchTargets, isFetching: targetsLoading, isError: targetsFailed, error: targetsError } = useGetBrowserAiTargetsQuery(undefined, { pollingInterval: activePolling });
	const controlsScopeArgs = useMemo(() => {
		const payload = scopePayloadFromSelection(governanceScope);
		return {
			scope_type: payload.scope_type,
			scope_id: payload.scope_id || undefined,
			scope_label: payload.scope_label || undefined,
		};
	}, [governanceScope]);
	const {
		data: controlsData,
		refetch: refetchControls,
		isFetching: controlsLoading,
		isError: controlsFailed,
		error: controlsError,
	} = useGetBrowserAiControlsQuery(controlsScopeArgs, {
		pollingInterval: activePolling,
		skip: activeTab !== "settings" && activeTab !== "rules" && activeTab !== "targets" && activeTab !== "target-apps" && activeTab !== "logs" && activeTab !== "overview" && activeTab !== "search-logs",
	});
	const { data: ollamaStatus, refetch: refetchOllamaStatus } = useGetOllamaStatusQuery();
	const { data: providersData, isError: providersFailed, error: providersError } = useGetProvidersQuery();
	const { data: allKeysData } = useGetAllKeysQuery();
	// Guard bot uses configured Model Providers.
	const outsourceProviderOptions = useMemo(() => {
		const opts = (providersData || [])
			.map((p) => String(p?.name || "").trim())
			.filter(Boolean)
			.map((name) => ({ label: getProviderLabel(name), value: name }));
		if (!opts.some((o) => o.value.toLowerCase() === "ollama")) {
			opts.unshift({ label: "Ollama (Private Server — .env)", value: "ollama" });
		}
		opts.sort((a, b) => a.label.localeCompare(b.label));
		return opts;
	}, [providersData]);

	// Pure cloud providers with API keys (strictly providers where an API key is added)
	const cloudProviderOptions = useMemo(() => {
		const keyProviderNames = new Set(
			(allKeysData || [])
				.map((k) => String(k.provider || "").toLowerCase().trim())
				.filter(Boolean),
		);
		return (providersData || [])
			.filter((p) => {
				const name = String(p?.name || "").toLowerCase().trim();
				if (!name || name === "ollama" || name === "local") return false;
				// Strictly only providers that have keys in allKeysData
				if (allKeysData && Array.isArray(allKeysData) && allKeysData.length > 0) {
					return keyProviderNames.has(name);
				}
				return keyProviderNames.has(name) || p.provider_status === "active";
			})
			.map((p) => ({ label: getProviderLabel(p.name), value: p.name }))
			.sort((a, b) => a.label.localeCompare(b.label));
	}, [providersData, allKeysData]);
	const {
		data: agentsData,
		refetch: refetchAgents,
		isFetching: agentsLoading,
		isError: agentsFailed,
		error: agentsError,
	} = useGetBrowserAiAgentsQuery(
		{
			status: agentStatusFilter !== "all" ? agentStatusFilter : undefined,
			agent_type: agentTypeFilter !== "all" ? agentTypeFilter : undefined,
			search: agentSearch || undefined,
			limit: agentPageLimit,
			offset: agentPageOffset,
		},
		// Agents table stays visually still: slower poll than Prompt Logs (no 1s thrash/spin).
		{ pollingInterval: activePolling ? Math.max(activePolling, 10000) : undefined }
	);

	// Refresh frozen agents clock only when extension/status fingerprint changes
	// (same poll payload must not re-stamp time — that caused visible cell thrash).
	const agentsExtSig = useMemo(() => {
		const list = agentsData?.agents || [];
		return list
			.map((a) => {
				const copies = (a.extension_instances || [])
					.map((c) => `${c.id}:${c.status}:${c.last_seen || 0}:${c.status_since || 0}`)
					.join(",");
				return `${a.id}|${a.status}|${a.extension_status}|${a.last_seen_at || ""}|${copies}`;
			})
			.join(";");
	}, [agentsData]);
	useEffect(() => {
		if (agentsExtSig) setNow(Date.now());
	}, [agentsExtSig]);

	const {
		data: setupInfo,
		refetch: refetchSetupInfo,
		isError: setupFailed,
		error: setupError,
	} = useGetBrowserAiSetupInfoQuery(undefined, {
		skip: activeTab !== "setup" && activeTab !== "agents",
	});
	const {
		data: rebuildHistoryData,
		refetch: refetchRebuildHistory,
		isError: rebuildHistoryFailed,
		error: rebuildHistoryError,
	} = useGetBrowserAiRebuildHistoryQuery(20, {
		skip: activeTab !== "setup",
	});
	const rebuildHistory = rebuildHistoryData?.history || [];
	// Telemetry uses its own fleet-wide fetches — not Agents/Prompt-Logs pagination.
	const TELEMETRY_AGENT_LIMIT = 2000;
	// Backend caps /logs at 1000 rows; per-agent history is paged in the detail drawer.
	const TELEMETRY_LOG_LIMIT = 1000;
	const telemetryTabActive = activeTab === "telemetry";
	const { data: telemetryAgentsRaw, isError: telemetryAgentsFailed, error: telemetryAgentsError } = useGetBrowserAiAgentsQuery(
		{ limit: TELEMETRY_AGENT_LIMIT, offset: 0 },
		{ pollingInterval: activePolling, skip: !telemetryTabActive }
	);
	const { data: telemetryLogsRaw, isError: telemetryLogsFailed, error: telemetryLogsError } = useGetBrowserAiLogsQuery(
		{ limit: TELEMETRY_LOG_LIMIT, offset: 0 },
		{ pollingInterval: activePolling, skip: !telemetryTabActive }
	);
	const { data: insightStatsRaw, isError: insightStatsFailed, error: insightStatsError } = useGetBrowserAiInsightStatsQuery(undefined, {
		pollingInterval: activePolling,
		// Agents tab needs real per-agent counts for Send Warning Mail.
		skip: !telemetryTabActive && activeTab !== "agents",
	});

	const [telemetryNowTick, setTelemetryNowTick] = useState(() => Date.now());
	useEffect(() => {
		if (!telemetryTabActive) return;
		const id = window.setInterval(() => setTelemetryNowTick(Date.now()), 60_000);
		return () => window.clearInterval(id);
	}, [telemetryTabActive]);

	// Guard Insights: DB totals (full history) + recent logs for the detail drawer.
	const telemetryAgents = useMemo(() => {
		const agentsList = telemetryAgentsRaw?.agents || [];
		const logs = telemetryLogsRaw?.logs || [];
		const statsById = new Map((insightStatsRaw?.stats || []).map((s) => [s.agent_id, s] as const));

		return agentsList.map((agent) => {
			const matchingLogs = logs.filter((log) => {
				if (log.agent_id && log.agent_id === agent.id) return true;
				if (log.agent_hostname && agent.hostname && log.agent_hostname.toLowerCase() === agent.hostname.toLowerCase()) return true;
				if (log.client_ip && agent.ip_address && log.client_ip === agent.ip_address) return true;
				return false;
			});

			const db = statsById.get(agent.id);
			let allowedCount = db?.allowed_count ?? 0;
			let blockedCount = db?.blocked_count ?? 0;
			let warnCount = db?.warn_count ?? 0;
			let redactCount = db?.redact_count ?? 0;
			let totalHits = db?.total_count ?? 0;

			if (!db) {
				allowedCount = 0;
				blockedCount = 0;
				warnCount = 0;
				redactCount = 0;
				for (const log of matchingLogs) {
					const act = (log.action || "").toLowerCase().trim();
					if (act.includes("block") || act === "verification failed") blockedCount++;
					else if (act.includes("redact")) redactCount++;
					else if (act.includes("warn")) warnCount++;
					else if (act === "allowed" || act === "allow" || act === "") allowedCount++;
				}
				totalHits = matchingLogs.length;
			}

			const lastSeen = agent.last_seen_at ? new Date(agent.last_seen_at).getTime() : 0;
			// Match backend AgentHeartbeatLiveWindow (5 minutes).
			const isOnline = Boolean(agent.last_seen_at) && (telemetryNowTick - lastSeen < 5 * 60 * 1000) && (agent.status || "").toLowerCase() === "active";

			return {
				agent,
				matchingLogs,
				allowedCount,
				blockedCount,
				warnCount,
				redactCount,
				totalHits,
				isOnline,
			};
		});
	}, [telemetryAgentsRaw?.agents, telemetryLogsRaw?.logs, insightStatsRaw?.stats, telemetryNowTick]);

	const filteredTelemetryAgents = useMemo(() => {
		const searchLower = telemetrySearch.toLowerCase().trim();
		return telemetryAgents.filter((item) => {
			const { agent, allowedCount, blockedCount, warnCount, redactCount, isOnline } = item;
			const matchSearch =
				!searchLower ||
				(agent.hostname || "").toLowerCase().includes(searchLower) ||
				(agent.username || "").toLowerCase().includes(searchLower) ||
				(agent.ip_address || "").toLowerCase().includes(searchLower) ||
				(agent.mac_address || "").toLowerCase().includes(searchLower) ||
				(agent.transport_name || "").toLowerCase().includes(searchLower) ||
				(agent.agent_version || "").toLowerCase().includes(searchLower);

			if (!matchSearch) return false;

			if (telemetryFilter === "allowed") return allowedCount > 0;
			if (telemetryFilter === "blocked") return blockedCount > 0;
			if (telemetryFilter === "warn") return warnCount > 0;
			if (telemetryFilter === "redact") return redactCount > 0;
			if (telemetryFilter === "active") return isOnline;

			return true;
		});
	}, [telemetryAgents, telemetrySearch, telemetryFilter]);

	const selectedTelemetryItem = useMemo(
		() => (selectedTelemetryAgentId ? telemetryAgents.find((t) => t.agent.id === selectedTelemetryAgentId) ?? null : null),
		[selectedTelemetryAgentId, telemetryAgents]
	);
	const selectedTelemetryAgent = selectedTelemetryItem?.agent ?? null;
	const TELEMETRY_DRAWER_PAGE = 25;
	const [telemetryDrawerPage, setTelemetryDrawerPage] = useState(0);
	useEffect(() => {
		setTelemetryDrawerPage(0);
	}, [selectedTelemetryAgentId]);
	const { data: telemetryDrawerLogs, isFetching: telemetryDrawerFetching } = useGetBrowserAiLogsQuery(
		{
			agent_id: selectedTelemetryAgent?.id,
			agent_hostname: selectedTelemetryAgent?.hostname || undefined,
			limit: TELEMETRY_DRAWER_PAGE,
			offset: telemetryDrawerPage * TELEMETRY_DRAWER_PAGE,
		},
		{ skip: !selectedTelemetryAgent }
	);
	const telemetryDrawerTotal = telemetryDrawerLogs?.total ?? 0;
	const telemetryDrawerPages = Math.max(1, Math.ceil(telemetryDrawerTotal / TELEMETRY_DRAWER_PAGE));

	const telemetryTotals = useMemo(() => {
		const t = insightStatsRaw?.totals;
		if (t && (t.total || t.allowed || t.blocked || t.warn || t.redact)) {
			let totalActive = 0;
			for (const item of telemetryAgents) {
				if (item.isOnline) totalActive++;
			}
			return {
				totalAllowed: t.allowed || 0,
				totalBlocked: t.blocked || 0,
				totalWarn: t.warn || 0,
				totalRedact: t.redact || 0,
				totalActive,
			};
		}
		let totalAllowed = 0;
		let totalBlocked = 0;
		let totalWarn = 0;
		let totalRedact = 0;
		let totalActive = 0;

		for (const item of telemetryAgents) {
			totalAllowed += item.allowedCount;
			totalBlocked += item.blockedCount;
			totalWarn += item.warnCount;
			totalRedact += item.redactCount;
			if (item.isOnline) totalActive++;
		}

		return { totalAllowed, totalBlocked, totalWarn, totalRedact, totalActive };
	}, [telemetryAgents, insightStatsRaw?.totals]);

	// Search Logs State & Query (in-memory live observability)
	const [searchLogQuery, setSearchLogQuery] = useState("");
	const [searchEngineFilter, setSearchEngineFilter] = useState("all");
	const [searchBrowserFilter, setSearchBrowserFilter] = useState("all");
	const [searchIncognitoFilter, setSearchIncognitoFilter] = useState("all");
	const [selectedSearchLog, setSelectedSearchLog] = useState<BrowserAISearchLogEntry | null>(null);
	const [searchLogPageLimit, setSearchLogPageLimit] = useState(25);
	const [searchLogPageOffset, setSearchLogPageOffset] = useState(0);

	const {
		data: searchLogsData,
		refetch: refetchSearchLogs,
		isFetching: searchLogsLoading,
		isError: searchLogsFailed,
		error: searchLogsError,
	} = useGetBrowserAiSearchLogsQuery(
		{
			engine: searchEngineFilter !== "all" ? searchEngineFilter : undefined,
			browser: searchBrowserFilter !== "all" ? searchBrowserFilter : undefined,
			is_incognito: searchIncognitoFilter !== "all" ? searchIncognitoFilter : undefined,
			search: searchLogQuery || undefined,
			limit: searchLogPageLimit,
			offset: searchLogPageOffset,
		},
		{
			pollingInterval: activePolling,
			skip: activeTab !== "search-logs",
		}
	);
	const searchLogs = searchLogsData?.logs || [];
	const totalSearchLogs = searchLogsData?.total || 0;
	const incognitoSearchCount = searchLogsData?.incognito_count || 0;
	const queriesSearchCount = searchLogsData?.queries_count || 0;
	const clicksSearchCount = searchLogsData?.clicks_count || 0;

	const {
		data: agentSettingsData,
		refetch: refetchAgentSettings,
		isError: agentSettingsFailed,
		error: agentSettingsError,
	} = useGetBrowserAiAgentSettingsQuery();
	useEffect(() => {
		if (agentSettingsData?.uninstall_key) {
			setSavedUninstallKeyDisplay(agentSettingsData.uninstall_key);
		}
	}, [agentSettingsData?.uninstall_key]);
	const [saveUninstallKey, { isLoading: savingUninstallKey }] = useSaveBrowserAiUninstallKeyMutation();
	const [clearBrowserAiLogs, { isLoading: isClearingLogs }] = useClearBrowserAiLogsMutation();
	const [clearBrowserAiSearchLogs, { isLoading: isClearingSearchLogs }] = useClearBrowserAiSearchLogsMutation();
	const [clearLogsDialogOpen, setClearLogsDialogOpen] = useState(false);
	const [clearSearchLogsDialogOpen, setClearSearchLogsDialogOpen] = useState(false);
	const [clearLogsRetention, setClearLogsRetention] = useState<"all" | "1d" | "7d" | "30d">("all");
	const [clearSearchLogsRetention, setClearSearchLogsRetention] = useState<"all" | "1d" | "7d" | "30d">("all");

	const [deleteBrowserAiLogs, { isLoading: isDeletingSelectedLogs }] = useDeleteBrowserAiLogsMutation();
	const [deleteBrowserAiSearchLogs, { isLoading: isDeletingSelectedSearchLogs }] = useDeleteBrowserAiSearchLogsMutation();
	const [selectedLogIds, setSelectedLogIds] = useState<Set<string>>(() => new Set());
	const [selectedSearchLogIds, setSelectedSearchLogIds] = useState<Set<string>>(() => new Set());
	const [deleteSelectedTarget, setDeleteSelectedTarget] = useState<"logs" | "search-logs" | null>(null);

	// Selection only spans the visible page; drop IDs that scrolled away or were deleted.
	useEffect(() => {
		setSelectedLogIds((prev) => {
			if (prev.size === 0) return prev;
			const visible = new Set((logsData?.logs || []).map((l) => l.id));
			const next = new Set([...prev].filter((id) => visible.has(id)));
			return next.size === prev.size ? prev : next;
		});
	}, [logsData?.logs]);
	useEffect(() => {
		setSelectedSearchLogIds((prev) => {
			if (prev.size === 0) return prev;
			const visible = new Set((searchLogsData?.logs || []).map((l) => l.id));
			const next = new Set([...prev].filter((id) => visible.has(id)));
			return next.size === prev.size ? prev : next;
		});
	}, [searchLogsData?.logs]);

	const toggleId = (setter: React.Dispatch<React.SetStateAction<Set<string>>>, id: string, on: boolean) => {
		setter((prev) => {
			const next = new Set(prev);
			if (on) next.add(id);
			else next.delete(id);
			return next;
		});
	};

	const handleDeleteSelected = async () => {
		const target = deleteSelectedTarget;
		if (!target) return;
		const ids = [...(target === "logs" ? selectedLogIds : selectedSearchLogIds)];
		if (ids.length === 0) {
			setDeleteSelectedTarget(null);
			return;
		}
		try {
			const res =
				target === "logs" ? await deleteBrowserAiLogs({ ids }).unwrap() : await deleteBrowserAiSearchLogs({ ids }).unwrap();
			const label = target === "logs" ? "prompt" : "search";
			toast({
				title: `Deleted ${res?.deleted ?? ids.length} ${label} log${(res?.deleted ?? ids.length) === 1 ? "" : "s"}`,
			});
			if (target === "logs") {
				setSelectedLogIds(new Set());
				setPageOffset(0);
			} else {
				setSelectedSearchLogIds(new Set());
				setSearchLogPageOffset(0);
			}
			setDeleteSelectedTarget(null);
		} catch (err) {
			toast({
				title: "Failed to delete logs",
				description: getErrorMessage(err),
				variant: "destructive",
			});
		}
	};

	const handleClearLogs = async () => {
		try {
			await clearBrowserAiLogs({ period: clearLogsRetention }).unwrap();
			toast({
				title: "Prompt logs cleared",
				description:
					clearLogsRetention === "all"
						? "All prompt logs have been cleared."
						: `Prompt logs older than ${clearLogsRetention} have been cleared.`,
			});
			setClearLogsDialogOpen(false);
			setSelectedLogIds(new Set());
			setPageOffset(0);
			refetchLogs();
		} catch (err) {
			toast({
				title: "Failed to clear prompt logs",
				description: getErrorMessage(err),
				variant: "destructive",
			});
		}
	};

	const handleClearSearchLogs = async () => {
		try {
			await clearBrowserAiSearchLogs({ period: clearSearchLogsRetention }).unwrap();
			toast({
				title: "Search logs cleared",
				description:
					clearSearchLogsRetention === "all"
						? "All search logs have been cleared."
						: `Search logs older than ${clearSearchLogsRetention} have been cleared.`,
			});
			setClearSearchLogsDialogOpen(false);
			setSelectedSearchLogIds(new Set());
			setSearchLogPageOffset(0);
			refetchSearchLogs();
		} catch (err) {
			toast({
				title: "Failed to clear search logs",
				description: getErrorMessage(err),
				variant: "destructive",
			});
		}
	};

	const controls: BrowserControlSettings = controlsData?.controls || {
		id: "browser-controls-default",
		enabled: true,
		block_upload: false,
		upload_warning: "",
		attachment_retention: "1h",
		search_log_auto_delete: false,
		search_log_retention: "7d",
		prompt_log_auto_delete: false,
		prompt_log_retention: "7d",
		enforce_corporate_domains: false,
		corporate_email_domains: "",
		allowed_workspace_ids: "",
		corporate_block_message: "",
		enable_ollama_inspection: false,
		policy_version: 1,
	};

	const { toast } = useToast();
	const [sendWarningEmail, { isLoading: isSendingWarningEmail }] = useSendBrowserAiWarningEmailMutation();
	const { data: smtpConfig, isError: smtpFailed, error: smtpError } = useGetSMTPConfigQuery();

	const anyBrowserAiQueryFailed = agentsFailed && logsFailed && targetsFailed;

	useEffect(() => {
		setActivePolling(liveUpdatesEnabled && !anyBrowserAiQueryFailed ? 1000 : undefined);
	}, [liveUpdatesEnabled, anyBrowserAiQueryFailed]);

	const smtpReady = !!(smtpConfig?.enabled && (smtpConfig.host || "").trim());
	const [warningMailTarget, setWarningMailTarget] = useState<BrowserAIAgent | null>(null);
	const [warningMailTo, setWarningMailTo] = useState("");
	const [warningMailSubject, setWarningMailSubject] = useState("");
	const [warningMailMessage, setWarningMailMessage] = useState("");
	const [warningMailError, setWarningMailError] = useState("");
	const [warningMailStats, setWarningMailStats] = useState<{
		allowed: number;
		blocked: number;
		warn: number;
		redact: number;
	} | null>(null);

	const handleOpenWarningMail = (
		agent: BrowserAIAgent,
		stats: { allowed: number; blocked: number; warn: number; redact: number }
	) => {
		setWarningMailTarget(agent);
		setWarningMailStats(stats);
		setWarningMailTo(
			(agent.contact_email && agent.contact_email.includes("@")
				? agent.contact_email
				: agent.ad_upn && agent.ad_upn.includes("@")
					? agent.ad_upn
					: agent.username && agent.username.includes("@")
						? agent.username
						: "") || ""
		);
		setWarningMailSubject(`[Security Alert] ${PRODUCT_NAME} Browser Guard Policy Warning — ${agent.hostname || "Device"}`);
		const host = agent.hostname || "unknown-device";
		const user = agent.username || "—";
		const ip = agent.ip_address || "—";
		setWarningMailMessage(
			`Dear Employee,\n\n` +
				`This is an official ${PRODUCT_NAME} Browser Guard security compliance report for your assigned workstation.\n\n` +
				`--- DEVICE REPORT ---\n` +
				`Hostname: ${host}\n` +
				`User: ${user}\n` +
				`IP Address: ${ip}\n` +
				`Agent ID: ${agent.id}\n\n` +
				`--- VIOLATION SUMMARY ---\n` +
				`Allowed: ${stats.allowed}\n` +
				`Blocked: ${stats.blocked}\n` +
				`Warned: ${stats.warn}\n` +
				`Redacted: ${stats.redact}\n\n` +
				`Please be reminded that inputting sensitive enterprise credentials, customer data, source code, or proprietary documents into unapproved external AI platforms is strictly prohibited under company data security policy.\n\n` +
				`All browser sessions and AI interactions are continuously monitored. Continued policy violations will be escalated to Information Security Management.\n\n` +
				`If you believe this alert was received in error, please contact your IT Security Administrator.`
		);
		setWarningMailError("");
	};

	const handleSendWarningEmail = async () => {
		const to = warningMailTo.trim();
		if (!to) {
			setWarningMailError("Recipient email address is required.");
			return;
		}
		if (!to.includes("@") || !to.includes(".")) {
			setWarningMailError("Enter a valid recipient email address (example: employee@company.com).");
			return;
		}
		if (!warningMailMessage.trim()) {
			setWarningMailError("Warning message cannot be empty.");
			return;
		}
		if (!smtpReady) {
			setWarningMailError(
				"SMTP is not enabled. Configure and enable SMTP in Settings → Security, then retry."
			);
			return;
		}
		setWarningMailError("");
		try {
			const res = await sendWarningEmail({
				to,
				subject: warningMailSubject.trim() || `${PRODUCT_NAME} Security Policy Warning`,
				message: warningMailMessage.trim(),
				agent_id: warningMailTarget?.id,
				agent_hostname: warningMailTarget?.hostname,
				allowed_count: warningMailStats?.allowed,
				blocked_count: warningMailStats?.blocked,
				warn_count: warningMailStats?.warn,
				redact_count: warningMailStats?.redact,
			}).unwrap();
			toast({
				title: "Warning Email Sent",
				description: `Security warning report delivered to ${res.to || to}.`,
			});
			setWarningMailTarget(null);
		} catch (err: unknown) {
			setWarningMailError(
				getErrorMessage(err) ||
					"Failed to send warning email. Please ensure SMTP is configured and enabled in Settings → Security."
			);
		}
	};
	const [uploadWarningDraft, setUploadWarningDraft] = useState("");
	const [uploadWarningEditing, setUploadWarningEditing] = useState(false);
	const [uploadWarningSaving, setUploadWarningSaving] = useState(false);
	const [uploadWarningError, setUploadWarningError] = useState("");
	useEffect(() => {
		if (!uploadWarningEditing) {
			setUploadWarningDraft(controls.upload_warning || "");
		}
	}, [controls.upload_warning, uploadWarningEditing]);
	const agents = agentsData?.agents || [];
	const [agentVisibleColumns, setAgentVisibleColumns] = useState<Set<GuardAgentColumnKey>>(loadGuardAgentColumns);
	const showAgentCol = (key: GuardAgentColumnKey) => agentVisibleColumns.has(key);
	const updateAgentVisibleColumns = (next: Set<GuardAgentColumnKey>) => {
		setAgentVisibleColumns(next);
		try {
			window.localStorage.setItem(GUARD_AGENT_COLUMNS_STORAGE_KEY, JSON.stringify([...next]));
		} catch {
			// Storage blocked: the choice still applies for this visit.
		}
	};
	const toggleAgentColumn = (key: GuardAgentColumnKey, visible: boolean) => {
		const next = new Set(agentVisibleColumns);
		if (visible) next.add(key);
		else if (next.size > 1) next.delete(key); // keep at least one data column
		updateAgentVisibleColumns(next);
	};
	// 44px checkbox + 70px actions + visible data columns.
	const agentTableMinWidth =
		114 + GUARD_AGENT_COLUMNS.reduce((sum, c) => sum + (agentVisibleColumns.has(c.key) ? c.width : 0), 0);
	// Default hostname — NOT last_seen_at. Heartbeats were reordering rows every poll ("rows moving").
	const [agentSortKey, setAgentSortKey] = useState<string>("hostname");
	const [agentSortDir, setAgentSortDir] = useState<"asc" | "desc">("asc");
	const toggleAgentSort = (key: string) => {
		if (agentSortKey === key) {
			setAgentSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
		} else {
			setAgentSortKey(key);
			setAgentSortDir(key === "last_seen_at" || key === "installed_at" ? "desc" : "asc");
		}
	};
	const sortedAgents = useMemo(() => {
		if (!agents.length) return [];
		return [...agents].sort((a, b) => {
			let va: any = a[agentSortKey as keyof typeof a] ?? "";
			let vb: any = b[agentSortKey as keyof typeof b] ?? "";
			if (agentSortKey === "last_seen_at") {
				va = a.last_seen_at ? new Date(a.last_seen_at).getTime() : 0;
				vb = b.last_seen_at ? new Date(b.last_seen_at).getTime() : 0;
			} else if (agentSortKey === "installed_at") {
				va = a.installed_at ? new Date(a.installed_at).getTime() : 0;
				vb = b.installed_at ? new Date(b.installed_at).getTime() : 0;
			} else {
				va = String(va).toLowerCase();
				vb = String(vb).toLowerCase();
			}
			if (va < vb) return agentSortDir === "asc" ? -1 : 1;
			if (va > vb) return agentSortDir === "asc" ? 1 : -1;
			// Stable tie-break so equal keys never shuffle on refresh.
			const ida = String(a.id || "");
			const idb = String(b.id || "");
			if (ida < idb) return -1;
			if (ida > idb) return 1;
			return 0;
		});
	}, [agents, agentSortKey, agentSortDir]);
	const totalAgents = agentsData?.total || 0;
	const isAgentLive = (a: any) => {
		if ((a?.status || "").toLowerCase() !== "active") return false;
		if (typeof a?.is_online === "boolean") return a.is_online;
		if (!a?.last_seen_at) return false;
		const diff = Date.now() - new Date(a.last_seen_at).getTime();
		// Match backend AgentHeartbeatLiveWindow (5 minutes).
		return !isNaN(diff) && diff >= 0 && diff <= 5 * 60 * 1000;
	};
	const activeAgentsCount = agentsData?.active_count !== undefined
		? agentsData.active_count
		: agents.filter(isAgentLive).length;
	const offlineAgentsCount = agentsData?.offline_count !== undefined
		? agentsData.offline_count
		: agents.filter((a) => (a?.status || "").toLowerCase() === "active" && !isAgentLive(a)).length;
	const pausedAgentsCount = agentsData?.paused_count ?? agents.filter((a) => a.status === "paused").length;
	const uninstalledAgentsCount = agentsData?.uninstalled_count ?? agents.filter((a) => a.status === "uninstalled").length;
	const agentSettings = agentSettingsData?.settings;
	const visibleAgentIds = useMemo(() => sortedAgents.map((a) => a.id), [sortedAgents]);
	const selectedVisibleAgentIds = useMemo(
		() => visibleAgentIds.filter((id) => selectedAgentIds.has(id)),
		[selectedAgentIds, visibleAgentIds],
	);
	const selectedAgentCount = selectedAgentIds.size;
	const allVisibleAgentsSelected = visibleAgentIds.length > 0 && selectedVisibleAgentIds.length === visibleAgentIds.length;
	const someVisibleAgentsSelected = selectedVisibleAgentIds.length > 0 && selectedVisibleAgentIds.length < visibleAgentIds.length;

	useEffect(() => {
		setSelectedAgentIds(new Set());
		setAgentBulkAction("");
	}, [agentPageOffset, agentSearch, agentStatusFilter, agentTypeFilter]);

	useEffect(() => {
		setSearchLogPageOffset(0);
	}, [searchLogQuery, searchEngineFilter, searchBrowserFilter, searchIncognitoFilter]);

	useEffect(() => {
		setAgentPageOffset(0);
	}, [agentSearch, agentStatusFilter, agentTypeFilter, agentPageLimit]);

	// Wipe credential autofill (signed-in email) that Chrome/Safari may inject into the agents filter.
	useEffect(() => {
		if (activeTab !== "agents") return;
		setAgentSearchAutofillLock(true);
		setAgentSearch("");
		const t = window.setTimeout(() => {
			setAgentSearch("");
			setAgentSearchAutofillLock(true);
		}, 50);
		return () => window.clearTimeout(t);
	}, [activeTab]);

	useEffect(() => {
		if (ruleDialogOpen) {
			if (newRuleRegexEngine === "api_key") {
				if (cloudProviderOptions.length > 0 && (!newRuleBotProvider || !cloudProviderOptions.some((o) => o.value.toLowerCase() === newRuleBotProvider.toLowerCase()))) {
					setNewRuleBotProvider(cloudProviderOptions[0].value);
				}
			} else if (newRuleRegexEngine === "ollama") {
				setNewRuleBotProvider("ollama");
				setNewRuleBotModel(ollamaStatus?.text_model || "llama3.1:latest");
			}
		}
	}, [ruleDialogOpen, newRuleRegexEngine, cloudProviderOptions, newRuleBotProvider, ollamaStatus?.text_model]);

	// --- Detect new blocked violations and fire notifications ---
	useEffect(() => {
		if (!logsData?.logs) return;
		const newBlocked = logsData.logs.filter(
			(l) => normalizeLogAction(l.action) === "Blocked" && l.id && !seenBlockedIds.current.has(l.id)
		);
		if (newBlocked.length === 0) return;
		newBlocked.forEach((log) => {
			seenBlockedIds.current.add(log.id);
			const toastId = log.id;
			const platform = log.platform || "AI Platform";
			const reason = log.rule_triggered || "Security Rule Violation";
			const prompt = log.user_prompt_full?.slice(0, 60) || log.risk_score?.toString() || "";
			const time = new Date().toLocaleTimeString();

			// Show browser system notification
			if (typeof window !== "undefined" && "Notification" in window && notifPermission.current === "granted") {
				try {
					new Notification("🚨 AI Guard: Security Violation Blocked!", {
						body: `[${platform}] ${reason}`,
						icon: "/yp-raksha-logo.png",
						tag: toastId,
					});
				} catch { }
			}

			// Show in-page toast
			setViolationToasts((prev) => [
				{ id: toastId, platform, reason, prompt, time },
				...prev.slice(0, 4),
			]);
			// Auto-dismiss after 8 seconds
			setTimeout(() => {
				setViolationToasts((prev) => prev.filter((t) => t.id !== toastId));
			}, 8000);
		});
	}, [logsData]);

	useEffect(() => {
		if (!pdfViewerLog?.id || !logHasStoredAttachment(pdfViewerLog)) {
			if (pdfBlobUrl) {
				URL.revokeObjectURL(pdfBlobUrl);
				setPdfBlobUrl(null);
			}
			setAttachmentPreviewKind(null);
			setAttachmentPreviewHtml("");
			setAttachmentPreviewText("");
			setAttachmentBlob(null);
			setAttachmentSheets([]);
			setAttachmentSheetIndex(0);
			setAttachmentTruncated(false);
			setAttachmentShowAll(false);
			setPdfLoading(false);
			setPdfError("");
			return;
		}
		let cancelled = false;
		let objectUrl: string | null = null;
		setPdfLoading(true);
		setPdfError("");
		setAttachmentPreviewKind(null);
		setAttachmentPreviewHtml("");
		setAttachmentPreviewText("");
		setAttachmentBlob(null);
		setAttachmentSheets([]);
		setAttachmentSheetIndex(0);
		setAttachmentTruncated(false);
		setAttachmentShowAll(false);
		if (pdfBlobUrl) {
			URL.revokeObjectURL(pdfBlobUrl);
			setPdfBlobUrl(null);
		}
		(async () => {
			try {
				let blob: Blob | null = null;
				if (pdfViewerLog.attachment_stored_name) {
					const res = await fetch(`${getApiBaseUrl()}/browser-ai/attachments/${encodeURIComponent(pdfViewerLog.id)}`, {
						credentials: "include",
					});
					if (res.ok) {
						blob = await res.blob();
					} else if (res.status === 410) {
						throw new Error("File expired (retention period ended). Log and filename remain.");
					}
				}
				if (!blob) {
					const meta = parseBrowserAiLogMetadata(pdfViewerLog);
					const imgs = Array.isArray(meta.upload_images) ? (meta.upload_images as string[]) : [];
					if (imgs.length > 0 && typeof imgs[0] === "string" && imgs[0].startsWith("data:image/")) {
						const comma = imgs[0].indexOf(",");
						if (comma >= 0) {
							const mime = imgs[0].slice(5, comma).split(";")[0] || "image/png";
							const b64 = imgs[0].slice(comma + 1);
							const binStr = atob(b64);
							const u8 = new Uint8Array(binStr.length);
							for (let bi = 0; bi < binStr.length; bi++) u8[bi] = binStr.charCodeAt(bi);
							blob = new Blob([u8], { type: mime });
						}
					}
				}
				if (!blob) {
					throw new Error("File not found on server");
				}
				if (cancelled) return;
				setAttachmentBlob(blob);
				const preview = await buildAttachmentPreview(
					blob,
					logAttachmentLabel(pdfViewerLog),
					pdfViewerLog.attachment_content_type || blob.type,
					{ showAll: false },
				);
				if (cancelled) return;
				setAttachmentPreviewKind(preview.kind);
				setAttachmentSheets(preview.sheets || []);
				setAttachmentSheetIndex(0);
				setAttachmentTruncated(!!preview.truncated);
				if (preview.blobUrl) {
					objectUrl = preview.blobUrl;
					setPdfBlobUrl(preview.blobUrl);
				}
				if (preview.sheets?.length) {
					setAttachmentPreviewHtml(preview.sheets[0].html);
				} else if (preview.html) {
					setAttachmentPreviewHtml(preview.html);
				}
				if (preview.text) setAttachmentPreviewText(preview.text);
				if (preview.kind === "unsupported") {
					objectUrl = URL.createObjectURL(blob);
					setPdfBlobUrl(objectUrl);
				}
			} catch (e) {
				if (!cancelled) {
					setPdfError(e instanceof Error ? e.message : "Failed to load file");
					setPdfBlobUrl(null);
					setAttachmentPreviewKind(null);
				}
			} finally {
				if (!cancelled) setPdfLoading(false);
			}
		})();
		return () => {
			cancelled = true;
			if (objectUrl) URL.revokeObjectURL(objectUrl);
		};
		// eslint-disable-next-line react-hooks/exhaustive-deps -- reload only when log id changes
	}, [pdfViewerLog?.id]);

	const reloadAttachmentPreview = async (showAll: boolean) => {
		if (!pdfViewerLog || !attachmentBlob) return;
		setPdfLoading(true);
		setPdfError("");
		try {
			const preview = await buildAttachmentPreview(
				attachmentBlob,
				logAttachmentLabel(pdfViewerLog),
				pdfViewerLog.attachment_content_type || attachmentBlob.type,
				{ showAll },
			);
			setAttachmentShowAll(showAll);
			setAttachmentPreviewKind(preview.kind);
			setAttachmentSheets(preview.sheets || []);
			setAttachmentSheetIndex(0);
			setAttachmentTruncated(!!preview.truncated);
			if (preview.sheets?.length) {
				setAttachmentPreviewHtml(preview.sheets[0].html);
			} else if (preview.html) {
				setAttachmentPreviewHtml(preview.html);
			}
			if (preview.text) setAttachmentPreviewText(preview.text);
		} catch (e) {
			setPdfError(e instanceof Error ? e.message : "Failed to expand preview");
		} finally {
			setPdfLoading(false);
		}
	};

	const openPdfViewer = (log: BrowserAILogEntry, e?: React.MouseEvent) => {
		e?.stopPropagation();
		const act = String(log.action || "").toLowerCase();
		const openMatched =
			act === "blocked" ||
			act === "warned" ||
			act === "redacted" ||
			act.includes("verification") ||
			!!(log.rule_triggered || "").trim();
		setPdfViewerTab(openMatched ? "matched" : "preview");
		setAttachmentShowAll(false);
		setAttachmentPreviewKind(null);
		setAttachmentPreviewHtml("");
		setAttachmentPreviewText("");
		setAttachmentBlob(null);
		if (pdfBlobUrl) {
			URL.revokeObjectURL(pdfBlobUrl);
			setPdfBlobUrl(null);
		}
		setPdfError("");
		setPdfLoading(true);
		setPdfViewerLog(log);
	};

	const downloadPdfAttachment = async (log: BrowserAILogEntry) => {
		try {
			const res = await fetch(
				`${getApiBaseUrl()}/browser-ai/attachments/${encodeURIComponent(log.id)}?download=1`,
				{ credentials: "include" },
			);
			if (!res.ok) {
				if (res.status === 410) {
					setPdfError("File expired (kept 10 minutes for View). Log and filename remain.");
					return;
				}
				throw new Error("Download failed");
			}
			const blob = await res.blob();
			const url = URL.createObjectURL(blob);
			const a = document.createElement("a");
			a.href = url;
			a.download = logAttachmentLabel(log);
			document.body.appendChild(a);
			a.click();
			a.remove();
			URL.revokeObjectURL(url);
		} catch {
			setPdfError("Download failed");
		}
	};

	const [createRule] = useCreateBrowserAiRuleMutation();
	const [updateRule] = useUpdateBrowserAiRuleMutation();
	const [deleteRule] = useDeleteBrowserAiRuleMutation();
	const [generateRegexFromPolicy, { isLoading: generatingRegex }] = useGenerateBrowserAiRegexFromPolicyMutation();
	const [updateControls] = useUpdateBrowserAiControlsMutation();
	const [resetControls, { isLoading: resettingControls }] = useResetBrowserAiControlsMutation();
	const resetControlFields = async (fields?: string[]) => {
		if (governanceScope.scopeType === "common" || scopeNeedsEntityPick(governanceScope)) return;
		const scopeFields = scopePayloadFromSelection(governanceScope);
		try {
			await resetControls({
				scope_type: scopeFields.scope_type,
				scope_id: scopeFields.scope_id,
				scope_label: scopeFields.scope_label,
				fields,
			}).unwrap();
			toast({
				title: "Reset to Common",
				description: fields && fields.length > 0 ? `${fields.length} setting(s) now follow Common again.` : "All settings now follow Common again.",
			});
		} catch (e: any) {
			toast({ title: "Could not reset", description: getErrorMessage(e) || "Try again", variant: "destructive" });
		}
	};
	// Clipboard, Drag-and-Drop & Download Data Governance (Individual Policy Block Messages)
	const [clipboardMsgDraft, setClipboardMsgDraft] = useState("");
	const [clipboardMsgEditing, setClipboardMsgEditing] = useState(false);
	const [dragDropMsgDraft, setDragDropMsgDraft] = useState("");
	const [dragDropMsgEditing, setDragDropMsgEditing] = useState(false);
	const [downloadMsgDraft, setDownloadMsgDraft] = useState("");
	const [downloadMsgEditing, setDownloadMsgEditing] = useState(false);
	const [ollamaMsgDraft, setOllamaMsgDraft] = useState("");
	const [ollamaMsgEditing, setOllamaMsgEditing] = useState(false);

	useEffect(() => {
		setClipboardMsgDraft(controls.clipboard_block_message || "");
	}, [controls.clipboard_block_message]);

	useEffect(() => {
		setDragDropMsgDraft(controls.drag_drop_block_message || "");
	}, [controls.drag_drop_block_message]);

	useEffect(() => {
		setDownloadMsgDraft(controls.download_block_message || "");
	}, [controls.download_block_message]);

	useEffect(() => {
		setOllamaMsgDraft(controls.ollama_block_message || "");
	}, [controls.ollama_block_message]);

	const handleToggleClipboardGovernance = async (checked: boolean) => {
		const ok = await patchControl({ block_clipboard: checked });
		if (ok) {
			toast({
				title: checked ? "Clipboard Blocking Enabled" : "Clipboard Blocking Disabled",
				description: checked
					? "In-page copy, cut, and paste actions are blocked where the extension can intercept them."
					: "Clipboard operations are now allowed.",
			});
		} else {
			toast({ title: "Could not update clipboard policy", variant: "destructive" });
		}
	};

	const handleToggleDragDropGovernance = async (checked: boolean) => {
		const ok = await patchControl({ block_drag_drop: checked });
		if (ok) {
			toast({
				title: checked ? "Drag-and-Drop Blocking Enabled" : "Drag-and-Drop Blocking Disabled",
				description: checked
					? "In-page file drag-and-drop actions are blocked where the extension can detect them."
					: "Drag-and-drop file ingestion is now allowed.",
			});
		} else {
			toast({ title: "Could not update drag-and-drop policy", variant: "destructive" });
		}
	};

	const handleToggleDownloadGovernance = async (checked: boolean) => {
		const ok = await patchControl({ block_download: checked });
		if (ok) {
			toast({
				title: checked ? "File Download Blocking Enabled" : "File Download Blocking Disabled",
				description: checked
					? "Common in-page download and export actions are blocked where detected; native browser or OS downloads may not be intercepted."
					: "File downloads are now allowed.",
			});
		} else {
			toast({ title: "Could not update download policy", variant: "destructive" });
		}
	};

	const saveClipboardMsg = async () => {
		const ok = await patchControl({ clipboard_block_message: clipboardMsgDraft.trim() });
		if (ok) {
			setClipboardMsgEditing(false);
			toast({ title: "Copy-Paste Warning message saved" });
		} else {
			toast({ title: "Could not save clipboard warning", variant: "destructive" });
		}
	};

	const saveDragDropMsg = async () => {
		const ok = await patchControl({ drag_drop_block_message: dragDropMsgDraft.trim() });
		if (ok) {
			setDragDropMsgEditing(false);
			toast({ title: "Drag & Drop Warning message saved" });
		} else {
			toast({ title: "Could not save drag-and-drop warning", variant: "destructive" });
		}
	};

	const saveDownloadMsg = async () => {
		const ok = await patchControl({ download_block_message: downloadMsgDraft.trim() });
		if (ok) {
			setDownloadMsgEditing(false);
			toast({ title: "Download & Export Warning message saved" });
		} else {
			toast({ title: "Could not save download warning", variant: "destructive" });
		}
	};

	const saveOllamaMsg = async () => {
		const ok = await patchControl({ ollama_block_message: ollamaMsgDraft.trim() });
		if (ok) {
			setOllamaMsgEditing(false);
			toast({ title: "Ollama Inspection Block message saved" });
		} else {
			toast({ title: "Could not save Ollama block message", variant: "destructive" });
		}
	};

	const handleToggleOllamaInspection = async (checked: boolean) => {
		const ok = await patchControl({ enable_ollama_inspection: checked });
		if (ok) {
			void refetchControls();
			void refetchOllamaStatus();
			toast({
				title: checked ? "Local Ollama AI Inspection Enabled" : "Local Ollama AI Inspection Disabled",
				description: checked
					? "All outbound prompts and image uploads will be inspected semantically by the private Ollama server before dispatch."
					: "Ollama AI deep inspection is disabled. Prompts will only be screened by standard regex and cloud guard rules.",
			});
		} else {
			toast({ title: "Could not update Ollama inspection setting", variant: "destructive" });
		}
	};

	// Browser Settings Policy Accordion state (File Transfer, File Type, Retention, Clipboard, Drag-Drop, Screenshot, Ollama)
	const [expandedPolicies, setExpandedPolicies] = useState<Record<string, boolean>>({
		file_transfer: false,
		upload: false,
		file_type: false,
		retention: false,
		clipboard: false,
		drag_drop: false,
		download: false,
		screenshot: false,
		ollama: false,
	});

	const togglePolicyExpanded = (key: string) => {
		setExpandedPolicies((prev) => ({ ...prev, [key]: !prev[key] }));
	};

	// File Type & Extension Protection State
	const [fileExtensionMsgDraft, setFileExtensionMsgDraft] = useState("");
	const [fileExtensionMsgEditing, setFileExtensionMsgEditing] = useState(false);
	const [customFileExtensionInput, setCustomFileExtensionInput] = useState("");

	useEffect(() => {
		setFileExtensionMsgDraft(controls.file_extension_block_message || "");
	}, [controls.file_extension_block_message]);

	const saveFileExtensionMsg = async () => {
		const ok = await patchControl({ file_extension_block_message: fileExtensionMsgDraft.trim() });
		if (ok) {
			setFileExtensionMsgEditing(false);
			toast({ title: "File Extension Warning message saved" });
		} else {
			toast({ title: "Could not save file extension warning", variant: "destructive" });
		}
	};

	// Anti-Screenshot & Screen Capture Protection
	const [screenshotMsgDraft, setScreenshotMsgDraft] = useState("");
	const [screenshotMsgEditing, setScreenshotMsgEditing] = useState(false);

	useEffect(() => {
		setScreenshotMsgDraft(controls.screenshot_block_message || "");
	}, [controls.screenshot_block_message]);

	const saveScreenshotMsg = async () => {
		const ok = await patchControl({ screenshot_block_message: screenshotMsgDraft.trim() });
		if (ok) {
			setScreenshotMsgEditing(false);
			toast({ title: "Anti-Screenshot Warning message saved" });
		} else {
			toast({ title: "Could not save screenshot warning", variant: "destructive" });
		}
	};

	const handleToggleScreenshotProtection = async (checked: boolean) => {
		const ok = await patchControl({ block_screenshot: checked });
		if (ok) {
			toast({
				title: checked ? "Anti-Screenshot Protection Enforced" : "Anti-Screenshot Protection Disabled",
				description: checked
					? "The extension deters browser print and common screenshot shortcuts and hides page content in print view. Operating system capture tools cannot be reliably blocked from a webpage."
					: "The in-page screenshot deterrent is now off.",
			});
		} else {
			toast({ title: "Could not update screenshot deterrent", variant: "destructive" });
		}
	};

	// File Extension & Type Restrictions
	const configuredRestrictedExts = useMemo(() => {
		const raw = controls.restricted_file_extensions || "";
		return raw
			.split(/[,\s;\n\r]+/)
			.map((x) => x.trim().toLowerCase().replace(/^\./, ""))
			.filter(Boolean);
	}, [controls.restricted_file_extensions]);

	const configuredAllowedExts = useMemo(() => {
		const raw = controls.allowed_file_extensions || "";
		return raw
			.split(/[,\s;\n\r]+/)
			.map((x) => x.trim().toLowerCase().replace(/^\./, ""))
			.filter(Boolean);
	}, [controls.allowed_file_extensions]);

	const handleToggleFileExtension = async (ext: string): Promise<boolean> => {
		const clean = ext.replace(/^\./, "").toLowerCase().trim();
		if (!/^[a-z0-9][a-z0-9._+-]*$/.test(clean)) {
			toast({ title: "Invalid file extension", description: "Use letters, numbers, dots, underscores, hyphens, or plus signs only.", variant: "destructive" });
			return false;
		}
		const isAllowMode = controls.file_extension_mode === "allow_listed";
		const currentList = isAllowMode ? [...configuredAllowedExts] : [...configuredRestrictedExts];
		const idx = currentList.indexOf(clean);
		if (idx >= 0) {
			currentList.splice(idx, 1);
		} else {
			currentList.push(clean);
		}
		const joined = currentList.join(", ");
		const ok = isAllowMode
			? await patchControl({ allowed_file_extensions: joined })
			: await patchControl({ restricted_file_extensions: joined });
		if (!ok) {
			toast({ title: "Could not save file extension policy", variant: "destructive" });
		}
		return ok;
	};

	const handleAddCustomFileExtension = async () => {
		const clean = customFileExtensionInput.replace(/^\./, "").toLowerCase().trim();
		if (!clean) return;
		if (!/^[a-z0-9][a-z0-9._+-]*$/.test(clean)) {
			toast({ title: "Invalid file extension", description: "Use letters, numbers, dots, underscores, hyphens, or plus signs only.", variant: "destructive" });
			return;
		}
		const currentList = controls.file_extension_mode === "allow_listed" ? configuredAllowedExts : configuredRestrictedExts;
		if (currentList.includes(clean)) {
			toast({ title: "File extension already configured", description: `.${clean} is already in this policy list.` });
			setCustomFileExtensionInput("");
			return;
		}
		const ok = await handleToggleFileExtension(clean);
		if (ok) setCustomFileExtensionInput("");
	};

	const [createTarget] = useCreateBrowserAiTargetMutation();
	const [updateTarget] = useUpdateBrowserAiTargetMutation();
	const [deleteTarget] = useDeleteBrowserAiTargetMutation();
	const [bulkDeleteAgents, { isLoading: deletingAgents }] = useBulkDeleteBrowserAiAgentsMutation();
	const [remoteUninstallAgent, { isLoading: isRemoteUninstalling }] = useRemoteUninstallBrowserAiAgentMutation();
	const [pauseAgent, { isLoading: isPausing }] = usePauseBrowserAiAgentMutation();
	const [resumeAgent, { isLoading: isResuming }] = useResumeBrowserAiAgentMutation();
	const [clearTamper, { isLoading: isClearingTamper }] = useClearBrowserAiAgentTamperMutation();
	const [allowReinstallAgent, { isLoading: isAllowingReinstall }] = useAllowReinstallBrowserAiAgentMutation();
	const [fetchAgentUninstallKey] = useLazyGetBrowserAiAgentUninstallKeyQuery();
	const [rotateAgentUninstallKey, { isLoading: isRotatingGuardKey }] = useRotateBrowserAiAgentUninstallKeyMutation();
	const [deleteSingleAgent] = useDeleteBrowserAiAgentMutation();
	const [updateAgentContactEmail, { isLoading: isUpdatingContactEmail }] = useUpdateBrowserAiAgentContactEmailMutation();
	const [guardKeyLoading, setGuardKeyLoading] = useState(false);
	const [guardKeyHint, setGuardKeyHint] = useState("");

	// Confirm Dialog for actions & deletions across Browser AI
	const [genericConfirmDialog, setGenericConfirmDialog] = useState<{
		open: boolean;
		title: string;
		description: string;
		actionLabel: string;
		isDestructive: boolean;
		onConfirm: () => void | Promise<void>;
	}>({
		open: false,
		title: "",
		description: "",
		actionLabel: "Confirm",
		isDestructive: false,
		onConfirm: () => {},
	});

	const handleConfirmDeleteRule = (rule: BrowserGuardRule) => {
		const scopedNow = governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope);
		if (scopedNow && isCommonScope(rule.scope_type, rule.scope_id)) {
			toast({
				title: "This rule comes from Common",
				description: "Turn it off here to disable it only for this scope. To delete it for everyone, open Common.",
			});
			return;
		}
		if (ruleOverridesCommon(rule)) {
			setGenericConfirmDialog({
				open: true,
				title: "Reset rule to Common?",
				description: `"${rule.name}" will stop using this scope's override and follow the Common rule again.`,
				actionLabel: "Reset to Common",
				isDestructive: false,
				onConfirm: async () => {
					try {
						await deleteRule(rule.id).unwrap();
						toast({ title: "Reset to Common", description: `"${rule.name}" now follows Common.` });
					} catch (err: any) {
						toast({ variant: "destructive", title: "Error", description: getErrorMessage(err) || "Failed to reset rule" });
					}
				},
			});
			return;
		}
		setGenericConfirmDialog({
			open: true,
			title: "Delete Guard Rule?",
			description: `Are you sure you want to delete rule "${rule.name}"? This action cannot be undone.`,
			actionLabel: "Delete Rule",
			isDestructive: true,
			onConfirm: async () => {
				try {
					await deleteRule(rule.id).unwrap();
					toast({
						title: "Rule Deleted",
						description: `Rule "${rule.name}" was removed.`,
					});
				} catch (err: any) {
					toast({
						variant: "destructive",
						title: "Error",
						description: getErrorMessage(err) || "Failed to delete rule",
					});
				}
			},
		});
	};

	const handleConfirmDeleteTarget = (tgt: BrowserTargetWebsite) => {
		const scopedNow = governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope);
		if (scopedNow && isCommonScope(tgt.scope_type, tgt.scope_id)) {
			toast({
				title: "This domain comes from Common",
				description: "Turn monitoring off here to disable it only for this scope. To delete it for everyone, open Common.",
			});
			return;
		}
		if (targetOverridesCommon(tgt)) {
			setGenericConfirmDialog({
				open: true,
				title: "Reset domain to Common?",
				description: `"${tgt.domain}" will stop using this scope's override and follow the Common setting again.`,
				actionLabel: "Reset to Common",
				isDestructive: false,
				onConfirm: async () => {
					try {
						await deleteTarget(tgt.id).unwrap();
						toast({ title: "Reset to Common", description: `"${tgt.domain}" now follows Common.` });
					} catch (err: any) {
						toast({ variant: "destructive", title: "Error", description: getErrorMessage(err) || "Failed to reset target" });
					}
				},
			});
			return;
		}
		setGenericConfirmDialog({
			open: true,
			title: "Delete Target Domain?",
			description: `Are you sure you want to delete "${tgt.domain}" from monitored target websites? This action cannot be undone.`,
			actionLabel: "Delete Target",
			isDestructive: true,
			onConfirm: async () => {
				try {
					await deleteTarget(tgt.id).unwrap();
					toast({
						title: "Target Deleted",
						description: `Domain "${tgt.domain}" was removed.`,
					});
				} catch (err: any) {
					toast({
						variant: "destructive",
						title: "Error",
						description: getErrorMessage(err) || "Failed to delete target",
					});
				}
			},
		});
	};


	const [selectedAgentDetails, setSelectedAgentDetails] = useState<BrowserAIAgent | null>(null);
	const [agentEmailsDialogAgent, setAgentEmailsDialogAgent] = useState<BrowserAIAgent | null>(null);
	const [agentDetailsKey, setAgentDetailsKey] = useState<string>("");
	const [showAgentDetailsKey, setShowAgentDetailsKey] = useState<boolean>(false);
	const [agentDetailsKeyCopied, setAgentDetailsKeyCopied] = useState<boolean>(false);
	const [agentDetailsKeyLoading, setAgentDetailsKeyLoading] = useState<boolean>(false);
	const [agentDetailsKeyRotatedAt, setAgentDetailsKeyRotatedAt] = useState<string>("");
	const [editingContactEmail, setEditingContactEmail] = useState<string>("");
	const [contactEmailSuccess, setContactEmailSuccess] = useState<string>("");
	const [contactEmailError, setContactEmailError] = useState<string>("");

	const handleOpenAgentDetails = async (agent: BrowserAIAgent) => {
		setSelectedAgentDetails(agent);
		setAgentDetailsKey("");
		setShowAgentDetailsKey(false);
		setAgentDetailsKeyCopied(false);
		setAgentDetailsKeyRotatedAt(agent.uninstall_key_rotated_at || "");
		setEditingContactEmail(agent.contact_email || "");
		setContactEmailSuccess("");
		setContactEmailError("");
		setAgentDetailsKeyLoading(true);
		try {
			const res = await fetchAgentUninstallKey(agent.id).unwrap();
			if (res?.uninstall_key) {
				setAgentDetailsKey(res.uninstall_key);
				if (res.uninstall_key_rotated_at) {
					setAgentDetailsKeyRotatedAt(res.uninstall_key_rotated_at);
				}
			}
		} catch {
			// ignore
		} finally {
			setAgentDetailsKeyLoading(false);
		}
	};

	const handleRotateDetailsKey = () => {
		if (!selectedAgentDetails) return;
		setGenericConfirmDialog({
			open: true,
			title: "Force Rotate Daily Uninstall Key?",
			description: `Force rotate daily uninstall key for ${selectedAgentDetails.hostname || selectedAgentDetails.id} now? Old key will immediately stop working.`,
			actionLabel: "Rotate Key",
			isDestructive: false,
			onConfirm: async () => {
				try {
					const res = await rotateAgentUninstallKey(selectedAgentDetails.id).unwrap();
					if (res?.uninstall_key) {
						setAgentDetailsKey(res.uninstall_key);
						if (res.uninstall_key_rotated_at) {
							setAgentDetailsKeyRotatedAt(res.uninstall_key_rotated_at);
						}
						await navigator.clipboard.writeText(res.uninstall_key);
						setAgentDetailsKeyCopied(true);
						setTimeout(() => setAgentDetailsKeyCopied(false), 2000);
						toast({
							title: "Key Rotated",
							description: `New daily uninstall key generated and copied to clipboard.`,
						});
					}
					refetchAgents();
				} catch (err: any) {
					toast({
						variant: "destructive",
						title: "Rotation Failed",
						description: getErrorMessage(err) || "Failed to rotate Guard uninstall key",
					});
				}
			},
		});
	};

	const handleSaveContactEmail = async (override?: string) => {
		if (!selectedAgentDetails) return;
		const email = (override ?? editingContactEmail).trim();
		setContactEmailError("");
		setContactEmailSuccess("");
		if (email && (!email.includes("@") || !email.includes("."))) {
			setContactEmailError("Please enter a valid email address.");
			return;
		}
		try {
			await updateAgentContactEmail({ id: selectedAgentDetails.id, contact_email: email }).unwrap();
			setEditingContactEmail(email);
			setContactEmailSuccess(
				email ? "Contact email saved. It stays until you edit or remove it." : "Contact email removed.",
			);
			setSelectedAgentDetails((prev) => (prev ? { ...prev, contact_email: email, contact_email_pinned: true } : null));
			refetchAgents();
		} catch (err: any) {
			const data = err?.data;
			setContactEmailError(
				(typeof data?.error === "object" && data?.error?.message) ||
					(typeof data?.error === "string" ? data.error : "") ||
					data?.message ||
					err?.message ||
					"Failed to update contact email",
			);
		}
	};

	const handleOpenRemoteUninstall = async (agent: BrowserAIAgent) => {
		setTargetAgentToUninstall(agent);
		setRemoteUninstallKey("");
		setRemoteUninstallError("");
		setRemoteUninstallSuccess("");
		setShowRemoteUninstallKey(false);
		setGuardKeyHint("");
		setRemoteUninstallDialogOpen(true);
		setGuardKeyLoading(true);
		try {
			const res = await fetchAgentUninstallKey(agent.id).unwrap();
			if (res?.uninstall_key) {
				setRemoteUninstallKey(res.uninstall_key);
				const rotTime = res.uninstall_key_rotated_at
					? ` (issued ${new Date(res.uninstall_key_rotated_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})`
					: "";
				setGuardKeyHint(`Today's auto-rotating daily uninstall key (rotates every 24h${rotTime}; company key also works).`);
			}
		} catch {
			setGuardKeyHint("Could not load this Guard's key — enter today's Guard key or company uninstall key.");
		} finally {
			setGuardKeyLoading(false);
		}
	};

	const handleCopyGuardUninstallKey = async (agent: BrowserAIAgent) => {
		try {
			const res = await fetchAgentUninstallKey(agent.id).unwrap();
			if (res?.uninstall_key) {
				await navigator.clipboard.writeText(res.uninstall_key);
				toast({
					title: "Copied",
					description: `Today's daily Guard uninstall key copied to clipboard for ${res.hostname || res.agent_id}.`,
				});
			}
		} catch (err: any) {
			toast({
				variant: "destructive",
				title: "Error",
				description: getErrorMessage(err) || "Failed to load Guard uninstall key",
			});
		}
	};

	const handleRotateGuardUninstallKey = (agent: BrowserAIAgent) => {
		setGenericConfirmDialog({
			open: true,
			title: "Rotate Guard Uninstall Key?",
			description: `Manually rotate uninstall key for ${agent.hostname || agent.id} now? Note: Guard keys auto-rotate daily every 24h, but you can force rotate immediately.`,
			actionLabel: "Rotate Key",
			isDestructive: false,
			onConfirm: async () => {
				try {
					const res = await rotateAgentUninstallKey(agent.id).unwrap();
					if (res?.uninstall_key) {
						await navigator.clipboard.writeText(res.uninstall_key);
						toast({
							title: "Key Rotated",
							description: `New daily Guard uninstall key generated and copied to clipboard for ${res.hostname || res.agent_id}.`,
						});
					}
					refetchAgents();
				} catch (err: any) {
					toast({
						variant: "destructive",
						title: "Error",
						description: getErrorMessage(err) || "Failed to rotate Guard uninstall key",
					});
				}
			},
		});
	};

	const handleConfirmRemoteUninstall = async () => {
		if (!targetAgentToUninstall) return;
		const key = remoteUninstallKey.trim();
		if (!key) {
			setRemoteUninstallError("This Guard's uninstall key (or company key) is required.");
			return;
		}
		setRemoteUninstallError("");
		setRemoteUninstallSuccess("");
		try {
			await remoteUninstallAgent({ id: targetAgentToUninstall.id, key }).unwrap();
			setRemoteUninstallSuccess(
				`Remote uninstall signal sent to ${targetAgentToUninstall.hostname || targetAgentToUninstall.id}. Guard will clear PAC and remove itself on next heartbeat.`
			);
			refetchAgents();
			setTimeout(() => {
				setRemoteUninstallDialogOpen(false);
				setTargetAgentToUninstall(null);
				setRemoteUninstallSuccess("");
				setRemoteUninstallKey("");
			}, 2500);
		} catch (err: any) {
			setRemoteUninstallError(
				getErrorMessage(err) || "Failed to send remote uninstall. Use this Guard's key or the company uninstall key."
			);
		}
	};

	const handlePauseAgent = async (agent: BrowserAIAgent) => {
		try {
			await pauseAgent(agent.id).unwrap();
			toast({
				title: "Guard Paused (Standby)",
				description: `Protection paused on ${agent.hostname || agent.id}. Proxy & PAC disabled.`,
			});
			refetchAgents();
		} catch (err: any) {
			toast({
				title: "Failed to pause Guard",
				description: getErrorMessage(err) || "Could not pause agent",
				variant: "destructive",
			});
		}
	};

	const handleResumeAgent = async (agent: BrowserAIAgent) => {
		try {
			await resumeAgent(agent.id).unwrap();
			toast({
				title: "Guard Resumed (Active)",
				description: `Protection resumed on ${agent.hostname || agent.id}. Proxy & PAC re-enabled.`,
			});
			refetchAgents();
		} catch (err: any) {
			toast({
				title: "Failed to resume Guard",
				description: getErrorMessage(err) || "Could not resume agent",
				variant: "destructive",
			});
		}
	};

	const handleClearTamper = async (agent: BrowserAIAgent) => {
		try {
			await clearTamper(agent.id).unwrap();
			toast({
				title: "Tamper Alert Cleared",
				description: `Tamper status cleared on ${agent.hostname || agent.id}. Guard restored to normal status.`,
			});
			refetchAgents();
		} catch (err: any) {
			toast({
				title: "Failed to clear tamper alert",
				description: getErrorMessage(err) || "Could not clear tamper alert",
				variant: "destructive",
			});
		}
	};

	const handleAllowReinstall = async (agent: BrowserAIAgent) => {
		try {
			await allowReinstallAgent(agent.id).unwrap();
			toast({
				title: "Reinstall Allowed",
				description: `Uninstalled block cleared for ${agent.hostname || agent.id}. You can now run the installer on that laptop.`,
			});
			refetchAgents();
		} catch (err: any) {
			toast({
				title: "Failed to allow reinstall",
				description: getErrorMessage(err) || "Could not clear uninstalled status",
				variant: "destructive",
			});
		}
	};

	const handleDeleteSingleAgent = (agent: BrowserAIAgent) => {
		setGenericConfirmDialog({
			open: true,
			title: "Remove Guard from Fleet?",
			description: `Are you sure you want to remove ${agent.hostname || agent.id} from this dashboard fleet list?`,
			actionLabel: "Remove",
			isDestructive: true,
			onConfirm: async () => {
				try {
					await deleteSingleAgent(agent.id).unwrap();
					refetchAgents();
					toast({
						title: "Agent Removed",
						description: `${agent.hostname || agent.id} has been removed from the fleet list.`,
					});
				} catch (err: any) {
					toast({
						variant: "destructive",
						title: "Error",
						description: err?.data?.error?.message || err?.data?.message || err?.message || "Failed to remove agent",
					});
				}
			},
		});
	};

	const toggleSelectAllVisibleAgents = (checked: boolean) => {
		setSelectedAgentIds((prev) => {
			const next = new Set(prev);
			for (const id of visibleAgentIds) {
				if (checked) {
					next.add(id);
				} else {
					next.delete(id);
				}
			}
			return next;
		});
	};

	const toggleSelectAgent = (agentId: string, checked: boolean) => {
		setSelectedAgentIds((prev) => {
			const next = new Set(prev);
			if (checked) {
				next.add(agentId);
			} else {
				next.delete(agentId);
			}
			return next;
		});
	};

	const handleAgentBulkAction = (action: string) => {
		setAgentBulkAction(action);
		if (action === "delete") {
			if (selectedAgentCount === 0) {
				setAgentBulkAction("");
				return;
			}
			setAgentDeleteError("");
			setShowAgentDeleteDialog(true);
		}
	};

	const handleDeleteSelectedAgents = async () => {
		const ids = Array.from(selectedAgentIds);
		if (ids.length === 0) return;
		setAgentDeleteError("");
		try {
			await bulkDeleteAgents({ ids }).unwrap();
			setSelectedAgentIds(new Set());
			setAgentBulkAction("");
			setShowAgentDeleteDialog(false);
			refetchAgents();
		} catch {
			setAgentDeleteError("Could not delete selected agents. Try again.");
		}
	};

	const patchControl = async (patch: Partial<BrowserControlSettings>) => {
		if (scopeNeedsEntityPick(governanceScope)) {
			toast({
				title: "Pick a scope first",
				description: "Select a customer, BU, team, or user on the left — then settings save only for them.",
				variant: "destructive",
			});
			return false;
		}
		try {
			await updateControls({ ...patch, ...scopePayloadFromSelection(governanceScope) }).unwrap();
			return true;
		} catch {
			return false;
		}
	};

	const patchControlWithErrorToast = async (patch: Partial<BrowserControlSettings>, title: string) => {
		const ok = await patchControl(patch);
		if (!ok) toast({ title, variant: "destructive" });
		return ok;
	};

	const sharedLogAutoDelete = !!(controls.prompt_log_auto_delete || controls.search_log_auto_delete);
	const sharedLogRetention = ["1d", "7d", "30d", "90d", "180d", "365d"].includes(controls.prompt_log_retention || "")
		? controls.prompt_log_retention
		: ["1d", "7d", "30d", "90d", "180d", "365d"].includes(controls.search_log_retention || "")
			? controls.search_log_retention
			: "7d";

	const patchSharedLogAutoDelete = async (on: boolean, retention?: string) => {
		const period = retention || sharedLogRetention || "7d";
		const ok = await patchControl({
			prompt_log_auto_delete: on,
			search_log_auto_delete: on,
			prompt_log_retention: period,
			search_log_retention: period,
		});
		if (!ok) {
			toast({ title: "Could not save log retention settings", variant: "destructive" });
			return;
		}
		void refetchLogs();
		void refetchSearchLogs();
	};

	const saveUploadWarning = async () => {
		setUploadWarningError("");
		setUploadWarningSaving(true);
		const text = uploadWarningDraft.trim();
		const ok = await patchControl({ upload_warning: text });
		setUploadWarningSaving(false);
		if (!ok) {
			const msg = "Could not save warning. Try again.";
			setUploadWarningError(msg);
			toast({ title: msg, variant: "destructive" });
			return;
		}
		setUploadWarningDraft(text);
		setUploadWarningEditing(false);
		toast({ title: "Upload warning saved" });
	};

	const handleEditTarget = async () => {
		if (!editTarget || !editTargetDomain.trim()) return;
		try {
			const updates = {
				domain: editTargetDomain.trim(),
				platform_name: editTargetPlatform.trim() || "AI Platform",
				block_site: editTargetBlockSite,
				status: editTargetBlockSite ? "BLOCKED" : editTarget.monitored ? "MONITORED" : "PAUSED",
				host_role: editTargetHostRole || "",
			};
			// Editing Common while on User/Team/… forks — Common row stays as-is.
			if (
				governanceScope.scopeType !== "common" &&
				!scopeNeedsEntityPick(governanceScope) &&
				isCommonScope(editTarget.scope_type, editTarget.scope_id)
			) {
				const scopeFields = scopePayloadFromSelection(governanceScope);
				const domainKey = normalizeTargetDomain(updates.domain);
				const existing = (targetsData?.targets || []).find(
					(t) =>
						t.scope_type === scopeFields.scope_type &&
						(t.scope_id || "") === (scopeFields.scope_id || "") &&
						normalizeTargetDomain(t.domain) === domainKey,
				);
				if (existing) {
					await updateTarget({ id: existing.id, updates }).unwrap();
				} else {
					await createTarget({
						...updates,
						monitored: editTarget.monitored,
						...scopeFields,
					}).unwrap();
				}
			} else {
				await updateTarget({ id: editTarget.id, updates }).unwrap();
			}
			setEditTargetDialogOpen(false);
			setEditTarget(null);
		} catch (e: any) {
			toast({
				title: "Could not update target",
				description: getErrorMessage(e) || "Try again",
				variant: "destructive",
			});
		}
	};

	const handleToggleRuleActive = async (rule: BrowserGuardRule, active: boolean) => {
		try {
			// Editing while on User/Team/… must never mutate Common — fork to this scope.
			if (
				governanceScope.scopeType !== "common" &&
				!scopeNeedsEntityPick(governanceScope) &&
				isCommonScope(rule.scope_type, rule.scope_id)
			) {
				const scopeFields = scopePayloadFromSelection(governanceScope);
				const existing = (rulesData?.rules || []).find(
					(r) =>
						r.scope_type === scopeFields.scope_type &&
						(r.scope_id || "") === (scopeFields.scope_id || "") &&
						(r.name || "").trim().toLowerCase() === (rule.name || "").trim().toLowerCase(),
				);
				if (existing) {
					await updateRule({ id: existing.id, updates: { active } }).unwrap();
				} else {
					await createRule({
						name: rule.name,
						rule_type: rule.rule_type || "regex",
						pattern: rule.pattern || "",
						bot_provider: rule.bot_provider || "",
						bot_model: rule.bot_model || "",
						bot_prompt: rule.bot_prompt || "",
						severity: rule.severity,
						action: rule.action,
						description: rule.description || "",
						warning_message: rule.warning_message || "",
						active,
						...scopeFields,
					}).unwrap();
				}
				return;
			}
			await updateRule({ id: rule.id, updates: { active } }).unwrap();
		} catch (e: any) {
			toast({
				title: active ? "Could not enable rule" : "Could not disable rule",
				description: getErrorMessage(e) || "Try again",
				variant: "destructive",
			});
		}
	};

	const handleToggleTargetFlags = async (
		tgt: BrowserTargetWebsite,
		updates: { monitored?: boolean; block_site?: boolean } & DesktopAppFlagUpdates,
	) => {
		const monitored = updates.monitored ?? !!tgt.monitored;
		const blockSite = updates.block_site ?? !!tgt.block_site;
		// Website status follows only the website toggles — app Monitor/Block never touch it.
		const statusPatch =
			updates.monitored !== undefined || updates.block_site !== undefined
				? { status: blockSite ? "BLOCKED" : monitored ? "MONITORED" : "PAUSED" }
				: {};
		try {
			// On User/Team/… scope: changing a Common row forks a scoped copy — Common stays unchanged.
			if (
				governanceScope.scopeType !== "common" &&
				!scopeNeedsEntityPick(governanceScope) &&
				isCommonScope(tgt.scope_type, tgt.scope_id)
			) {
				const scopeFields = scopePayloadFromSelection(governanceScope);
				const domainKey = normalizeTargetDomain(tgt.domain);
				const existing = (targetsData?.targets || []).find(
					(t) =>
						t.scope_type === scopeFields.scope_type &&
						(t.scope_id || "") === (scopeFields.scope_id || "") &&
						normalizeTargetDomain(t.domain) === domainKey,
				);
				if (existing) {
					await updateTarget({
						id: existing.id,
						updates: { ...updates, ...statusPatch },
					}).unwrap();
				} else {
					await createTarget({
						domain: tgt.domain,
						platform_name: tgt.platform_name || tgt.domain,
						monitored,
						block_site: blockSite,
						apps_monitor_enabled: updates.apps_monitor_enabled ?? !!tgt.apps_monitor_enabled,
						block_app: updates.block_app ?? !!tgt.block_app,
						ask_monitor_enabled: updates.ask_monitor_enabled ?? !!tgt.ask_monitor_enabled,
						block_ask: updates.block_ask ?? !!tgt.block_ask,
						host_role: tgt.host_role || "",
						status: blockSite ? "BLOCKED" : monitored ? "MONITORED" : "PAUSED",
						...scopeFields,
					}).unwrap();
				}
				return;
			}
			await updateTarget({
				id: tgt.id,
				updates: {
					...updates,
					...statusPatch,
				},
			}).unwrap();
		} catch (e: any) {
			toast({
				title: "Could not update target",
				description: getErrorMessage(e) || "Try again",
				variant: "destructive",
			});
			throw e;
		}
	};

	const handleCreateRule = async () => {
		setRuleError("");
		if (scopeNeedsEntityPick(governanceScope)) {
			setRuleError(`Select a ${governanceScope.scopeType.replace("_", " ")} on the left sidebar first — then this rule saves only for them.`);
			return;
		}
		if (!newRuleName.trim()) {
			setRuleError("Rule name is required.");
			return;
		}
		if (!newRulePattern.trim()) {
			setRuleError("Regex pattern is required. Type one, or describe the policy and generate the pattern.");
			return;
		}
		try {
			const policyNote = newRuleBotPrompt.trim()
				? `Generated from policy: ${newRuleBotPrompt.trim().slice(0, 500)}`
				: "";
			await createRule({
				name: newRuleName.trim(),
				rule_type: "regex",
				pattern: newRulePattern.trim(),
				bot_provider: "",
				bot_model: "",
				bot_prompt: "",
				bot_reference_image: "",
				bot_reference_image_type: "",
				severity: newRuleSeverity,
				action: newRuleAction,
				description: (newRuleDescription.trim() || policyNote).trim(),
				warning_message: newRuleWarningMessage.trim(),
				active: true,
				...scopePayloadFromSelection(governanceScope),
			}).unwrap();
			setRuleDialogOpen(false);
			setNewRuleName("");
			setNewRulePattern("");
			setNewRuleBotPrompt("");
			setNewRuleBotReferenceImage("");
			setNewRuleBotReferenceImageType("");
			setNewRuleBotReferenceImagePreview("");
			setNewRuleDescription("");
			setNewRuleWarningMessage("");
			setNewRuleType("regex");
			setNewRuleBotEvalMode("ai");
			setNewRuleGeneratedPattern("");
			setNewRuleGenerateError("");
		} catch (e: any) {
			setRuleError(e?.data?.error?.message || e?.data?.message || "Failed to create rule");
		}
	};

	const generatePatternIntoNewRule = async () => {
		const prompt = newRuleBotPrompt.trim();
		setNewRuleGenerateError("");
		if (!prompt) {
			setNewRuleGenerateError("Describe what the regex should catch.");
			return;
		}
		if (newRuleRegexEngine === "ollama" && !controls.enable_ollama_inspection) {
			setNewRuleGenerateError("Local Ollama AI is disabled in Browser Settings. Please enable it in Browser Settings first.");
			return;
		}
		const provider = newRuleRegexEngine === "ollama" ? "ollama" : newRuleBotProvider.trim();
		const model = newRuleRegexEngine === "ollama" ? (ollamaStatus?.text_model || "llama3.1:latest") : newRuleBotModel.trim();
		if (newRuleRegexEngine === "api_key" && !provider) {
			setNewRuleGenerateError("Please select a cloud provider with a configured API key, or switch to Local Ollama.");
			return;
		}
		try {
			const res = await generateRegexFromPolicy({
				bot_provider: provider,
				bot_model: model,
				bot_prompt: prompt,
			}).unwrap();
			const pat = (res.pattern || "").trim();
			if (!pat) {
				setNewRuleGenerateError("Could not generate pattern from policy.");
				return;
			}
			setNewRulePattern(pat);
			setNewRuleGenerateError("");
		} catch (e: any) {
			setNewRuleGenerateError(
				e?.data?.error?.message || e?.data?.message || e?.message || "Failed to generate regex from policy.",
			);
		}
	};

	const generatePatternIntoEditRule = async () => {
		const prompt = editRuleBotPrompt.trim();
		setEditRuleGenerateError("");
		if (!prompt) {
			setEditRuleGenerateError("Describe what the regex should catch.");
			return;
		}
		if (editRuleRegexEngine === "ollama" && !controls.enable_ollama_inspection) {
			setEditRuleGenerateError("Local Ollama AI is disabled in Browser Settings. Please enable it in Browser Settings first.");
			return;
		}
		const provider = editRuleRegexEngine === "ollama" ? "ollama" : editRuleBotProvider.trim();
		const model = editRuleRegexEngine === "ollama" ? (ollamaStatus?.text_model || "llama3.1:latest") : editRuleBotModel.trim();
		if (editRuleRegexEngine === "api_key" && !provider) {
			setEditRuleGenerateError("Please select a cloud provider with a configured API key, or switch to Local Ollama.");
			return;
		}
		try {
			const res = await generateRegexFromPolicy({
				bot_provider: provider,
				bot_model: model,
				bot_prompt: prompt,
			}).unwrap();
			const pat = (res.pattern || "").trim();
			if (!pat) {
				setEditRuleGenerateError("Could not generate pattern from policy.");
				return;
			}
			setEditRulePattern(pat);
			setEditRuleGenerateError("");
		} catch (e: any) {
			setEditRuleGenerateError(
				e?.data?.error?.message || e?.data?.message || e?.message || "Failed to generate regex from policy.",
			);
		}
	};

	const handleEditRuleSubmit = async () => {
		if (!editRule || !editRuleName.trim()) return;
		setRuleError("");
		if (!editRulePattern.trim()) {
			setRuleError("Regex pattern is required.");
			return;
		}
		try {
			const policyNote = editRuleBotPrompt.trim()
				? `Generated from: ${editRuleBotPrompt.trim().slice(0, 500)}`
				: "";
			const updates: Record<string, any> = {
				name: editRuleName.trim(),
				rule_type: "regex",
				severity: editRuleSeverity,
				action: editRuleAction,
				description: (editRuleDescription.trim() || policyNote).trim(),
				warning_message: editRuleWarningMessage.trim(),
				pattern: editRulePattern.trim(),
				bot_provider: "",
				bot_model: "",
				bot_prompt: "",
				bot_reference_image: "",
				bot_reference_image_type: "",
			};
			if (
				governanceScope.scopeType !== "common" &&
				!scopeNeedsEntityPick(governanceScope) &&
				isCommonScope(editRule.scope_type, editRule.scope_id)
			) {
				// Editing a Common rule from Customer/BU/Team/User → save an override here; Common unchanged.
				const scopeFields = scopePayloadFromSelection(governanceScope);
				const originalName = (editRule.name || "").trim().toLowerCase();
				const existing = (rulesData?.rules || []).find(
					(r) =>
						r.scope_type === scopeFields.scope_type &&
						(r.scope_id || "") === (scopeFields.scope_id || "") &&
						(r.name || "").trim().toLowerCase() === originalName,
				);
				if (existing) {
					await updateRule({ id: existing.id, updates }).unwrap();
				} else {
					await createRule({
						pattern: editRule.pattern || "",
						bot_provider: editRule.bot_provider || "",
						bot_model: editRule.bot_model || "",
						bot_prompt: editRule.bot_prompt || "",
						...updates,
						active: editRule.active,
						...scopeFields,
					}).unwrap();
				}
			} else {
				await updateRule({
					id: editRule.id,
					updates,
				}).unwrap();
			}
			setEditRuleDialogOpen(false);
			setEditRule(null);
		} catch (e: any) {
			setRuleError(e?.data?.error?.message || e?.data?.message || "Failed to update rule");
		}
	};

	const logs = logsData?.logs || [];
	const promptLogCols = useLogColumnVisibility(PROMPT_LOG_COLUMNS_STORAGE_KEY, PROMPT_LOG_COLUMNS);
	const searchLogCols = useLogColumnVisibility(SEARCH_LOG_COLUMNS_STORAGE_KEY, SEARCH_LOG_COLUMNS);
	const [logSortKey, setLogSortKey] = useState<string>("timestamp");
	const [logSortDir, setLogSortDir] = useState<"asc" | "desc">("desc");
	const toggleLogSort = (key: string) => {
		if (logSortKey === key) {
			setLogSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
		} else {
			setLogSortKey(key);
			setLogSortDir("asc");
		}
	};
	const sortedLogs = useMemo(() => {
		if (!logs.length) return [];
		return [...logs].sort((a, b) => {
			let va: any = a[logSortKey as keyof typeof a] ?? "";
			let vb: any = b[logSortKey as keyof typeof b] ?? "";
			if (logSortKey === "timestamp") {
				va = new Date(a.timestamp || 0).getTime();
				vb = new Date(b.timestamp || 0).getTime();
			} else if (logSortKey === "est_tokens" || logSortKey === "tokens") {
				va = Number(a.total_tokens ?? (a.prompt_tokens ? (a.prompt_tokens + (a.completion_tokens ?? 0)) : a.est_tokens)) || 0;
				vb = Number(b.total_tokens ?? (b.prompt_tokens ? (b.prompt_tokens + (b.completion_tokens ?? 0)) : b.est_tokens)) || 0;
			} else if (logSortKey === "cost") {
				va = Number(a.cost) || 0;
				vb = Number(b.cost) || 0;
			} else {
				va = String(va).toLowerCase();
				vb = String(vb).toLowerCase();
			}
			if (va < vb) return logSortDir === "asc" ? -1 : 1;
			if (va > vb) return logSortDir === "asc" ? 1 : -1;
			return 0;
		});
	}, [logs, logSortKey, logSortDir]);

	const [searchSortKey, setSearchSortKey] = useState<string>("timestamp");
	const [searchSortDir, setSearchSortDir] = useState<"asc" | "desc">("desc");
	const toggleSearchSort = (key: string) => {
		if (searchSortKey === key) {
			setSearchSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
		} else {
			setSearchSortKey(key);
			setSearchSortDir("asc");
		}
	};
	const sortedSearchLogs = useMemo(() => {
		if (!searchLogs.length) return [];
		// Deduplicate and combine matching query + clicked result into a single row
		const merged: BrowserAISearchLogEntry[] = [];
		const queryIndexMap = new Map<string, number>();

		for (const log of searchLogs) {
			const cleanQ = (log.query || "").trim().toLowerCase();
			const key = cleanQ ? `${log.client_ip || ""}:${log.agent_hostname || ""}:${cleanQ}` : "";

			if (key && queryIndexMap.has(key)) {
				const existingIdx = queryIndexMap.get(key)!;
				const existing = merged[existingIdx];
				// Merge clicked link into existing row
				if (log.clicked_url && !existing.clicked_url) {
					existing.clicked_url = log.clicked_url;
					existing.clicked_title = log.clicked_title || existing.clicked_title;
				}
				if (log.is_incognito) existing.is_incognito = true;
				if ((log.risk_score || 0) > (existing.risk_score || 0)) {
					existing.risk_score = log.risk_score;
					existing.predictive_risk = log.predictive_risk;
					existing.risk_category = log.risk_category;
				}
				continue;
			}

			const copy = { ...log };
			if (key) {
				queryIndexMap.set(key, merged.length);
			}
			merged.push(copy);
		}

		return merged.sort((a, b) => {
			let va: any = a[searchSortKey as keyof typeof a] ?? "";
			let vb: any = b[searchSortKey as keyof typeof b] ?? "";
			if (searchSortKey === "timestamp") {
				va = new Date(a.timestamp || 0).getTime();
				vb = new Date(b.timestamp || 0).getTime();
			} else if (searchSortKey === "risk_score") {
				va = Number(a.risk_score) || 0;
				vb = Number(b.risk_score) || 0;
			} else {
				va = String(va).toLowerCase();
				vb = String(vb).toLowerCase();
			}
			if (va < vb) return searchSortDir === "asc" ? -1 : 1;
			if (va > vb) return searchSortDir === "asc" ? 1 : -1;
			return 0;
		});
	}, [searchLogs, searchSortKey, searchSortDir]);

	const [ruleSortKey, setRuleSortKey] = useState<string>("name");
	const [ruleSortDir, setRuleSortDir] = useState<"asc" | "desc">("asc");

	const [targetSortKey, setTargetSortKey] = useState<string>("domain");
	const [targetSortDir, setTargetSortDir] = useState<"asc" | "desc">("asc");
	const toggleTargetSort = (key: string) => {
		if (targetSortKey === key) {
			setTargetSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
		} else {
			setTargetSortKey(key);
			setTargetSortDir("asc");
		}
	};

	const totalLogs = logsData?.total || logs.length;
	const rules = rulesData?.rules || [];
	const targets = targetsData?.targets || [];
	const scopedRules = useMemo(
		() =>
			rowsVisibleInScope(rules, governanceScope, (r) => (r.name || "").trim().toLowerCase()),
		[rules, governanceScope],
	);
	/** In a Customer/BU/Team/User view with an entity picked. */
	const inScopedView = governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope);
	const commonRuleNames = useMemo(
		() =>
			new Set(
				rules
					.filter((r) => isCommonScope(r.scope_type, r.scope_id))
					.map((r) => (r.name || "").trim().toLowerCase())
					.filter(Boolean),
			),
		[rules],
	);
	const commonTargetDomains = useMemo(
		() =>
			new Set(
				targets
					.filter((t) => isCommonScope(t.scope_type, t.scope_id))
					.map((t) => normalizeTargetDomain(t.domain))
					.filter(Boolean),
			),
		[targets],
	);
	/** Scoped row that shadows a Common row with the same name. */
	const ruleOverridesCommon = (r: BrowserGuardRule) =>
		inScopedView && !isCommonScope(r.scope_type, r.scope_id) && commonRuleNames.has((r.name || "").trim().toLowerCase());
	const targetOverridesCommon = (t: BrowserTargetWebsite) =>
		inScopedView && !isCommonScope(t.scope_type, t.scope_id) && commonTargetDomains.has(normalizeTargetDomain(t.domain));
	const scopedTargets = useMemo(
		() => rowsVisibleInScope(targets, governanceScope, (t) => normalizeTargetDomain(t.domain)),
		[targets, governanceScope],
	);
	const addedTargetDomains = scopedTargets.map((t) => t.domain);
	const newTargetRelatedGroup = relatedHostsForDomain(newTargetDomain);

	const handleToggleDesktopApp = useCallback(
		async (
			app: TargetDesktopAppDef,
			updates: DesktopAppFlagUpdates,
		) => {
			if (scopeNeedsEntityPick(governanceScope)) {
				toast({
					title: "Select a scope first",
					description: `Pick a ${governanceScope.scopeType.replace("_", " ")} on the left sidebar, then enable or block apps for that scope.`,
					variant: "destructive",
				});
				throw new Error("scope required");
			}
			const existing = findTargetForDesktopApp(app, scopedTargets);
			if (existing) {
				await handleToggleTargetFlags(existing, updates);
				return;
			}
			// App-only row: website stays unmonitored + unblocked; only the desktop app is affected.
			const blockApp = updates.block_app ?? false;
			const appsOn = updates.apps_monitor_enabled ?? false;
			const scopeFields = scopePayloadFromSelection(governanceScope);
			try {
				await createTarget({
					domain: app.domain,
					platform_name: app.platform,
					monitored: false,
					block_site: false,
					apps_monitor_enabled: appsOn,
					block_app: blockApp,
					ask_monitor_enabled: updates.ask_monitor_enabled ?? false,
					block_ask: updates.block_ask ?? false,
					status: "PAUSED",
					...scopeFields,
				}).unwrap();
			} catch (e: any) {
				toast({
					title: "Could not update target app",
					description: getErrorMessage(e) || "Try again",
					variant: "destructive",
				});
				throw e;
			}
		},
		[governanceScope, scopedTargets, toast, createTarget],
	);

	// Dynamic Platform filter options based on all configured Target Websites + logged platforms
	const availablePlatformOptions = useMemo(() => {
		const map = new Map<string, string>();

		// 1. From all Target Websites configured by user
		for (const t of targets) {
			const p = (t.platform_name || "").trim();
			const d = (t.domain || "").trim();
			const name = p || d;
			if (name && !map.has(name)) {
				map.set(name, name);
			}
		}

		// 2. From all actual logs recorded
		for (const l of logs) {
			const p = (l.platform || "").trim();
			if (p && !map.has(p)) {
				map.set(p, p);
			}
		}

		// Keep the current filter value if it is not in the configured list yet.
		if (selectedPlatform && selectedPlatform !== "all" && !map.has(selectedPlatform)) {
			map.set(selectedPlatform, selectedPlatform);
		}

		return Array.from(map.entries())
			.map(([value, label]) => ({ value, label }))
			.sort((a, b) => a.label.localeCompare(b.label));
	}, [targets, logs, selectedPlatform]);

	const activeRulesCount = rules.filter((r) => r.active).length;
	const monitoredTargetsCount = targets.filter((t) => t.monitored).length;
	const overviewTotal = overviewStats?.total ?? 0;
	const blockedCount = overviewStats?.blocked ?? 0;
	const warnedCount = overviewStats?.warned ?? 0;
	const redactedCount = overviewDashboard?.redacted ?? 0;
	const highRiskCount = overviewStats?.high_risk ?? 0;
	const avgRiskScore = overviewStats?.avg_risk ?? 0;

	const overviewPlatformOptions = useMemo(() => {
		const map = new Map<string, string>();
		for (const t of targets) {
			const p = String(t.platform_name || "").trim();
			if (p) map.set(p.toLowerCase(), p);
		}
		for (const p of overviewDashboard?.platforms || []) {
			const name = (p.name || "").trim();
			if (name && name !== "unknown") map.set(name.toLowerCase(), name);
		}
		if (overviewPlatform && overviewPlatform !== "all" && !map.has(overviewPlatform.toLowerCase())) {
			map.set(overviewPlatform.toLowerCase(), overviewPlatform);
		}
		return Array.from(map.entries())
			.map(([value, label]) => ({ value, label }))
			.sort((a, b) => a.label.localeCompare(b.label));
	}, [targets, overviewDashboard?.platforms, overviewPlatform]);

	const handleCopyPrompt = (text: string) => {
		navigator.clipboard.writeText(text);
		setCopiedPrompt(true);
		setTimeout(() => setCopiedPrompt(false), 2000);
	};

	const handleDownloadSetupPackage = async (platform: "all" | "windows" | "mac" | "extension" = "all") => {
		if (platform === "windows") {
			setDownloadingWindows(true);
		} else if (platform === "mac") {
			setDownloadingMac(true);
		} else if (platform === "extension") {
			setDownloadingExtension(true);
		} else {
			setDownloadingSuite(true);
		}
		setSetupPackageError("");
		try {
			const apiPath = `${getApiBaseUrl()}/browser-ai/setup/download.zip?platform=${platform}`;
			const filename =
				platform === "all"
					? "UnifAI_Guard_Suite.zip"
					: platform === "mac"
						? "YP_Raksha_macOS.zip"
						: platform === "extension"
							? "YP_Raksha_Extension.zip"
							: "YP_Raksha_Windows.zip";
			// Probe with a 1-byte Range GET (not full-file fetch+blob). Buffering the ~150MB
			// suite in JS memory is what caused Chrome "Failed to fetch".
			const probe = await fetch(apiPath, {
				method: "GET",
				credentials: "include",
				headers: { Range: "bytes=0-0" },
			});
			if (!probe.ok) {
				let msg = `Download failed (${probe.status})`;
				try {
					const errJson = await probe.json();
					const serverMsg =
						typeof errJson?.error === "string"
							? errJson.error
							: errJson?.error?.message || errJson?.message;
					if (serverMsg) msg = serverMsg;
				} catch {
					// keep status msg
				}
				throw new Error(msg);
			}
			// Cancel reading the tiny probe body, then let the browser stream the full file.
			try {
				await probe.body?.cancel();
			} catch {
				/* ignore */
			}
			const link = document.createElement("a");
			link.href = apiPath;
			link.download = filename;
			link.rel = "noopener";
			document.body.appendChild(link);
			link.click();
			link.remove();
			toast({ title: "Download started", description: filename });
		} catch (error) {
			const msg = error instanceof Error ? error.message : `Failed to download ${platform} package`;
			setSetupPackageError(msg);
			toast({ title: "Download failed", description: msg, variant: "destructive" });
		} finally {
			if (platform === "windows") {
				setDownloadingWindows(false);
			} else if (platform === "mac") {
				setDownloadingMac(false);
			} else if (platform === "extension") {
				setDownloadingExtension(false);
			} else {
				setDownloadingSuite(false);
			}
		}
	};

	const handleRebuildPackages = async () => {
		setRebuildingPackages(true);
		try {
			const res = await fetch(`${getApiBaseUrl()}/browser-ai/setup/rebuild`, {
				method: "POST",
				credentials: "include",
				headers: { "Content-Type": "application/json" },
			});
			if (!res.ok) {
				const errJson = await res.json().catch(() => ({}));
				refetchRebuildHistory();
				const e = errJson?.error;
				throw new Error(
					(typeof e === "object" && e?.message) || (typeof e === "string" ? e : "") || errJson?.message || "Failed to configure from .env",
				);
			}
			const data = await res.json();
			const ver = data?.version ? ` v${data.version}` : "";
			const platformHints: string[] = [];
			if (data?.windows_ready === false) platformHints.push("Windows package missing");
			if (data?.macos_ready === false) platformHints.push("macOS ZIP missing");
			if (data?.proxy_bundle?.error) platformHints.push("Guard code not published");
			const hint =
				platformHints.length > 0
					? ` Warning: ${platformHints.join("; ")}.`
					: "";
			const bundleSha: string = data?.proxy_bundle?.sha256 || "";
			toast({
				title:
					data?.mode === "prebuilt"
						? bundleSha
							? `Configured · Guard code ${bundleSha.slice(0, 8)}`
							: `Configured from .env${ver}`
						: `Configured & published${ver}`,
				description:
					(data?.message ||
						"Synced every Guard config from .env and published. Installed Guards with matching guard_secret silent-update on next check.") +
					hint,
				variant: platformHints.length > 0 ? "destructive" : "default",
			});
			refetchSetupInfo();
			refetchAgents();
			refetchRebuildHistory();
		} catch (error) {
			toast({
				title: "Configure Failed",
				description: error instanceof Error ? error.message : "Failed to sync .env / rebuild Guard packages",
				variant: "destructive",
			});
		} finally {
			setRebuildingPackages(false);
		}
	};

	const handleSaveUninstallKey = async () => {
		setUninstallKeyMessage("");
		setUninstallKeyError("");
		const nextKey = uninstallKeyInput.trim();
		if (nextKey.length < 12 || nextKey === "12345678") {
			setUninstallKeyError("Use a company uninstall key of at least 12 characters.");
			return;
		}
		try {
			await saveUninstallKey({
				key: nextKey,
				require_uninstall_key: true,
				updated_by: "admin",
			}).unwrap();
			setSavedUninstallKeyDisplay(nextKey);
			setUninstallKeyInput("");
			setUninstallKeyEditing(false);
			setShowUninstallKey(true);
			setUninstallKeyMessage("Uninstall key saved successfully.");
			refetchAgentSettings();
		} catch (error) {
			setUninstallKeyError(getErrorMessage(error) || "Failed to save uninstall key");
		}
	};

	const fetchLicense = useCallback(async () => {
		setLoadingLicense(true);
		try {
			const res = await fetch("/api/browser-ai/license", { credentials: "include" });
			if (res.ok) {
				const json = await res.json();
				if (json.license) {
					setLicenseInfo(json.license);
				}
			}
		} catch {
		} finally {
			setLoadingLicense(false);
		}
	}, []);

	useEffect(() => {
		if (activeTab === "setup" || activeTab === "agents") {
			void fetchLicense();
		}
	}, [activeTab, fetchLicense]);

	const handleActivateLicense = async (rawKey: string) => {
		const key = rawKey.trim();
		if (!key) {
			setLicenseError("Choose a .lic file to activate.");
			return;
		}
		setActivatingLicense(true);
		setLicenseError("");
		setLicenseMessage("");
		try {
			const res = await fetch("/api/browser-ai/license/activate", {
				method: "POST",
				credentials: "include",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ license_key: key }),
			});
			const json = await res.json().catch(() => ({}));
			if (res.ok && json.status === "success") {
				setLicenseMessage(json.message || "License activated successfully!");
				if (json.license) {
					setLicenseInfo(json.license);
				}
				toast({
					title: "License Activated",
					description: `Enabled ${json.license?.max_seats ?? 0} seats for ${json.license?.client_name || "the licensed organization"}.`,
				});
			} else {
				const errField = json?.error;
				const errText =
					(typeof errField === "object" && errField && typeof errField.message === "string" && errField.message) ||
					(typeof errField === "string" ? errField : "") ||
					(typeof json?.message === "string" ? json.message : "");
				setLicenseError(errText || "License verification failed. The file must be a signed .lic from YesPanchi.");
			}
		} catch (err: any) {
			setLicenseError(err?.message || "Failed to communicate with license server.");
		} finally {
			setActivatingLicense(false);
		}
	};

	const handleCreateTarget = async () => {
		if (scopeNeedsEntityPick(governanceScope)) {
			setTargetError(`Select a ${governanceScope.scopeType.replace("_", " ")} on the left sidebar first — then this domain saves only for them.`);
			return;
		}
		const domain = normalizeTargetDomain(newTargetDomain);
		if (!domain) {
			setTargetError(
				"Enter a valid domain only (e.g. chatgpt.com or chat.example.com). URLs are cleaned automatically; spaces and invalid hosts are rejected.",
			);
			return;
		}
		setTargetError("");
		const platformName = newTargetPlatform.trim() || domain;
		const scopeFields = scopePayloadFromSelection(governanceScope);
		const payload = {
			platform_name: platformName,
			monitored: true,
			block_site: newTargetBlockSite,
			status: newTargetBlockSite ? "BLOCKED" : "MONITORED",
			...scopeFields,
		};
		try {
			const created = await createTarget({ domain, ...payload, host_role: newTargetHostRole || "" }).unwrap();
			const parentId = created?.target?.id || "";
			for (const extra of customRelatedHosts) {
				const host = normalizeTargetDomain(extra.host);
				if (!host || host === domain) continue;
				try {
					await createTarget({
						domain: host,
						...payload,
						parent_id: parentId,
						host_role: extra.role || "",
					}).unwrap();
				} catch {
					const existing = targets.find(
						(t) =>
							normalizeTargetDomain(t.domain) === host &&
							(t.scope_type || "common") === (scopeFields.scope_type || "common") &&
							(t.scope_id || "") === (scopeFields.scope_id || ""),
					);
					if (existing && parentId) {
						try {
							await updateTarget({
								id: existing.id,
								updates: { parent_id: parentId, host_role: extra.role || "" },
							}).unwrap();
						} catch {
							// already in the list — skip
						}
					}
				}
			}



			setNewTargetDomain("");
			setNewTargetPlatform("");
			setNewTargetHostRole("");
			setNewTargetBlockSite(false);
			setCustomRelatedHosts([{ host: "", role: "" }]);
			setTargetDialogOpen(false);
		} catch (err: any) {
			setTargetError(err?.data?.error?.message || err?.data?.message || err?.message || "Failed to create target domain");
		}
	};

	const fillSuggestedRelatedHost = (host: string) => {
		const n = normalizeTargetDomain(host);
		if (!n) return;
		setCustomRelatedHosts((prev) => {
			if (prev.some((v) => normalizeTargetDomain(v.host) === n)) return prev;
			const emptyIdx = prev.findIndex((v) => !v.host.trim());
			if (emptyIdx >= 0) {
				const next = [...prev];
				next[emptyIdx] = { host: n, role: "" };
				return next;
			}
			return [...prev, { host: n, role: "" }];
		});
	};

	const handleAddRelatedHost = async (parent: BrowserTargetWebsite, host: string, role: HostRole = "") => {
		const domain = normalizeTargetDomain(host);
		if (!domain || domain === normalizeTargetDomain(parent.domain)) return;
		if (
			governanceScope.scopeType !== "common" &&
			!scopeNeedsEntityPick(governanceScope) &&
			isCommonScope(parent.scope_type, parent.scope_id)
		) {
			setTargetError("This domain comes from Common. Add related hosts in Common, or add the host as a new target for this scope.");
			return;
		}
		const parentId = parent.parent_id || parent.id;
		const payload = {
			domain,
			platform_name: parent.platform_name || domain,
			monitored: parent.monitored,
			block_site: !!parent.block_site,
			status: parent.block_site ? "BLOCKED" : parent.monitored ? "MONITORED" : "PAUSED",
			parent_id: parentId,
			host_role: role || "",
			scope_type: parent.scope_type || "common",
			scope_id: parent.scope_id || "",
			scope_label: parent.scope_label || "",
		};
		try {
			await createTarget(payload).unwrap();
		} catch (err: any) {
			const existing = targets.find(
				(t) =>
					normalizeTargetDomain(t.domain) === domain &&
					(t.scope_type || "common") === (parent.scope_type || "common") &&
					(t.scope_id || "") === (parent.scope_id || ""),
			);
			if (existing) {
				try {
					await updateTarget({ id: existing.id, updates: { parent_id: parentId } }).unwrap();
					return;
				} catch {
					// fall through
				}
			}
			setTargetError(err?.data?.error?.message || err?.data?.message || err?.message || "Failed to add related host");
		}
	};

	const getAgentStatusBadge = (status: string, uninstallRequested?: boolean, lastSeenAt?: string, healthStatus?: string) => {
		const s = (status || "").toLowerCase();
		const hs = (healthStatus || "").toLowerCase();
		// Authorized website/key uninstall wins over any leftover tamper health.
		if (s === "uninstalled") {
			return (
				<Badge className="bg-slate-800 text-slate-300 border border-slate-700 text-xs" title="Authorized website/key uninstall — Guard removed from this laptop">
					Uninstalled
				</Badge>
			);
		}
		if (s === "tampered" || hs === "tampered" || hs.includes("tamper") || hs.includes("unauthorized")) {
			return (
				<Badge className="bg-rose-950 text-rose-300 border border-rose-700 gap-1 inline-flex items-center text-xs" title="Warning: Tamper Attempt Detected">
					<AlertTriangle className="h-3 w-3 shrink-0" />
					Tampered
				</Badge>
			);
		}
		if (s === "paused") {
			return (
				<Badge className="bg-amber-950/80 text-amber-300 border border-amber-700/80 gap-1 inline-flex items-center text-xs" title="Paused (Standby)">
					<Pause className="h-3 w-3 shrink-0" />
					Paused
				</Badge>
			);
		}
		if (s === "uninstall_pending" || uninstallRequested) {
			return <Badge className="bg-amber-950 text-amber-300 border border-amber-800 text-xs" title="Uninstall pending">Uninstalling</Badge>;
		}
		if (s === "active") {
			const diff = lastSeenAt ? Date.now() - new Date(lastSeenAt).getTime() : Infinity;
			const isLive = Boolean(lastSeenAt) && !isNaN(diff) && diff >= 0 && diff <= 5 * 60 * 1000;
			if (!isLive) {
				return (
					<Badge
						className="bg-slate-900 text-slate-400 border border-slate-700 gap-1 inline-flex items-center text-xs"
						title="Offline — laptop network unreachable (or asleep). Guard stays installed; will auto-reactivate when network signal returns."
					>
						<AlertTriangle className="h-3 w-3 shrink-0 text-amber-400" />
						Offline
					</Badge>
				);
			}
			return (
				<Badge className="bg-emerald-950 text-emerald-400 border border-emerald-800 gap-1 inline-flex items-center text-[10px] py-0 px-1.5 font-medium" title="Live: Guard is actively running and protecting this laptop">
					<span className="h-1.5 w-1.5 rounded-full bg-emerald-400 inline-block" />
					Active (Live)
				</Badge>
			);
		}
		return <Badge className="bg-slate-800 text-slate-300 border border-slate-700 text-xs">{status || "offline"}</Badge>;
	};

	const nicGuidOnly = (raw?: string) => {
		if (!raw) return "";
		const m = raw.match(/\{[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}/);
		if (m) return m[0].toUpperCase();
		return raw.trim();
	};

	const filteredRules = useMemo(() => {
		const list = scopedRules.filter(
			(r) =>
				r.name.toLowerCase().includes(ruleSearch.toLowerCase()) ||
				(r.pattern || "").toLowerCase().includes(ruleSearch.toLowerCase()) ||
				(r.bot_prompt || "").toLowerCase().includes(ruleSearch.toLowerCase()) ||
				(r.description || "").toLowerCase().includes(ruleSearch.toLowerCase())
		);
		return [...list].sort((a, b) => {
			let va: any = a[ruleSortKey as keyof typeof a] ?? "";
			let vb: any = b[ruleSortKey as keyof typeof b] ?? "";
			if (ruleSortKey === "severity") {
				const rank: Record<string, number> = { CRITICAL: 3, HIGH: 2, MEDIUM: 1 };
				va = rank[a.severity] || 0;
				vb = rank[b.severity] || 0;
			} else if (ruleSortKey === "active") {
				va = a.active ? 1 : 0;
				vb = b.active ? 1 : 0;
			} else {
				va = String(va).toLowerCase();
				vb = String(vb).toLowerCase();
			}
			if (va < vb) return ruleSortDir === "asc" ? -1 : 1;
			if (va > vb) return ruleSortDir === "asc" ? 1 : -1;
			return 0;
		});
	}, [scopedRules, ruleSearch, ruleSortKey, ruleSortDir]);

	useEffect(() => {
		setRulesPageOffset(0);
	}, [ruleSearch, rulesPageLimit, governanceScope]);

	useEffect(() => {
		setTargetPageOffset(0);
	}, [governanceScope]);

	const rulesTotalPages = Math.ceil(filteredRules.length / rulesPageLimit) || 1;
	const rulesCurrentPage = Math.floor(rulesPageOffset / rulesPageLimit) + 1;
	const pagedRules = filteredRules.slice(rulesPageOffset, rulesPageOffset + rulesPageLimit);

	const getBrowserAiExportPayload = async (): Promise<ExportFormatsPayload> => {
		if (activeTab === "rules") {
			// Column headers match Import Rules Excel template (round-trip safe).
			return {
				filename: "browser-ai-guard-rules",
				title: "Browser AI — Guard Rules",
				subtitle: `${filteredRules.length} rule(s)`,
				columns: [
					{ key: "name", header: "Rule Name" },
					{ key: "rule_type", header: "Rule Type" },
					{ key: "pattern", header: "Pattern" },
					{ key: "severity", header: "Severity" },
					{ key: "action", header: "Action" },
					{ key: "warning_message", header: "Warning Message" },
					{ key: "active", header: "Active" },
					{ key: "description", header: "Description" },
				],
				rows: filteredRules.map((r) => ({
					name: r.name,
					rule_type: "regex",
					pattern: r.pattern || "",
					severity: r.severity,
					action: r.action,
					warning_message: r.warning_message || "",
					active: r.active ? "TRUE" : "FALSE",
					description: r.description || "",
				})),
				json: filteredRules.map((r) => ({
					name: r.name,
					rule_type: "regex",
					pattern: r.pattern || "",
					severity: r.severity,
					action: r.action,
					warning_message: r.warning_message || "",
					active: !!r.active,
					description: r.description || "",
				})),
			};
		}
		if (activeTab === "targets") {
			// Columns match Download Template / Import (round-trip safe).
			return {
				filename: "browser-ai-targets",
				title: "Browser AI — Target Websites",
				subtitle: `${targets.length} target(s)`,
				columns: [
					{ key: "domain", header: "Domain" },
					{ key: "platform_name", header: "Platform Name" },
					{ key: "host_role", header: "Host Role" },
					{ key: "monitored", header: "Monitored" },
					{ key: "block_site", header: "Block Entire Website" },
				],
				rows: targets.map((t) => ({
					domain: t.domain,
					platform_name: t.platform_name || "",
					host_role: t.host_role || "",
					monitored: t.monitored ? "TRUE" : "FALSE",
					block_site: t.block_site ? "TRUE" : "FALSE",
				})),
				json: targets.map((t) => ({
					domain: t.domain,
					platform_name: t.platform_name || "",
					host_role: t.host_role || "",
					monitored: !!t.monitored,
					block_site: !!t.block_site,
					status: t.block_site ? "Blocked" : t.monitored ? "Monitored" : "Paused",
				})),
			};
		}
		if (activeTab === "agents") {
			return {
				filename: "browser-ai-agents",
				title: "Browser AI — Guard Agents",
				subtitle: `${agents.length} agent(s)`,
				columns: [
					{ key: "hostname", header: "Hostname" },
					{ key: "agent_id", header: "Agent ID" },
					{ key: "user", header: "User" },
					{ key: "ip", header: "IP Address" },
					{ key: "mac", header: "Physical Address (MAC)" },
					{ key: "transport", header: "Transport Name" },
					{ key: "version", header: "Version" },
					{ key: "extension", header: "Extension" },
					{ key: "agent_type", header: "Source" },
					{ key: "status", header: "Status" },
					{ key: "last_seen", header: "Last seen" },
				],
				rows: agents.map((a) => ({
					hostname: a.hostname || "",
					agent_id: a.id || "",
					user: a.username || "—",
					ip: a.ip_address || "—",
					mac: a.mac_address || "—",
					transport: a.transport_name || (a.agent_type === "network" ? "Network Proxy" : `${PRODUCT_NAME} Guard`),
					version: `v${a.agent_version || "1.0"}`,
					extension: (a.status === "uninstalled" || a.uninstall_requested) ? "Uninstalled" : (a.extension_status === "connected" ? "Connected" : (a.extension_status === "installed" || a.extension_status === "not_installed") ? "Installed" : (a.extension_status === "uninstalled" ? "Uninstalled" : "Off")),
					agent_type: a.agent_type || "endpoint",
					status: a.status || "",
					last_seen: a.last_seen_at ? new Date(a.last_seen_at).toLocaleString() : "—",
				})),
			};
		}
		if (activeTab === "telemetry") {
			return {
				filename: "browser-ai-guard-insights",
				title: "Browser AI — Guard Insights",
				subtitle: `${filteredTelemetryAgents.length} agent(s)`,
				columns: [
					{ key: "host", header: "Host" },
					{ key: "user", header: "User" },
					{ key: "ip", header: "Host User IP" },
					{ key: "mac", header: "Physical Address (MAC)" },
					{ key: "transport", header: "Transport Name" },
					{ key: "version", header: "Version" },
					{ key: "allowed", header: "Allowed" },
					{ key: "blocked", header: "Blocked" },
					{ key: "warned", header: "Warned" },
					{ key: "redacted", header: "Redacted" },
					{ key: "status", header: "Status" },
					{ key: "last_seen", header: "Last seen" },
				],
				rows: filteredTelemetryAgents.map(
					({ agent, allowedCount, blockedCount, warnCount, redactCount, isOnline }) => ({
						host: agent.hostname || "Unknown",
						user: agent.username || "—",
						ip: agent.ip_address || "—",
						mac: agent.mac_address || "—",
						transport: agent.transport_name || (agent.agent_type === "network" ? "Network Proxy" : `${PRODUCT_NAME} Guard`),
						version: `v${agent.agent_version || "1.0"}`,
						allowed: allowedCount,
						blocked: blockedCount,
						warned: warnCount,
						redacted: redactCount,
						status: isOnline ? "Active" : "Offline",
						last_seen: agent.last_seen_at ? new Date(agent.last_seen_at).toLocaleString() : "—",
					})
				),
			};
		}
		if (activeTab === "overview") {
			return {
				filename: "browser-ai-overview",
				title: "Browser AI — Overview Summary",
				subtitle: `Window: ${overviewWindow}${overviewPlatform !== "all" ? ` · Platform: ${overviewPlatform}` : ""}`,
				columns: [
					{ key: "metric", header: "Security Metric" },
					{ key: "value", header: "Value" },
					{ key: "description", header: "Description" },
				],
				rows: [
					{ metric: "Total Prompts Intercepted", value: overviewTotal, description: "Passing through HTTPS proxy" },
					{ metric: "Redacted Prompts", value: redactedCount, description: "Prompt forwarded with redaction applied" },
					{ metric: "Warned Prompts", value: warnedCount, description: "Prompt allowed with a warning" },
					{ metric: "Predictive High Risk", value: highRiskCount, description: `Avg Risk Score: ${avgRiskScore}%` },
					{ metric: "Blocked Violations", value: blockedCount, description: "Blocked + verification failed" },
					{ metric: "Sensitive / PII", value: overviewDashboard?.sensitive_events ?? 0, description: "Confidential / unscanned / PII categories" },
					{ metric: "Tokens Used", value: overviewDashboard?.total_tokens ?? 0, description: `Est. cost $${(overviewDashboard?.total_cost ?? 0).toFixed(6)}` },
					{ metric: "Unique Desktops", value: overviewDashboard?.unique_users ?? 0, description: "Distinct users / hosts in window" },
					{ metric: "Enforcement Signals", value: overviewDashboard?.leak_events ?? 0, description: "Blocked / redacted / warned / sensitive categories" },
					{ metric: "Guards Online", value: overviewDashboard?.agents_online ?? 0, description: `${overviewDashboard?.agents_offline ?? 0} offline` },
					{ metric: "Tampered Agents", value: overviewDashboard?.agents_tampered ?? 0, description: `${overviewDashboard?.uninstall_attempts ?? 0} uninstall attempts` },
					{ metric: "Monitored Target Websites", value: targets.length, description: "AI websites configured for monitoring" },
					{ metric: "Registered Guard Agents", value: agents.length, description: "Fleet devices connected" },
				],
			};
		}
		if (activeTab === "search-logs") {
			let exportSearchLogs = searchLogs;
			if (totalSearchLogs > searchLogs.length) {
				try {
					const params = new URLSearchParams({
						limit: String(Math.min(5000, totalSearchLogs)),
						offset: "0",
					});
					if (searchEngineFilter && searchEngineFilter !== "all") params.set("engine", searchEngineFilter);
					if (searchBrowserFilter && searchBrowserFilter !== "all") params.set("browser", searchBrowserFilter);
					if (searchIncognitoFilter && searchIncognitoFilter !== "all") params.set("is_incognito", searchIncognitoFilter);
					if (searchLogQuery) params.set("search", searchLogQuery);
					const res = await fetch(`/api/browser-ai/search-logs?${params.toString()}`);
					if (res.ok) {
						const data = await res.json();
						if (Array.isArray(data.logs) && data.logs.length > 0) {
							exportSearchLogs = data.logs;
						}
					}
				} catch {
					// fallback to current page
				}
			}
			return {
				filename: "browser-ai-search-logs",
				title: "Browser AI — Search Logs",
				subtitle: `${exportSearchLogs.length} of ${totalSearchLogs} search log(s)`,
				columns: [
					{ key: "date", header: "Date" },
					{ key: "time", header: "Time" },
					{ key: "desktop_name", header: "Desktop Name" },
					{ key: "engine", header: "Search Engine" },
					{ key: "browser", header: "Browser" },
					{ key: "privacy", header: "Privacy Mode" },
					{ key: "query", header: "Search Query / Prompt" },
					{ key: "clicked", header: "Clicked Result Link" },
					{ key: "threat", header: "Threat Risk" },
				],
				rows: exportSearchLogs.map((log) => ({
					date: formatLogDate(log.timestamp),
					time: formatLogTime(log.timestamp),
					desktop_name: log.agent_hostname || "",
					engine: log.engine || "",
					browser: log.browser || "",
					privacy: log.is_incognito ? "Incognito / InPrivate" : "Normal",
					query: log.query || "",
					clicked: log.clicked_url || "—",
					threat: [
						log.predictive_risk || "",
						log.risk_score != null ? `(${log.risk_score}%)` : "",
						log.risk_category || "",
					]
						.filter(Boolean)
						.join(" "),
				})),
			};
		}
		// overview + logs — same columns as Prompt Logs table
		let exportLogs = logs;
		if (totalLogs > logs.length) {
			try {
				const params = new URLSearchParams({
					limit: String(Math.min(5000, totalLogs)),
					offset: "0",
				});
				if (selectedPlatform && selectedPlatform !== "all") params.set("platform", selectedPlatform);
				if (selectedAction && selectedAction !== "all") params.set("action", selectedAction);
				if (searchQuery) params.set("search", searchQuery);
				const res = await fetch(`/api/browser-ai/logs?${params.toString()}`);
				if (res.ok) {
					const data = await res.json();
					if (Array.isArray(data.logs) && data.logs.length > 0) {
						exportLogs = data.logs;
					}
				}
			} catch {
				// fallback to current page
			}
		}
		const promptPreviewForExport = (log: (typeof logs)[number]) => {
			const stored = (log.user_prompt_full || log.user_prompt_preview || "").trim();
			if (isScreenshotLog(log)) {
				const text = logScreenshotPromptText(log);
				return text ? `Screen Capture Restricted -- ${text}` : "Screen Capture Restricted";
			}
			if (isDownloadLog(log)) {
				const text = logDownloadPromptText(log);
				return text ? `Download Blocked -- ${text}` : "Download Blocked";
			}
			if (isClipboardLog(log)) {
				const isCopy = isClipboardCopyLog(log);
				const text = logClipboardPromptText(log);
				return text ? `${isCopy ? "Clipboard Copy" : "Clipboard Paste"} -- ${text}` : (isCopy ? "Clipboard Copy" : "Clipboard Paste");
			}
			if (isDragDropLog(log)) {
				const text = logDragDropPromptText(log);
				return text ? `Drag & Drop -- ${text}` : "Drag & Drop";
			}
			const legacyUpload = stored.startsWith("[FILE UPLOAD]") || stored.startsWith("[VOICE UPLOAD]");
			if (isFileUploadLog(log) && stored && !legacyUpload) return stored.slice(0, 500);
			if (isFileUploadLog(log)) {
				const label = logAttachmentLabel(log);
				const caption = logUserCaption(log);
				return caption ? `${label}--${caption}` : label;
			}
			return stored.slice(0, 500);
		};
		const promptDetailsForExport = (log: (typeof logs)[number]) => {
			const parts: string[] = [];
			if (log.rule_triggered) parts.push(`Rule: ${log.rule_triggered}`);
			const mw = logMatchedWords(log);
			if (mw) parts.push(`Matched: ${mw}`);
			if (log.predicted_category) parts.push(`Category: ${log.predicted_category}`);
			if (log.predictive_risk && log.predictive_risk !== "LOW") parts.push(`Risk: ${log.predictive_risk}`);
			if (log.attachment_name) parts.push(`File: ${log.attachment_name}`);
			if (parts.length === 0) {
				return normalizeLogAction(log.action) === "Blocked" ? "Blocked by security rule" : "Standard prompt";
			}
			return parts.join(" · ");
		};
		return {
			filename: "browser-ai-prompt-logs",
			title: "Browser AI — Prompt Logs",
			subtitle: `${exportLogs.length} of ${totalLogs} log(s)`,
			columns: [
				{ key: "date", header: "Date" },
				{ key: "time", header: "Time" },
				{ key: "desktop_name", header: "Desktop Name" },
				{ key: "monitor", header: "Monitor" },
				{ key: "platform", header: "Platform" },
				{ key: "prompt", header: "User Prompt" },
				{ key: "tokens", header: "Input Tokens" },
				{ key: "cost", header: "Cost ($)" },
				{ key: "action", header: "Action" },
				{ key: "matched_words", header: "Rule matched words" },
				{ key: "details", header: "Security & Policy Details" },
			],
			rows: exportLogs.map((log) => ({
				date: formatLogDate(log.timestamp),
				time: formatLogTime(log.timestamp),
				desktop_name: log.agent_hostname || log.agent_id || "",
				monitor: logMonitorLabel(log),
				platform: log.platform || "",
				prompt: promptPreviewForExport(log),
				tokens: `${log.prompt_tokens ?? log.est_tokens ?? 0} in${log.audio_duration_sec ? ` [Audio: ${log.audio_duration_sec.toFixed(1)}s]` : ""}`,
				cost: log.cost != null ? `$${log.cost.toFixed(4)}` : "$0.00",
				action: log.action || "",
				matched_words: logMatchedWords(log) || "—",
				details: promptDetailsForExport(log),
			})),
		};
	};

	const targetSearchLower = targetSearch.toLowerCase().trim();
	const targetMatchesSearch = (tgt: BrowserTargetWebsite) => {
		if (!targetSearchLower) return true;
		const statusLabel = tgt.block_site ? "blocked" : tgt.monitored ? "monitored" : "paused";
		return (
			(tgt.domain || "").toLowerCase().includes(targetSearchLower) ||
			(tgt.platform_name || "").toLowerCase().includes(targetSearchLower) ||
			statusLabel.includes(targetSearchLower)
		);
	};

	const filteredTargetGroups = useMemo(() => {
		const groups = groupTargetsByParent(scopedTargets);
		let filtered = groups;
		if (targetSearchLower) {
			filtered = groups.filter((group) => {
				const parentHit = targetMatchesSearch(group.parent);
				const childHits = group.children.filter(targetMatchesSearch);
				return parentHit || childHits.length > 0;
			});
		}
		return [...filtered].sort((ga, gb) => {
			let va: any = ga.parent[targetSortKey as keyof typeof ga.parent] ?? "";
			let vb: any = gb.parent[targetSortKey as keyof typeof gb.parent] ?? "";
			if (targetSortKey === "intercepted_count") {
				va = Number(ga.parent.intercepted_count) || 0;
				vb = Number(gb.parent.intercepted_count) || 0;
			} else {
				va = String(va).toLowerCase();
				vb = String(vb).toLowerCase();
			}
			if (va < vb) return targetSortDir === "asc" ? -1 : 1;
			if (va > vb) return targetSortDir === "asc" ? 1 : -1;
			return 0;
		});
	}, [scopedTargets, targetSearchLower, targetSortKey, targetSortDir]);

	const totalTargetParents = filteredTargetGroups.length;
	const targetCurrentPage = Math.floor(targetPageOffset / targetPageLimit) + 1;
	const targetTotalPages = Math.ceil(totalTargetParents / targetPageLimit) || 1;

	const visibleTargetRows: { tgt: BrowserTargetWebsite; isChild: boolean }[] = useMemo(() => {
		const pageGroups = filteredTargetGroups.slice(targetPageOffset, targetPageOffset + targetPageLimit);
		const rows: { tgt: BrowserTargetWebsite; isChild: boolean }[] = [];
		for (const group of pageGroups) {
			rows.push({ tgt: group.parent, isChild: false });
			const kids =
				!targetSearchLower || targetMatchesSearch(group.parent)
					? group.children
					: group.children.filter(targetMatchesSearch);
			for (const child of kids) {
				rows.push({ tgt: child, isChild: true });
			}
		}
		return rows;
	}, [filteredTargetGroups, targetPageOffset, targetPageLimit, targetSearchLower]);

	useEffect(() => {
		setTargetPageOffset(0);
	}, [targetSearch, targetPageLimit]);

	// Pagination calculations
	const currentPage = Math.floor(pageOffset / pageLimit) + 1;
	const totalPages = Math.ceil(totalLogs / pageLimit) || 1;
	const searchLogCurrentPage = Math.floor(searchLogPageOffset / searchLogPageLimit) + 1;
	const searchLogTotalPages = Math.ceil(totalSearchLogs / searchLogPageLimit) || 1;
	const agentCurrentPage = Math.floor(agentPageOffset / agentPageLimit) + 1;
	const agentTotalPages = Math.ceil(totalAgents / agentPageLimit) || 1;

	return (
		<div className={`text-foreground min-w-0 w-full max-w-full ${activeTab === "overview" ? "space-y-3" : "space-y-4"}`}>
			{/* Header View — logs, search-logs, agents, overview toolbar (not needed for Browser Settings/Policies) */}
			{activeTab !== "settings" ? (
				<div className={`flex flex-col sm:flex-row justify-end items-start sm:items-center gap-3 border-b border-border w-full ${activeTab === "overview" ? "pb-2" : "pb-5 gap-4"}`}>
					<div className="flex items-center gap-3 flex-wrap sm:flex-nowrap">
						{activeTab !== "setup" ? (
							<div className="flex items-center gap-2 bg-card border border-border px-3 py-1.5 rounded-md text-xs">
								<Switch
									checked={liveUpdatesEnabled}
									onCheckedChange={setLiveUpdatesEnabled}
									id="live-update-switch"
								/>
								<Label htmlFor="live-update-switch" className="cursor-pointer font-medium text-xs">
									Live Update
								</Label>
							</div>
						) : null}

						{activeTab !== "setup" ? (
							<ExportFormatsDropdown
								size="sm"
								className="h-8 text-xs gap-2 border-border"
								getPayload={getBrowserAiExportPayload}
								testId="browser-ai-export-trigger"
							/>
						) : null}

						{activeTab === "logs" ? (
							<div className="flex items-center gap-2">
								<div className="flex items-center gap-2 bg-card border border-border px-2.5 py-1 rounded-md">
									<Switch
										checked={sharedLogAutoDelete}
										onCheckedChange={(on) => void patchSharedLogAutoDelete(on)}
										id="prompt-log-auto-delete"
									/>
									<Label htmlFor="prompt-log-auto-delete" className="cursor-pointer font-medium text-xs whitespace-nowrap">
										Auto-delete
									</Label>
									{sharedLogAutoDelete ? (
										<Select
											value={sharedLogRetention}
											onValueChange={(v) => void patchSharedLogAutoDelete(true, v)}
										>
											<SelectTrigger className="h-7 w-[8rem] text-xs border-border bg-background">
												<SelectValue />
											</SelectTrigger>
											<SelectContent>
												<SelectItem value="1d">1 day</SelectItem>
												<SelectItem value="7d">7 days (1w)</SelectItem>
												<SelectItem value="30d">30 days (1m)</SelectItem>
												<SelectItem value="90d">90 days (3m)</SelectItem>
												<SelectItem value="180d">180 days (6m)</SelectItem>
												<SelectItem value="365d">365 days (1y)</SelectItem>
											</SelectContent>
										</Select>
									) : null}
								</div>
								<Button
									variant="outline"
									size="sm"
									onClick={() => setClearLogsDialogOpen(true)}
									className="h-8 gap-2 text-xs border-destructive/50 text-destructive hover:bg-destructive/10"
									data-testid="browser-ai-clear-logs"
								>
									<Trash2 className="h-3.5 w-3.5" />
									Clear Logs
								</Button>
								{selectedLogIds.size > 0 ? (
									<Button
										variant="outline"
										size="sm"
										onClick={() => setDeleteSelectedTarget("logs")}
										className="h-8 gap-2 text-xs border-destructive/50 text-destructive hover:bg-destructive/10"
										data-testid="browser-ai-delete-selected-logs"
									>
										<Trash2 className="h-3.5 w-3.5" />
										Delete selected ({selectedLogIds.size})
									</Button>
								) : null}
							</div>
						) : null}

						{activeTab === "search-logs" ? (
							<div className="flex items-center gap-2">
								<div className="flex items-center gap-2 bg-card border border-border px-2.5 py-1 rounded-md">
									<Switch
										checked={sharedLogAutoDelete}
										onCheckedChange={(on) => void patchSharedLogAutoDelete(on)}
										id="search-log-auto-delete"
									/>
									<Label htmlFor="search-log-auto-delete" className="cursor-pointer font-medium text-xs whitespace-nowrap">
										Auto-delete
									</Label>
									{sharedLogAutoDelete ? (
										<Select
											value={sharedLogRetention}
											onValueChange={(v) => void patchSharedLogAutoDelete(true, v)}
										>
											<SelectTrigger className="h-7 w-[8rem] text-xs border-border bg-background">
												<SelectValue />
											</SelectTrigger>
											<SelectContent>
												<SelectItem value="1d">1 day</SelectItem>
												<SelectItem value="7d">7 days (1w)</SelectItem>
												<SelectItem value="30d">30 days (1m)</SelectItem>
												<SelectItem value="90d">90 days (3m)</SelectItem>
												<SelectItem value="180d">180 days (6m)</SelectItem>
												<SelectItem value="365d">365 days (1y)</SelectItem>
											</SelectContent>
										</Select>
									) : null}
								</div>
								<Button
									variant="outline"
									size="sm"
									onClick={() => setClearSearchLogsDialogOpen(true)}
									className="h-8 gap-2 text-xs border-destructive/50 text-destructive hover:bg-destructive/10"
									data-testid="browser-ai-clear-search-logs"
								>
									<Trash2 className="h-3.5 w-3.5" />
									Clear Logs
								</Button>
								{selectedSearchLogIds.size > 0 ? (
									<Button
										variant="outline"
										size="sm"
										onClick={() => setDeleteSelectedTarget("search-logs")}
										className="h-8 gap-2 text-xs border-destructive/50 text-destructive hover:bg-destructive/10"
										data-testid="browser-ai-delete-selected-search-logs"
									>
										<Trash2 className="h-3.5 w-3.5" />
										Delete selected ({selectedSearchLogIds.size})
									</Button>
								) : null}
							</div>
						) : null}

						<Button
							variant="outline"
							size="sm"
							onClick={() => {
								refetchLogs();
								refetchSearchLogs();
								refetchRules();
								refetchTargets();
								refetchAgents();
								if (activeTab === "overview") void refetchOverviewDashboard();
							}}
							className="gap-2 border-border hover:bg-accent h-8 text-xs"
						>
							<RefreshCw className={`h-3.5 w-3.5 ${logsLoading || agentsLoading || searchLogsLoading || overviewDashboardLoading ? "animate-spin" : ""}`} />
							Refresh
						</Button>
					</div>
				</div>
			) : null}

			{(logsFailed ||
				rulesFailed ||
				targetsFailed ||
				agentsFailed ||
				searchLogsFailed ||
				overviewStatsFailed ||
				controlsFailed ||
				providersFailed ||
				setupFailed ||
				rebuildHistoryFailed ||
				telemetryAgentsFailed ||
				telemetryLogsFailed ||
				insightStatsFailed ||
				smtpFailed ||
				agentSettingsFailed) ? (
				<div className="rounded-md border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive flex items-center justify-between gap-3">
					<span>
						{getErrorMessage(
							logsError ||
								rulesError ||
								targetsError ||
								agentsError ||
								searchLogsError ||
								overviewStatsError ||
								controlsError ||
								providersError ||
								setupError ||
								rebuildHistoryError ||
								telemetryAgentsError ||
								telemetryLogsError ||
								insightStatsError ||
								smtpError ||
								agentSettingsError
						) || "Failed to load Browser AI data."}
					</span>
					<Button
						size="sm"
						variant="outline"
						onClick={() => {
							if (logsFailed) void refetchLogs();
							if (rulesFailed) void refetchRules();
							if (targetsFailed) void refetchTargets();
							if (agentsFailed) void refetchAgents();
							if (setupFailed) void refetchSetupInfo();
							if (rebuildHistoryFailed) void refetchRebuildHistory();
							if (agentSettingsFailed) void refetchAgentSettings();
							if (overviewStatsFailed) void refetchOverviewDashboard();
						}}
					>
						Retry
					</Button>
				</div>
			) : null}

			{/* Section content — nav is sidebar dropdown (Observability / Models style) */}
			<Tabs value={activeTab} onValueChange={setActiveTab} className={`w-full min-w-0 max-w-full ${activeTab === "overview" ? "space-y-2" : "space-y-6"}`}>

				{/* TAB 1: OVERVIEW */}
				<TabsContent value="overview" className="w-full mt-0 space-y-0">
					<OverviewDashboard
						data={overviewDashboard}
						loading={overviewDashboardLoading}
						window={overviewWindow}
						platform={overviewPlatform}
						platformOptions={overviewPlatformOptions}
						onWindowChange={setOverviewWindow}
						onPlatformChange={setOverviewPlatform}
					/>
				</TabsContent>

				{/* TAB 2: PROMPT LOGS */}
				<TabsContent value="logs" className="w-full min-w-0 max-w-full space-y-4">
					<Card className="bg-card border-border w-full min-w-0">
						<CardHeader className="px-4 pb-4">
							<div>
								<CardTitle className="text-lg">Prompt & Chat History</CardTitle>
								<CardDescription>Live intercepted requests passing through the proxy</CardDescription>
							</div>

							{/* Search & Filter Toolbar */}
							<div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 mt-4">
								<div className="relative">
									<Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
									<Input
										placeholder="Search prompts, domain, user or email..."
										value={searchQuery}
										onChange={(e) => {
											setSearchQuery(e.target.value);
											setPageOffset(0);
										}}
										className="pl-9 bg-background border-border"
										id="yp-prompt-log-filter"
										name="yp-prompt-log-filter"
										type="text"
										role="searchbox"
										autoComplete="new-password"
										autoCorrect="off"
										spellCheck={false}
										data-lpignore="true"
										data-1p-ignore="true"
										data-bwignore="true"
										data-form-type="other"
									/>
								</div>
								<Select
									value={selectedPlatform}
									onValueChange={(val) => {
										setSelectedPlatform(val);
										setPageOffset(0);
									}}
								>
									<SelectTrigger className="bg-background border-border">
										<SelectValue placeholder="All Platforms" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="all">All Platforms</SelectItem>
										{availablePlatformOptions.map((opt) => (
											<SelectItem key={opt.value} value={opt.value}>
												{opt.label}
											</SelectItem>
										))}
									</SelectContent>
								</Select>
								<Select
									value={selectedAction}
									onValueChange={(val) => {
										setSelectedAction(val);
										setPageOffset(0);
									}}
								>
									<SelectTrigger className="bg-background border-border">
										<SelectValue placeholder="All Status" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="all">All Status</SelectItem>
										<SelectItem value="Allowed">Allowed</SelectItem>
										<SelectItem value="Redacted">Redacted</SelectItem>
										<SelectItem value="Warned">Warned</SelectItem>
										<SelectItem value="Held">Held</SelectItem>
										<SelectItem value="Blocked">Blocked (DLP / rules)</SelectItem>
										<SelectItem value="SiteBlocked">Site Blocked (full website)</SelectItem>
										<SelectItem value="Verification Failed">Verification Failed</SelectItem>
										<SelectItem value="Bot Answered">Bot Answered</SelectItem>
									</SelectContent>
								</Select>
								<LogColumnsMenu
									columns={PROMPT_LOG_COLUMNS}
									visible={promptLogCols.visible}
									onToggle={promptLogCols.toggle}
									onUpdate={promptLogCols.update}
									testId="prompt-log-columns-trigger"
								/>
							</div>
						</CardHeader>

						<CardContent className="px-4">
							<div className="rounded-md border border-border overflow-x-auto">
								<Table className="table-fixed w-full" style={{ minWidth: 120 + promptLogCols.minWidth }}>
									<TableHeader>
										<TableRow className="border-border hover:bg-transparent">
											<TableHead className="w-[40px]">
												<Checkbox
													aria-label="Select all prompt logs on this page"
													checked={sortedLogs.length > 0 && sortedLogs.every((l) => selectedLogIds.has(l.id))}
													onCheckedChange={(on) =>
														setSelectedLogIds(on === true ? new Set(sortedLogs.map((l) => l.id)) : new Set())
													}
												/>
											</TableHead>
											{promptLogCols.show("date") && <TableHead className="w-[100px]"><SortHeader label="Date" sortKey="timestamp" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											{promptLogCols.show("time") && <TableHead className="w-[100px]"><SortHeader label="Time" sortKey="timestamp" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											{promptLogCols.show("host") && <TableHead className="w-[110px]"><SortHeader label="Desktop Name" sortKey="agent_hostname" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											{promptLogCols.show("user") && <TableHead className="w-[150px]"><SortHeader label="User" sortKey="agent_user" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											{promptLogCols.show("email") && <TableHead className="w-[200px]"><SortHeader label="Email" sortKey="user_email" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											{promptLogCols.show("monitor") && <TableHead className="w-[90px]">Monitor</TableHead>}
											{promptLogCols.show("platform") && <TableHead className="w-[100px]"><SortHeader label="Platform" sortKey="platform" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											{promptLogCols.show("prompt") && <TableHead className="w-[auto]"><SortHeader label="User Prompt" sortKey="user_prompt_preview" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											{promptLogCols.show("tokens") && <TableHead className="w-[110px] text-right"><SortHeader label="Tokens" sortKey="tokens" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} className="justify-end" /></TableHead>}
											{promptLogCols.show("cost") && <TableHead className="w-[80px] text-right"><SortHeader label="Cost" sortKey="cost" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} className="justify-end" /></TableHead>}
											{promptLogCols.show("action") && <TableHead className="w-[120px]"><SortHeader label="Action" sortKey="action" currentKey={logSortKey} currentDir={logSortDir} onSort={toggleLogSort} /></TableHead>}
											<TableHead className="w-[80px] min-w-[80px] text-right">Details</TableHead>
										</TableRow>
									</TableHeader>
									<TableBody>
										{sortedLogs.map((log) => (
											<TableRow
												key={log.id}
												onClick={() => setSelectedLog(log)}
												className="min-h-12 cursor-pointer border-border hover:bg-accent/50 transition-colors"
											>
												<TableCell className="py-0" onClick={(e) => e.stopPropagation()}>
													<Checkbox
														aria-label="Select prompt log"
														checked={selectedLogIds.has(log.id)}
														onCheckedChange={(on) => toggleId(setSelectedLogIds, log.id, on === true)}
													/>
												</TableCell>
												{promptLogCols.show("date") && (
													<TableCell className="max-w-0 py-0">
														<div className="truncate font-mono text-xs text-muted-foreground" title={formatLogDate(log.timestamp)}>
															{formatLogDate(log.timestamp)}
														</div>
													</TableCell>
												)}
												{promptLogCols.show("time") && (
													<TableCell className="max-w-0 py-0">
														<div className="truncate font-mono text-xs text-muted-foreground" title={formatLogTime(log.timestamp)}>
															{formatLogTime(log.timestamp)}
														</div>
													</TableCell>
												)}
												{promptLogCols.show("host") && (
													<TableCell className="max-w-0 py-0">
														<div className="truncate text-xs text-muted-foreground" title={log.agent_hostname || log.agent_id || ""}>
															{log.agent_hostname || log.agent_id || "— "}
														</div>
													</TableCell>
												)}
												{promptLogCols.show("user") && (
													<TableCell className="max-w-0 py-0">
														<div className="truncate text-xs text-muted-foreground" title={log.agent_user || ""}>
															{log.agent_user || "—"}
														</div>
													</TableCell>
												)}
												{promptLogCols.show("email") && (
													<TableCell className="max-w-0 py-0">
														<div className="truncate font-mono text-xs text-muted-foreground" title={log.user_email || ""}>
															{log.user_email || "—"}
														</div>
													</TableCell>
												)}
												{promptLogCols.show("monitor") && (
													<TableCell className="max-w-0 py-0">
														<Badge
															variant="outline"
															className={
																logMonitorLabel(log) === "App"
																	? "text-[10px] border-violet-500/40 bg-violet-500/10 text-violet-300"
																	: "text-[10px] border-sky-500/40 bg-sky-500/10 text-sky-300"
															}
														>
															{logMonitorLabel(log)}
														</Badge>
													</TableCell>
												)}
												{promptLogCols.show("platform") && (
													<TableCell className="max-w-0 py-0">
														<div className="min-w-0 truncate">{getPlatformBadge(log.platform)}</div>
													</TableCell>
												)}
												{promptLogCols.show("prompt") && (
													<TableCell className="max-w-0 py-0">
														<LogPromptPreviewCell log={log} />
													</TableCell>
												)}
												{promptLogCols.show("tokens") && (
													<TableCell className="py-0 text-right text-xs font-mono">
														<div className="flex flex-col items-end leading-tight">
															<span className="font-semibold text-foreground">
																{log.prompt_tokens ?? log.est_tokens ?? log.total_tokens ?? 0}
															</span>
															<span className="text-[10px] text-muted-foreground whitespace-nowrap">
																{log.prompt_tokens ?? log.est_tokens ?? 0} in
															</span>
															{log.audio_duration_sec && log.audio_duration_sec > 0 ? (
																<span className="text-[10px] text-amber-500 font-medium">
																	🎙️ {log.audio_duration_sec.toFixed(1)}s
																</span>
															) : null}
														</div>
													</TableCell>
												)}
												{promptLogCols.show("cost") && (
													<TableCell className="py-0 text-right text-xs font-mono">
														<span className={log.cost && log.cost > 0 ? "text-emerald-500 font-medium" : "text-muted-foreground"}>
															{log.cost != null ? (log.cost === 0 ? "$0.00" : (log.cost < 0.0001 ? `$${log.cost.toFixed(6)}` : `$${log.cost.toFixed(4)}`)) : "$0.00"}
														</span>
													</TableCell>
												)}
												{promptLogCols.show("action") && <TableCell className="py-0">{logActionBadge(log)}</TableCell>}
												<TableCell className="py-0 text-right">
													<div className="inline-flex flex-nowrap items-center justify-end gap-0.5 whitespace-nowrap">
														{logHasStoredAttachment(log) ? (
															<Button
																variant="ghost"
																size="sm"
																onClick={(e) => openPdfViewer(log, e)}
																className="h-8 px-2 text-xs text-sky-400 hover:text-sky-300"
																title="View file"
															>
																View
															</Button>
														) : (
														<Button
															variant="ghost"
															size="icon"
															onClick={(e) => {
																e.stopPropagation();
																setSelectedLog(log);
															}}
															className="h-8 w-8 text-muted-foreground hover:text-foreground"
															title="Prompt details"
														>
															<Eye className="h-4 w-4" />
														</Button>
														)}
													</div>
												</TableCell>
											</TableRow>
										))}
										{logsLoading && logs.length === 0 ? (
											<TableRow>
												<TableCell colSpan={2 + promptLogCols.visible.size} className="text-center py-8 text-muted-foreground">
													<div className="flex items-center justify-center gap-2">
														<RefreshCw className="h-4 w-4 animate-spin text-primary" />
														<span>Loading prompt logs...</span>
													</div>
												</TableCell>
											</TableRow>
										) : logs.length === 0 ? (
											<TableRow>
												<TableCell colSpan={2 + promptLogCols.visible.size} className="text-center py-8 text-muted-foreground">
													No prompt logs match your filter criteria.
												</TableCell>
											</TableRow>
										) : null}
									</TableBody>
								</Table>
							</div>

							{/* Standard Pagination Controls */}
							<DataTablePagination
								offset={pageOffset}
								limit={pageLimit}
								totalCount={totalLogs}
								onOffsetChange={setPageOffset}
								onLimitChange={(newLimit) => {
									setPageLimit(newLimit);
									setPageOffset(0);
								}}
								itemLabel="entries"
								perPageLabel="Rows per page"
								dataTestId="browser-ai-logs-pagination"
							/>
						</CardContent>
					</Card>
				</TabsContent>

				{/* TAB: SEARCH LOGS */}
				<TabsContent value="search-logs" className="w-full min-w-0 max-w-full space-y-4">
					{/* KPI Summary Cards */}
					<div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription className="flex items-center gap-1.5">
									<Search className="h-3.5 w-3.5 text-muted-foreground" /> Total Searches Monitored
								</CardDescription>
								<CardTitle className="text-3xl font-bold">{totalSearchLogs}</CardTitle>
							</CardHeader>
							<CardContent>
								<p className="text-xs text-muted-foreground">Google, Bing, DDG, Yahoo — Chrome / Edge / Firefox / Brave / Safari</p>
							</CardContent>
						</Card>

						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription className="flex items-center gap-1.5">
									<EyeOff className="h-3.5 w-3.5 text-purple-400" /> Incognito &amp; InPrivate
								</CardDescription>
								<CardTitle className="text-3xl font-bold text-purple-400">{incognitoSearchCount}</CardTitle>
							</CardHeader>
							<CardContent>
								<p className="text-xs text-muted-foreground">Private browsing sessions inspected</p>
							</CardContent>
						</Card>

						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription className="flex items-center gap-1.5">
									<FileText className="h-3.5 w-3.5 text-emerald-400" /> Search Queries Logged
								</CardDescription>
								<CardTitle className="text-3xl font-bold text-emerald-400">{queriesSearchCount}</CardTitle>
							</CardHeader>
							<CardContent>
								<p className="text-xs text-muted-foreground">Direct keyword prompts and search intent</p>
							</CardContent>
						</Card>

						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription className="flex items-center gap-1.5">
									<ExternalLink className="h-3.5 w-3.5 text-blue-400" /> Result Links Clicked
								</CardDescription>
								<CardTitle className="text-3xl font-bold text-blue-400">{clicksSearchCount}</CardTitle>
							</CardHeader>
							<CardContent>
								<p className="text-xs text-muted-foreground">Destination URLs navigated from search</p>
							</CardContent>
						</Card>
					</div>

					{/* Main Search Logs Card */}
					<Card className="bg-card border-border">
						<CardHeader className="pb-4 px-4">
							<div>
								<CardTitle className="text-lg flex items-center gap-2">
									<Search className="h-5 w-5 text-emerald-400" />
									Search Engine Activity &amp; Privacy Audit
								</CardTitle>
								<CardDescription>
									Search queries and clicked links from Guard browsers (Chrome, Edge, Firefox, Brave, Opera, Safari), including Incognito/InPrivate.
								</CardDescription>
							</div>

							{/* Search & Filter Toolbar */}
							<div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 mt-4">
								<div className="relative">
									<Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
									<Input
										placeholder="Filter query, URL, host, user, email..."
										value={searchLogQuery}
										onChange={(e) => {
											setSearchLogQuery(e.target.value);
											setSearchLogPageOffset(0);
										}}
										className="pl-9 bg-background border-border text-xs"
										id="yp-search-log-filter"
										name="yp-search-log-filter"
										type="text"
										role="searchbox"
										autoComplete="new-password"
										autoCorrect="off"
										spellCheck={false}
										data-lpignore="true"
										data-1p-ignore="true"
										data-bwignore="true"
										data-form-type="other"
									/>
								</div>
								<Select
									value={searchEngineFilter}
									onValueChange={(v) => {
										setSearchEngineFilter(v);
										setSearchLogPageOffset(0);
									}}
								>
									<SelectTrigger className="bg-background border-border text-xs">
										<SelectValue placeholder="All Engines" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="all">All Engines</SelectItem>
										<SelectItem value="google">Google</SelectItem>
										<SelectItem value="bing">Bing</SelectItem>
										<SelectItem value="safari">Safari / Apple</SelectItem>
										<SelectItem value="duck">DuckDuckGo</SelectItem>
										<SelectItem value="brave">Brave</SelectItem>
										<SelectItem value="yahoo">Yahoo</SelectItem>
									</SelectContent>
								</Select>
								<Select
									value={searchBrowserFilter}
									onValueChange={(v) => {
										setSearchBrowserFilter(v);
										setSearchLogPageOffset(0);
									}}
								>
									<SelectTrigger className="bg-background border-border text-xs">
										<SelectValue placeholder="All Browsers" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="all">All Browsers</SelectItem>
										<SelectItem value="chrome">Chrome</SelectItem>
										<SelectItem value="edge">Edge</SelectItem>
										<SelectItem value="safari">Safari</SelectItem>
										<SelectItem value="firefox">Firefox</SelectItem>
										<SelectItem value="brave">Brave</SelectItem>
										<SelectItem value="opera">Opera</SelectItem>
										<SelectItem value="opera mini">Opera Mini</SelectItem>
										<SelectItem value="vivaldi">Vivaldi</SelectItem>
									</SelectContent>
								</Select>
								<Select
									value={searchIncognitoFilter}
									onValueChange={(v) => {
										setSearchIncognitoFilter(v);
										setSearchLogPageOffset(0);
									}}
								>
									<SelectTrigger className="bg-background border-border text-xs">
										<SelectValue placeholder="All Privacy Modes" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="all">All Modes</SelectItem>
										<SelectItem value="true">Incognito / InPrivate Only</SelectItem>
										<SelectItem value="false">Normal Browsing Only</SelectItem>
									</SelectContent>
								</Select>
								<LogColumnsMenu
									columns={SEARCH_LOG_COLUMNS}
									visible={searchLogCols.visible}
									onToggle={searchLogCols.toggle}
									onUpdate={searchLogCols.update}
									testId="search-log-columns-trigger"
								/>
							</div>
						</CardHeader>

						<CardContent className="px-4">
							<div className="rounded-md border border-border overflow-x-auto">
								<Table className="w-full" style={{ minWidth: 40 + searchLogCols.minWidth }}>
									<TableHeader>
										<TableRow className="border-border hover:bg-transparent">
											<TableHead className="w-[40px]">
												<Checkbox
													aria-label="Select all search logs on this page"
													checked={sortedSearchLogs.length > 0 && sortedSearchLogs.every((l) => selectedSearchLogIds.has(l.id))}
													onCheckedChange={(on) =>
														setSelectedSearchLogIds(on === true ? new Set(sortedSearchLogs.map((l) => l.id)) : new Set())
													}
												/>
											</TableHead>
											{searchLogCols.show("date") && <TableHead className="w-[100px]"><SortHeader label="Date" sortKey="timestamp" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("time") && <TableHead className="w-[100px]"><SortHeader label="Time" sortKey="timestamp" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("host") && <TableHead className="w-[140px]"><SortHeader label="Desktop Name" sortKey="agent_hostname" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("user") && <TableHead className="w-[150px]"><SortHeader label="User" sortKey="agent_user" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("email") && <TableHead className="w-[200px]"><SortHeader label="Email" sortKey="user_email" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("engine") && <TableHead className="w-[130px]"><SortHeader label="Search Engine" sortKey="engine" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("browser") && <TableHead className="w-[90px]"><SortHeader label="Browser" sortKey="browser" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("query") && <TableHead className="w-[auto]"><SortHeader label="Search Query / Prompt" sortKey="query" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
											{searchLogCols.show("clicked") && <TableHead className="w-[200px]">Clicked Result Link</TableHead>}
											{searchLogCols.show("risk") && <TableHead className="w-[140px]"><SortHeader label="Threat Risk" sortKey="risk_score" currentKey={searchSortKey} currentDir={searchSortDir} onSort={toggleSearchSort} /></TableHead>}
										</TableRow>
									</TableHeader>
									<TableBody>
										{searchLogsLoading && searchLogs.length === 0 ? (
											<TableRow>
												<TableCell colSpan={1 + searchLogCols.visible.size} className="h-32 text-center text-muted-foreground">
													<div className="flex flex-col items-center justify-center gap-2">
														<RefreshCw className="h-5 w-5 animate-spin text-primary" />
														<p>Loading search events...</p>
													</div>
												</TableCell>
											</TableRow>
										) : searchLogs.length === 0 ? (
											<TableRow>
												<TableCell colSpan={1 + searchLogCols.visible.size} className="h-32 text-center text-muted-foreground">
													<div className="flex flex-col items-center justify-center gap-2">
														<Search className="h-6 w-6 text-muted-foreground/50" />
														<p>No search events logged yet.</p>
													</div>
												</TableCell>
											</TableRow>
										) : (
											sortedSearchLogs.map((log) => {
												const e = log.engine.toLowerCase();
												return (
													<TableRow
														key={log.id}
														className="border-border hover:bg-muted/30 cursor-pointer"
														onClick={() => setSelectedSearchLog(log)}
													>
														<TableCell className="py-0" onClick={(e) => e.stopPropagation()}>
															<Checkbox
																aria-label="Select search log"
																checked={selectedSearchLogIds.has(log.id)}
																onCheckedChange={(on) => toggleId(setSelectedSearchLogIds, log.id, on === true)}
															/>
														</TableCell>
														{searchLogCols.show("date") && (
															<TableCell className="font-mono text-xs whitespace-nowrap text-muted-foreground">
																{formatLogDate(log.timestamp)}
															</TableCell>
														)}
														{searchLogCols.show("time") && (
															<TableCell className="font-mono text-xs whitespace-nowrap text-muted-foreground">
																{formatLogTime(log.timestamp)}
															</TableCell>
														)}
														{searchLogCols.show("host") && (
															<TableCell className="font-mono text-xs">
																<span className="font-medium text-foreground">{log.agent_hostname || "—"}</span>
																{log.client_ip && log.client_ip !== log.agent_hostname && (
																	<div className="text-[10px] text-muted-foreground">{log.client_ip}</div>
																)}
															</TableCell>
														)}
														{searchLogCols.show("user") && (
															<TableCell className="max-w-[180px]">
																<div className="truncate text-xs text-muted-foreground" title={log.agent_user || ""}>
																	{log.agent_user || "—"}
																</div>
															</TableCell>
														)}
														{searchLogCols.show("email") && (
															<TableCell className="max-w-[220px]">
																<div className="truncate font-mono text-xs text-muted-foreground" title={log.user_email || ""}>
																	{log.user_email || "—"}
																</div>
															</TableCell>
														)}
														{searchLogCols.show("engine") && (
															<TableCell>
																{e.includes("google") ? (
																	<Badge className="bg-blue-950/80 text-blue-300 border-blue-800/80 gap-1 font-medium text-xs">
																		<Globe className="h-3 w-3 text-blue-400" /> Google
																	</Badge>
																) : e.includes("bing") ? (
																	<Badge className="bg-cyan-950/80 text-cyan-300 border-cyan-800/80 gap-1 font-medium text-xs">
																		<Compass className="h-3 w-3 text-cyan-400" /> Bing
																	</Badge>
																) : e.includes("safari") || e.includes("apple") ? (
																	<Badge className="bg-sky-950/80 text-sky-300 border-sky-800/80 gap-1 font-medium text-xs">
																		<Compass className="h-3 w-3 text-sky-400" /> Safari
																	</Badge>
																) : e.includes("duck") ? (
																	<Badge className="bg-amber-950/80 text-amber-300 border-amber-800/80 gap-1 font-medium text-xs">
																		<Globe className="h-3 w-3 text-amber-400" /> DuckDuckGo
																	</Badge>
																) : e.includes("brave") ? (
																	<Badge className="bg-orange-950/80 text-orange-300 border-orange-800/80 gap-1 font-medium text-xs">
																		<Globe className="h-3 w-3 text-orange-400" /> Brave
																	</Badge>
																) : (
																	<Badge className="bg-purple-950/80 text-purple-300 border-purple-800/80 gap-1 font-medium text-xs">
																		<Globe className="h-3 w-3 text-purple-400" /> Yahoo
																	</Badge>
																)}
															</TableCell>
														)}
														{searchLogCols.show("browser") && (
															<TableCell>
																<Badge
																	variant="outline"
																	className={`text-xs ${
																		(() => {
																			const b = (log.browser || "").toLowerCase();
																			if (b.includes("safari")) return "bg-pink-950/80 text-pink-300 border-pink-800/80";
																			if (b.includes("brave")) return "bg-orange-950/80 text-orange-300 border-orange-800/80";
																			if (b.includes("chrome")) return "bg-emerald-950/80 text-emerald-300 border-emerald-800/80";
																			if (b.includes("edge")) return "bg-teal-950/80 text-teal-300 border-teal-800/80";
																			if (b.includes("firefox")) return "bg-red-950/80 text-red-300 border-red-800/80";
																			if (b.includes("opera")) return "bg-rose-950/80 text-rose-300 border-rose-800/80";
																			return "bg-black/20";
																		})()
																	}`}
																>
																	{log.browser}
																</Badge>
															</TableCell>
														)}
														{searchLogCols.show("query") && (
															<TableCell>
																{log.query ? (
																	<div className="flex items-start gap-1.5 font-medium text-xs text-foreground max-w-[360px]">
																		<Search className="h-3.5 w-3.5 text-muted-foreground shrink-0 mt-0.5" />
																		<span className="break-words line-clamp-2">{log.query}</span>
																	</div>
																) : (
																	<span className="text-xs italic text-muted-foreground flex items-center gap-1">
																		<ExternalLink className="h-3 w-3" /> [Result Click Navigation]
																	</span>
																)}
															</TableCell>
														)}
														{searchLogCols.show("clicked") && (
															<TableCell>
																{log.clicked_url ? (
																	<a
																		href={log.clicked_url}
																		target="_blank"
																		rel="noopener noreferrer"
																		className="inline-flex items-center gap-1 text-xs text-blue-400 hover:text-blue-300 hover:underline max-w-[200px] truncate"
																		title={log.clicked_url}
																		onClick={(e) => e.stopPropagation()}
																	>
																		<ExternalLink className="h-3 w-3 shrink-0" />
																		<span className="truncate">{log.clicked_title || log.clicked_url}</span>
																	</a>
																) : (
																	<span className="text-xs text-muted-foreground">—</span>
																)}
															</TableCell>
														)}
														{searchLogCols.show("risk") && (
															<TableCell>
																<div className="space-y-0.5">
																	{log.predictive_risk === "CRITICAL" ? (
																		<Badge className="bg-red-950/80 text-red-400 border-red-800/80 text-[10px] font-semibold">
																			CRITICAL ({log.risk_score}%)
																		</Badge>
																	) : log.predictive_risk === "HIGH" ? (
																		<Badge className="bg-amber-950/80 text-amber-400 border-amber-800/80 text-[10px] font-semibold">
																			HIGH ({log.risk_score}%)
																		</Badge>
																	) : log.predictive_risk === "MEDIUM" ? (
																		<Badge className="bg-yellow-950/80 text-yellow-400 border-yellow-800/80 text-[10px] font-semibold">
																			MEDIUM ({log.risk_score}%)
																		</Badge>
																	) : (
																		<Badge variant="outline" className="text-muted-foreground text-[10px]">
																			LOW ({log.risk_score}%)
																		</Badge>
																	)}
																	<div className="text-[10px] text-muted-foreground">{log.risk_category || "General"}</div>
																</div>
															</TableCell>
														)}
													</TableRow>
												);
											})
										)}
									</TableBody>
								</Table>
							</div>

							{/* Search Logs pagination */}
							<DataTablePagination
								offset={searchLogPageOffset}
								limit={searchLogPageLimit}
								totalCount={totalSearchLogs}
								onOffsetChange={setSearchLogPageOffset}
								onLimitChange={(newLimit) => {
									setSearchLogPageLimit(newLimit);
									setSearchLogPageOffset(0);
								}}
								itemLabel="entries"
								perPageLabel="Rows per page"
								dataTestId="browser-ai-search-logs-pagination"
							/>
						</CardContent>
					</Card>
				</TabsContent>

				{/* TAB 3: GUARD RULES */}
				<TabsContent value="rules" className="w-full min-w-0 max-w-full space-y-4">
					<div className="flex min-h-[70vh] w-full min-w-0 max-w-full items-stretch gap-2">
						<BrowserAiScopeSidebar selection={governanceScope} onSelectionChange={setGovernanceScope} />
						<div className="min-w-0 flex-1 space-y-4">
					<div
						className={`rounded-md border px-3 py-2 text-xs ${
							governanceScope.scopeType === "common"
								? "border-border bg-muted/40 text-muted-foreground"
								: scopeNeedsEntityPick(governanceScope)
									? "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
									: "border-primary/30 bg-primary/5 text-foreground"
						}`}
					>
						<span className="font-semibold">Scope: </span>
						{scopeActiveLabel(governanceScope)}
						{governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope) ? (
							<span className="text-muted-foreground">
								{" "}
								— Common defaults shown; enable/disable/edit saves here only (Common unchanged)
							</span>
						) : null}
					</div>
					<Card className="bg-card border-border w-full min-w-0">
						<CardHeader className="px-4">
							<div className="flex flex-col lg:flex-row justify-between items-start lg:items-center gap-4 w-full">
								<div className="min-w-0 flex-1">
									<CardTitle className="text-lg">DLP Guard Rules ({scopedRules.length} in scope)</CardTitle>
									<CardDescription>
										Only rules you create here apply on monitored Target Websites. Toggle Active to pause a rule without deleting it.
									</CardDescription>
								</div>
								<div className="flex shrink-0 flex-wrap lg:flex-nowrap items-center gap-2">
									<div className="flex items-center gap-1.5 bg-background border border-border px-2 py-1 rounded-md text-xs">
										<span className="text-muted-foreground">Sort:</span>
										<Select
											value={`${ruleSortKey}-${ruleSortDir}`}
											onValueChange={(val) => {
												const [key, dir] = val.split("-");
												setRuleSortKey(key);
												setRuleSortDir(dir as "asc" | "desc");
											}}
										>
											<SelectTrigger className="h-7 w-[140px] text-xs border-0 bg-transparent focus:ring-0 p-0">
												<SelectValue />
											</SelectTrigger>
											<SelectContent>
												<SelectItem value="name-asc">Name (A-Z)</SelectItem>
												<SelectItem value="name-desc">Name (Z-A)</SelectItem>
												<SelectItem value="severity-desc">Severity (High-Low)</SelectItem>
												<SelectItem value="severity-asc">Severity (Low-High)</SelectItem>
												<SelectItem value="active-desc">Active first</SelectItem>
												<SelectItem value="active-asc">Disabled first</SelectItem>
											</SelectContent>
										</Select>
									</div>
									<Button
										type="button"
										variant="outline"
										size="sm"
										onClick={downloadGuardRulesTemplate}
										className="h-9 gap-1.5 text-xs text-muted-foreground hover:text-foreground"
										title="Download Excel spreadsheet template for rules"
									>
										<Download className="h-4 w-4" /> Download Template
									</Button>
									<Button
										type="button"
										variant="outline"
										size="sm"
										onClick={() => setRuleImportDialogOpen(true)}
										className="h-9 gap-1.5 text-xs border-emerald-500/30 text-emerald-400 hover:text-emerald-300 hover:bg-emerald-500/10"
										title="Import Guard Rules from Excel (.xlsx, .xls) or CSV"
									>
										<FileSpreadsheet className="h-4 w-4 text-emerald-400" /> Import Rules
									</Button>
									<Dialog open={ruleDialogOpen} onOpenChange={setRuleDialogOpen}>
									<DialogTrigger asChild>
										<Button size="sm" className="h-9 gap-1.5 text-xs">
											<Plus className="h-4 w-4" /> Add Rule
										</Button>
									</DialogTrigger>
									<DialogContent className="bg-card border-border text-foreground w-[calc(100%-2rem)] sm:max-w-xl max-h-[88vh] flex flex-col p-0 overflow-hidden">
										<DialogHeader className="p-5 pb-3 shrink-0 border-b border-border/60">
											<DialogTitle className="flex items-center gap-2 text-base">
												<Shield className="h-5 w-5 text-primary" />
												Create Guard Rule
											</DialogTitle>
											<DialogDescription className="text-xs">
												Save one regex. A model can write that pattern from a short description. Paste a prompt below the pattern to see BLOCK, REDACT, or WARN before you save.
											</DialogDescription>
										</DialogHeader>

										{ruleError && <div className="mx-5 mt-3 p-3 bg-red-950/60 border border-red-800 text-red-400 rounded-md text-xs">{ruleError}</div>}

										<div className="flex-1 overflow-y-auto overflow-x-hidden px-5 py-4 space-y-4 min-w-0 no-scrollbar">
											<div className="space-y-1.5">
												<Label>Rule Name</Label>
												<Input
													placeholder="Rule name"
													value={newRuleName}
													onChange={(e) => setNewRuleName(e.target.value)}
												/>
											</div>

											<div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
												<div className="space-y-1.5 min-w-0">
													<Label>Severity</Label>
													<Select value={newRuleSeverity} onValueChange={(v: any) => setNewRuleSeverity(v)}>
														<SelectTrigger className="w-full">
															<SelectValue />
														</SelectTrigger>
														<SelectContent>
															<SelectItem value="CRITICAL">CRITICAL</SelectItem>
															<SelectItem value="HIGH">HIGH</SelectItem>
															<SelectItem value="MEDIUM">MEDIUM</SelectItem>
														</SelectContent>
													</Select>
												</div>
												<div className="space-y-1.5 min-w-0">
													<Label>Action</Label>
													<Select value={newRuleAction} onValueChange={(v: any) => setNewRuleAction(v)}>
														<SelectTrigger className="w-full">
															<SelectValue />
														</SelectTrigger>
														<SelectContent>
															<SelectItem value="BLOCK">BLOCK</SelectItem>
															<SelectItem value="REDACT">REDACT</SelectItem>
															<SelectItem value="WARN">WARN</SelectItem>
														</SelectContent>
													</Select>
													<p className="text-[11px] text-muted-foreground break-words">
														{guardRuleActionHint(newRuleAction)}
													</p>
												</div>
											</div>

											<div className="space-y-3 rounded-lg border border-border bg-muted/10 p-3">
												<Label className="text-xs font-semibold">Describe the rule (optional)</Label>
												<Textarea
													placeholder="Example: block post codes and 6-digit PINs"
													value={newRuleBotPrompt}
													onChange={(e) => setNewRuleBotPrompt(e.target.value)}
													rows={2}
													className="text-xs"
												/>

												{/* 2 Regex Generation Options with individual Enable/Disable switches */}
												<div className="space-y-2.5 pt-1">
													{/* OPTION 1: Cloud API Key */}
													<div className={`rounded-lg border p-3 transition-all ${
														newRuleRegexEngine === "api_key"
															? "border-primary/50 bg-background shadow-xs"
															: "border-border/60 bg-muted/20 opacity-75"
													}`}>
														<div className="flex items-center justify-between">
															<div className="flex items-center gap-2">
																<div className="p-1.5 rounded-md bg-primary/10 text-primary">
																	<KeyRound className="h-3.5 w-3.5" />
																</div>
																<div>
																	<span className="text-xs font-semibold text-foreground">Option 1: Cloud Provider (API Key)</span>
																	<p className="text-[11px] text-muted-foreground">
																		Use external cloud model providers with configured API keys
																	</p>
																</div>
															</div>
															<div className="flex items-center gap-2">
																<span className="text-[11px] font-medium text-muted-foreground">
																	{newRuleRegexEngine === "api_key" ? "Enabled" : "Disabled"}
																</span>
																<Switch
																	checked={newRuleRegexEngine === "api_key"}
																	onCheckedChange={(val) => {
																		if (val) {
																			setNewRuleRegexEngine("api_key");
																			if (!newRuleBotProvider || newRuleBotProvider.toLowerCase() === "ollama") {
																				const firstCloud = cloudProviderOptions[0]?.value || "";
																				setNewRuleBotProvider(firstCloud);
																				setNewRuleBotModel("");
																			}
																		} else {
																			// Always allow turning Cloud Provider off (do not lock ON when Ollama is unavailable).
																			setNewRuleRegexEngine("ollama");
																			if (controls.enable_ollama_inspection) {
																				setNewRuleBotProvider("ollama");
																				setNewRuleBotModel(ollamaStatus?.text_model || "llama3.1:latest");
																			} else {
																				setNewRuleBotProvider("");
																				setNewRuleBotModel("");
																			}
																		}
																	}}
																	aria-label="Toggle Cloud API Key regex engine"
																/>
															</div>
														</div>

														{newRuleRegexEngine === "api_key" && (
															<div className="space-y-2 mt-3 pt-2.5 border-t border-border/50">
																<div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
																	<Select
																		value={newRuleBotProvider}
																		onValueChange={(v) => {
																			setNewRuleBotProvider(v);
																			setNewRuleBotModel("");
																		}}
																	>
																		<SelectTrigger className="h-8 text-xs">
																			<SelectValue placeholder="Select Cloud Provider" />
																		</SelectTrigger>
																		<SelectContent>
																			{cloudProviderOptions.length === 0 ? (
																				<SelectItem value="__none" disabled>
																					No providers with API keys configured
																				</SelectItem>
																			) : (
																				cloudProviderOptions.map((opt) => (
																					<SelectItem key={opt.value} value={opt.value}>
																						{opt.label}
																					</SelectItem>
																				))
																			)}
																		</SelectContent>
																	</Select>
																	<GuardBotOutsourceModelPicker
																		provider={newRuleBotProvider}
																		value={newRuleBotModel}
																		onChange={setNewRuleBotModel}
																	/>
																</div>
																{cloudProviderOptions.length === 0 && (
																	<p className="text-[11px] text-amber-500">
																		No cloud API keys found. Add keys under Model Providers or enable <strong>Local Ollama (.env)</strong> below.
																	</p>
																)}
															</div>
														)}
													</div>

													{/* OPTION 2: Local Ollama AI (.env) */}
													<div className={`rounded-lg border p-3 transition-all ${
														newRuleRegexEngine === "ollama" && controls.enable_ollama_inspection
															? "border-primary/50 bg-background shadow-xs"
															: "border-border/60 bg-muted/20 opacity-75"
													}`}>
														<div className="flex items-center justify-between">
															<div className="flex items-center gap-2">
																<div className="p-1.5 rounded-md bg-blue-500/10 text-blue-500">
																	<Server className="h-3.5 w-3.5" />
																</div>
																<div>
																	<div className="flex items-center gap-1.5">
																		<span className="text-xs font-semibold text-foreground">Option 2: Local Ollama Model (.env)</span>
																		{!controls.enable_ollama_inspection ? (
																			<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-amber-500/50 text-amber-500 bg-amber-500/10">
																				Disabled in Browser Settings
																			</Badge>
																		) : ollamaStatus?.online ? (
																			<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-emerald-500/50 text-emerald-500 bg-emerald-500/10">
																				Online
																			</Badge>
																		) : (
																			<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-muted text-muted-foreground">
																				Offline
																			</Badge>
																		)}
																	</div>
																	<p className="text-[11px] text-muted-foreground">
																		Use private Llama 3.1 server from .env — Zero external API keys needed
																	</p>
																</div>
															</div>
															<div className="flex items-center gap-2">
																<span className="text-[11px] font-medium text-muted-foreground">
																	{newRuleRegexEngine === "ollama" && controls.enable_ollama_inspection ? "Enabled" : "Disabled"}
																</span>
																<Switch
																	checked={newRuleRegexEngine === "ollama" && !!controls.enable_ollama_inspection}
																	disabled={!controls.enable_ollama_inspection}
																	onCheckedChange={(val) => {
																		if (val) {
																			setNewRuleRegexEngine("ollama");
																			setNewRuleBotProvider("ollama");
																			setNewRuleBotModel(ollamaStatus?.text_model || "llama3.1:latest");
																		} else {
																			setNewRuleRegexEngine("api_key");
																		}
																	}}
																	aria-label="Toggle Local Ollama AI regex engine"
																/>
															</div>
														</div>

														{newRuleRegexEngine === "ollama" && controls.enable_ollama_inspection && (
															<div className="space-y-2 mt-3 pt-2.5 border-t border-border/50 text-xs">
																<div className="flex items-center justify-between text-[11px]">
																	<span className="text-muted-foreground">Server Endpoint:</span>
																	<span className="font-mono text-foreground font-medium">{ollamaStatus?.base_url || "Not configured"}</span>
																</div>
																<div className="flex items-center justify-between text-[11px]">
																	<span className="text-muted-foreground">Llama Text Model:</span>
																	<span className="font-mono text-primary font-medium">{ollamaStatus?.text_model || "llama3.1:latest"}</span>
																</div>
															</div>
														)}
														{!controls.enable_ollama_inspection && (
															<p className="text-[11px] text-amber-500 mt-2">
																To use this option, turn on <strong>Local Ollama AI Deep Inspection</strong> switch in <em>Browser Settings</em>.
															</p>
														)}
													</div>
												</div>

												<Button
													type="button"
													variant="outline"
													size="sm"
													disabled={generatingRegex || (newRuleRegexEngine === "ollama" && !controls.enable_ollama_inspection)}
													onClick={() => void generatePatternIntoNewRule()}
												>
													<Sparkles className="h-3.5 w-3.5 mr-1 text-primary" />
													{generatingRegex ? "Writing regex…" : "Write regex from this description"}
												</Button>
												{newRuleGenerateError ? <p className="text-[11px] text-red-400">{newRuleGenerateError}</p> : null}
												<p className="text-[11px] text-muted-foreground">
													The model only fills the regex below. The saved rule is that regex. Live traffic is not sent to the model.
												</p>
											</div>

											<div className="space-y-1.5">
												<Label>Regex Pattern</Label>
												<Input
													placeholder="Enter the regex you want to match"
													value={newRulePattern}
													onChange={(e) => setNewRulePattern(e.target.value)}
												/>
												<p className="text-[11px] text-muted-foreground">
													One RE2 regex per rule. Only this pattern is enforced.
												</p>
												<RegexLiveTestPanel pattern={newRulePattern} action={newRuleAction} />
											</div>

											<div className="space-y-1.5">
												<Label>Description</Label>
												<Textarea placeholder="Rule context and usage..." value={newRuleDescription} onChange={(e) => setNewRuleDescription(e.target.value)} />
											</div>
											<div className="space-y-1.5">
												<Label>{guardRuleNoticeCopy(newRuleAction).label}</Label>
												<Textarea
													placeholder={guardRuleNoticeCopy(newRuleAction).placeholder}
													value={newRuleWarningMessage}
													onChange={(e) => setNewRuleWarningMessage(e.target.value)}
													rows={3}
												/>
												<p className="text-xs text-muted-foreground break-words">
													{guardRuleNoticeCopy(newRuleAction).hint}
												</p>
											</div>
										</div>
										<DialogFooter className="p-4 px-5 shrink-0 border-t border-border/60 bg-card">
											<Button variant="outline" onClick={() => setRuleDialogOpen(false)}>
												Cancel
											</Button>
											<Button onClick={handleCreateRule}>Create Guard Rule</Button>
										</DialogFooter>
									</DialogContent>
								</Dialog>
								</div>
							</div>

							<div className="relative mt-3">
								<Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
								<Input placeholder="Search guard rules..." value={ruleSearch} onChange={(e) => setRuleSearch(e.target.value)} className="pl-9 bg-background border-border" />
							</div>
						</CardHeader>
						<CardContent className="px-4">
							<div className="space-y-3">
								{pagedRules.map((rule) => (
									<div
										key={rule.id}
										className="rounded-xl border border-border bg-background/40 p-4 hover:border-primary/30 transition-colors"
									>
										<div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
											<div className="min-w-0 flex-1 space-y-2">
												<div className="flex flex-wrap items-center gap-2">
													<h4 className="text-sm font-semibold text-foreground">{rule.name}</h4>
													{rowIsInheritedCommon(rule, governanceScope) ? (
														<Badge variant="outline" className="text-[9px] px-1.5 py-0 font-medium text-muted-foreground">
															Common
														</Badge>
													) : ruleOverridesCommon(rule) ? (
														<Badge variant="outline" className="text-[9px] px-1.5 py-0 font-medium border-amber-500/40 text-amber-600 dark:text-amber-400">
															Overridden
														</Badge>
													) : null}
													<Badge className="bg-cyan-950/90 text-cyan-300 border-cyan-700 gap-1 text-[11px] font-semibold">
														<Zap className="h-3 w-3 text-cyan-400" /> REGEX RULE
													</Badge>
													<Badge
														className={
															rule.severity === "CRITICAL"
																? "bg-red-950/80 text-red-400 border-red-800"
																: rule.severity === "HIGH"
																	? "bg-amber-950/80 text-amber-400 border-amber-800"
																	: "bg-blue-950/80 text-blue-300 border-blue-800"
														}
													>
														{rule.severity}
													</Badge>
													{rule.action === "BLOCK" ? (
														<Badge className="bg-red-950/80 text-red-400 border-red-700 gap-1 text-[11px]">
															<AlertTriangle className="h-3 w-3" /> BLOCK
														</Badge>
													) : rule.action === "WARN" ? (
														<Badge className="bg-yellow-950/80 text-yellow-300 border-yellow-700 gap-1 text-[11px]">
															<AlertCircle className="h-3 w-3" /> WARN
														</Badge>
													) : (
														<Badge className="bg-amber-950/80 text-amber-300 border-amber-700 gap-1 text-[11px]">
															<AlertCircle className="h-3 w-3" /> REDACT
														</Badge>
													)}
												</div>

												<p className="text-xs text-muted-foreground leading-relaxed break-words">
													{rule.description || "No description provided."}
												</p>

												{rule.warning_message ? (
													<div className="rounded-md border border-amber-300/70 bg-amber-50 px-3 py-2 dark:border-amber-800/40 dark:bg-amber-950/20">
														<p className="text-[10px] uppercase tracking-wide text-amber-800 mb-1 dark:text-amber-300/80">
															{guardRuleNoticeCopy(
																rule.action === "BLOCK" ? "BLOCK" : rule.action === "WARN" ? "WARN" : "REDACT",
															).listLabel}
														</p>
														<p className="text-xs text-amber-950 whitespace-pre-wrap break-words dark:text-amber-100">
															{rule.warning_message}
														</p>
													</div>
												) : null}

												<div className="rounded-md border border-border bg-muted/30 px-3 py-2">
													<p className="text-[10px] uppercase tracking-wide text-muted-foreground mb-1">Regex Pattern</p>
													<code className="block text-xs font-mono text-emerald-800 whitespace-pre-wrap break-all dark:text-emerald-400">
														{rule.pattern || "(empty — save a regex pattern)"}
													</code>
												</div>
											</div>

											<div className="flex items-center justify-between gap-3 lg:flex-col lg:items-end lg:justify-start shrink-0 border-t border-border pt-3 lg:border-t-0 lg:pt-0 lg:pl-4">
												<div className="flex items-center gap-2">
													<span className={`text-xs font-medium ${rule.active ? "text-emerald-700 dark:text-emerald-400" : "text-muted-foreground"}`}>
														{rule.active ? "Active" : "Disabled"}
													</span>
													<Switch
														checked={rule.active}
														onCheckedChange={(val) => void handleToggleRuleActive(rule, val)}
													/>
												</div>
												<div className="flex items-center gap-1">
													<Button
														variant="ghost"
														size="icon"
														onClick={() => {
															setEditRule(rule);
															setEditRuleName(rule.name);
															setEditRuleType("regex");
															setEditRuleBotProvider(
																cloudProviderOptions[0]?.value || "",
															);
															setEditRuleBotModel("");
															setEditRuleBotPrompt("");
															setEditRuleSeverity(rule.severity);
															setEditRuleAction(
																rule.action === "BLOCK" ? "BLOCK" : rule.action === "WARN" ? "WARN" : "REDACT",
															);
															setEditRulePattern(rule.pattern || "");
															setEditRuleDescription(rule.description || "");
															setEditRuleWarningMessage(rule.warning_message || "");
															setEditRuleGenerateError("");
															setEditRuleRegexEngine(
																controls.enable_ollama_inspection ? "ollama" : "api_key",
															);
															setEditRuleDialogOpen(true);
														}}
														className="h-8 w-8 text-muted-foreground hover:text-foreground"
														title="Edit Guard Rule"
													>
														<Pencil className="h-4 w-4" />
													</Button>
													{ruleOverridesCommon(rule) ? (
														<Button
															variant="ghost"
															size="icon"
															onClick={() => handleConfirmDeleteRule(rule)}
															className="h-8 w-8 text-muted-foreground hover:text-foreground"
															title="Reset to Common"
														>
															<RotateCcw className="h-4 w-4" />
														</Button>
													) : !rowIsInheritedCommon(rule, governanceScope) ? (
														<Button
															variant="ghost"
															size="icon"
															onClick={() => handleConfirmDeleteRule(rule)}
															className="h-8 w-8 text-muted-foreground hover:text-destructive"
															title="Delete Guard Rule"
														>
															<Trash2 className="h-4 w-4" />
														</Button>
													) : null}
												</div>
											</div>
										</div>
									</div>
								))}

								{rulesLoading && filteredRules.length === 0 ? (
									<div className="rounded-xl border border-dashed border-border py-12 text-center text-sm text-muted-foreground flex flex-col items-center justify-center gap-2">
										<RefreshCw className="h-5 w-5 animate-spin text-primary" />
										<span>Loading Guard rules...</span>
									</div>
								) : filteredRules.length === 0 ? (
									<div className="rounded-xl border border-dashed border-border py-12 text-center text-sm text-muted-foreground">
										No guard rules found matching your search.
									</div>
								) : null}

								{filteredRules.length > 0 && (
									<DataTablePagination
										offset={rulesPageOffset}
										limit={rulesPageLimit}
										totalCount={filteredRules.length}
										onOffsetChange={setRulesPageOffset}
										onLimitChange={(newLimit) => {
											setRulesPageLimit(newLimit);
											setRulesPageOffset(0);
										}}
										pageSizeOptions={[10, 25, 50]}
										itemLabel="rules"
										perPageLabel="Rows per page"
										dataTestId="browser-ai-rules-pagination"
									/>
								)}
							</div>
						</CardContent>
					</Card>

					<GuardRuleImportDialog
						open={ruleImportDialogOpen}
						onOpenChange={setRuleImportDialogOpen}
						onImportSuccess={refetchRules}
						scopeType={scopePayloadFromSelection(governanceScope).scope_type}
						scopeId={scopePayloadFromSelection(governanceScope).scope_id}
						scopeLabel={scopePayloadFromSelection(governanceScope).scope_label}
					/>
						</div>
					</div>
				</TabsContent>

				{/* TAB: BROWSER SETTINGS (Upload Policy, Clipboard, Drag-and-Drop & Download Data Governance) */}
				<TabsContent value="settings" className="w-full space-y-6">
					<div className="flex min-h-[70vh] w-full min-w-0 max-w-full items-stretch gap-2">
						<BrowserAiScopeSidebar selection={governanceScope} onSelectionChange={setGovernanceScope} />
						<div className="min-w-0 flex-1 space-y-6">
					<div
						className={`rounded-md border px-3 py-2 text-xs ${
							governanceScope.scopeType === "common"
								? "border-border bg-muted/40 text-muted-foreground"
								: scopeNeedsEntityPick(governanceScope)
									? "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
									: "border-primary/30 bg-primary/5 text-foreground"
						}`}
					>
						<span className="font-semibold">Scope: </span>
						{scopeActiveLabel(governanceScope)}
						{governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope) ? (
							<span className="text-muted-foreground">
								{" "}
								— follows Common; only the settings you change here are overridden (Common unchanged)
							</span>
						) : null}
						{governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope) ? (
							(() => {
								const overridden = String(controls.overridden_fields || "")
									.split(",")
									.map((f) => f.trim())
									.filter(Boolean);
								if (overridden.length === 0) {
									return (
										<div className="mt-1.5 text-muted-foreground">No overrides — every setting follows Common.</div>
									);
								}
								return (
									<div className="mt-2 flex flex-wrap items-center gap-1.5">
										<span className="text-muted-foreground">Overridden here:</span>
										{overridden.map((f) => (
											<button
												key={f}
												type="button"
												disabled={resettingControls}
												onClick={() => resetControlFields([f])}
												className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 px-2 py-0.5 text-[10px] text-amber-700 hover:bg-amber-500/10 disabled:opacity-50 dark:text-amber-300"
												title="Reset this setting to Common"
											>
												{f.replace(/_/g, " ")}
												<RotateCcw className="size-3" />
											</button>
										))}
										<Button
											variant="outline"
											size="sm"
											className="ml-auto h-7 px-2 text-xs"
											disabled={resettingControls}
											onClick={() => resetControlFields()}
										>
											<RotateCcw className="size-3" />
											Reset all to Common
										</Button>
									</div>
								);
							})()
						) : null}
					</div>
					{/* Corporate AI Workspace & Domain Authorization Card */}

					<CorporateAIWorkspaceCard controls={controls} targets={scopedTargets} patchControl={patchControl} />


					{/* Individual Data Loss Prevention Policies */}
					<div className="space-y-4">
						{/* POLICY 1: File Upload & Download Policy */}
						<Card className="border border-border bg-card overflow-hidden">
							<div
								className="flex items-center justify-between p-4 cursor-pointer select-none hover:bg-muted/30 transition-colors"
								onClick={() => togglePolicyExpanded("upload")}
							>
								<div className="flex items-center gap-3.5 min-w-0">
									<div className="p-2.5 rounded-lg border border-border bg-muted/40 text-muted-foreground">
										<ArrowUpDown className="h-5 w-5" />
									</div>
									<div>
										<div className="flex items-center gap-2 flex-wrap">
											<p className="text-sm font-semibold">1. File Upload &amp; Download Policy</p>
											{(controls.block_upload || controls.block_file_extension) && controls.block_download ? (
												<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">Upload &amp; Download Active</Badge>
											) : controls.block_upload ? (
												<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">Upload Block Active</Badge>
											) : controls.block_file_extension ? (
												<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-blue-500/50 text-blue-600 dark:text-blue-400 bg-blue-500/10">
													{controls.file_extension_mode === "allow_listed" ? "Upload Allowlist Active" : "Upload Blocklist Active"}
												</Badge>
											) : controls.block_download ? (
												<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">Download Block Active</Badge>
											) : (
												<Badge variant="outline" className="text-[10px] text-muted-foreground">Disabled</Badge>
											)}
										</div>
										<p className="text-xs text-muted-foreground mt-0.5">
											Block file attachments, filter file extensions, and restrict file downloads or page exports on AI platforms.
										</p>
									</div>
								</div>
								<div className="flex items-center gap-3 shrink-0" onClick={(e) => e.stopPropagation()}>
									<Switch
										checked={!!(controls.block_upload || controls.block_file_extension || controls.block_download)}
										onCheckedChange={(val) => {
											if (val) {
												setExpandedPolicies((p) => ({ ...p, upload: true }));
												void patchControlWithErrorToast({ block_upload: true, block_file_extension: false, block_download: true }, "Could not enable file transfer policy");
											} else {
												void patchControlWithErrorToast({ block_upload: false, block_file_extension: false, block_download: false }, "Could not disable file transfer policy");
											}
										}}
										aria-label="Toggle file upload and download policy"
									/>
									<button
										type="button"
										onClick={() => togglePolicyExpanded("upload")}
										className="p-1 rounded-md text-muted-foreground hover:text-foreground transition-transform"
									>
										<ChevronDown className={`h-4 w-4 transition-transform duration-200 ${expandedPolicies.upload ? "rotate-180" : ""}`} />
									</button>
								</div>
							</div>

							{expandedPolicies.upload && (
								<div className="p-4 pt-0 border-t border-border/60 space-y-4 mt-2">
									{/* Upload Mode Selector */}
									<div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pt-3">
										<div className="space-y-0.5">
											<Label className="text-xs font-semibold">Upload Restriction Mode</Label>
											<p className="text-[11px] text-muted-foreground">
												Choose whether to block all file uploads entirely or filter by specific file extensions.
											</p>
										</div>
										<div className="flex items-center gap-1.5 bg-muted/30 border border-border p-1 rounded-lg text-xs shrink-0">
											<Button
												type="button"
												size="sm"
												variant={controls.block_upload ? "default" : "ghost"}
												className="h-6 text-[11px] px-2.5 py-0"
												onClick={() => void patchControlWithErrorToast({ block_upload: true, block_file_extension: false }, "Could not switch to Block All Files")}
											>
												Block All Files
											</Button>
											<Button
												type="button"
												size="sm"
												variant={controls.block_file_extension ? "default" : "ghost"}
												className="h-6 text-[11px] px-2.5 py-0"
												onClick={() => void patchControlWithErrorToast({ block_file_extension: true, block_upload: false }, "Could not switch to Filter by File Type")}
											>
												Filter by File Type
											</Button>
										</div>
									</div>

									{/* MODE 1: Block All Files */}
									{controls.block_upload && (
										<div className="rounded-lg border border-border/70 bg-muted/15 p-4 space-y-3.5">
											<div className="space-y-1.5">
												<div className="flex items-center justify-between">
													<Label className="text-xs font-semibold">Upload Warning Message</Label>
													{!uploadWarningEditing && (controls.upload_warning || "").trim() ? (
														<Button
															type="button"
															size="sm"
															variant="ghost"
															className="h-6 text-xs text-muted-foreground hover:text-foreground"
															onClick={() => {
																setUploadWarningError("");
																setUploadWarningDraft(controls.upload_warning || "");
																setUploadWarningEditing(true);
															}}
														>
															<Pencil className="h-3 w-3 mr-1" />
															Edit
														</Button>
													) : null}
												</div>
												{uploadWarningEditing || !(controls.upload_warning || "").trim() ? (
													<div className="space-y-2">
														<Input
															placeholder="e.g. File uploads are blocked by corporate policy."
											value={uploadWarningDraft}
											onChange={(e) => setUploadWarningDraft(e.target.value)}
											className="text-xs font-sans"
											onKeyDown={(e) => {
												if (e.key === "Enter") {
													e.preventDefault();
													void saveUploadWarning();
												}
											}}
										/>
										<div className="flex items-center justify-between gap-2">
											<p className="text-[11px] text-muted-foreground">
												Message shown when file upload is blocked.
											</p>
											<div className="flex items-center gap-2">
												{uploadWarningEditing && (controls.upload_warning || "").trim() ? (
													<Button
														type="button"
														size="sm"
														variant="ghost"
														className="h-7 text-xs"
														onClick={() => {
															setUploadWarningError("");
															setUploadWarningDraft(controls.upload_warning || "");
															setUploadWarningEditing(false);
														}}
													>
														Cancel
													</Button>
												) : null}
												<Button
												type="button"
												size="sm"
												variant="outline"
												className="h-7 text-xs"
												disabled={uploadWarningSaving}
												onClick={saveUploadWarning}
											>
												<Save className="h-3 w-3 mr-1" />
												{uploadWarningSaving ? "Saving..." : "Save"}
											</Button>
										</div>
										{uploadWarningError ? (
											<p className="text-[11px] text-red-500">{uploadWarningError}</p>
										) : null}
									</div>
								</div>
							) : (
								<div className="rounded-md border border-border bg-muted/30 px-3 py-2">
									<p className="text-xs text-foreground whitespace-pre-wrap break-words font-mono">
										{(controls.upload_warning || "").trim()}
									</p>
								</div>
							)}
						</div>

						<PolicyTargetWebsitesSelector
							policyName="File Upload"
							value={controls.upload_target_websites || "none"}
							targets={scopedTargets}
							onChange={(val) => patchControlWithErrorToast({ upload_target_websites: val }, "Could not save upload target websites")}
						/>
					</div>
				)}

				{/* MODE 2: Filter by File Type / Extension */}
				{controls.block_file_extension && (
					<div className="rounded-lg border border-border/70 bg-muted/15 p-4 space-y-3.5">
						{/* Enforcement Mode Switcher */}
						<div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-2 border-b border-border/40">
							<div className="space-y-0.5">
								<div className="flex items-center gap-1.5">
									<Label className="text-xs font-semibold">Enforcement Mode</Label>
									{controls.file_extension_mode === "allow_listed" ? (
										<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-blue-500/40 text-blue-500 bg-blue-500/10">Allowlist</Badge>
									) : (
										<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-amber-500/40 text-amber-500 bg-amber-500/10">Blocklist</Badge>
									)}
								</div>
								<p className="text-[11px] text-muted-foreground">
									Choose whether to block or allow selected file extensions.
								</p>
							</div>
							<div className="flex items-center gap-2 bg-muted/30 border border-border p-1 rounded-lg text-xs shrink-0">
								<Button
									type="button"
									size="sm"
									variant={controls.file_extension_mode !== "allow_listed" ? "default" : "ghost"}
									className="h-6 text-[11px] px-2.5 py-0"
									onClick={() => void patchControlWithErrorToast({ file_extension_mode: "block_listed" }, "Could not save extension mode")}
								>
									Block Selected
								</Button>
								<Button
									type="button"
									size="sm"
									variant={controls.file_extension_mode === "allow_listed" ? "default" : "ghost"}
									className="h-6 text-[11px] px-2.5 py-0"
									onClick={() => void patchControlWithErrorToast({ file_extension_mode: "allow_listed" }, "Could not save extension mode")}
								>
									Allow Selected
								</Button>
							</div>
						</div>

						{/* File Extension Warning Banner */}
						<div className="space-y-1.5">
							<div className="flex items-center justify-between">
								<Label className="text-xs font-semibold">Extension Warning Message</Label>
								{!fileExtensionMsgEditing && (controls.file_extension_block_message || "").trim() ? (
									<Button
										type="button"
										size="sm"
										variant="ghost"
										className="h-6 text-xs text-muted-foreground hover:text-foreground"
										onClick={() => {
											setFileExtensionMsgDraft(controls.file_extension_block_message || "");
											setFileExtensionMsgEditing(true);
										}}
									>
										<Pencil className="h-3 w-3 mr-1" />
										Edit
									</Button>
								) : null}
							</div>
							{fileExtensionMsgEditing || !(controls.file_extension_block_message || "").trim() ? (
								<div className="space-y-2">
									<Input
										placeholder="e.g. Uploading this file type is restricted."
										value={fileExtensionMsgDraft}
										onChange={(e) => setFileExtensionMsgDraft(e.target.value)}
										className="text-xs font-sans"
										onKeyDown={(e) => {
											if (e.key === "Enter") {
												e.preventDefault();
												void saveFileExtensionMsg();
											}
										}}
									/>
									<div className="flex items-center justify-between gap-2">
										<p className="text-[11px] text-muted-foreground">
											Message shown when a restricted file format is blocked.
										</p>
										<div className="flex items-center gap-2">
											{fileExtensionMsgEditing && (controls.file_extension_block_message || "").trim() ? (
												<Button
													type="button"
												size="sm"
												variant="ghost"
												className="h-7 text-xs"
												onClick={() => {
													setFileExtensionMsgDraft(controls.file_extension_block_message || "");
													setFileExtensionMsgEditing(false);
												}}
											>
												Cancel
											</Button>
										) : null}
										<Button
											type="button"
											size="sm"
											variant="outline"
											className="h-7 text-xs"
											onClick={saveFileExtensionMsg}
										>
											<Save className="h-3 w-3 mr-1" />
											Save
										</Button>
									</div>
								</div>
							</div>
						) : (
							<div className="rounded-md border border-border bg-muted/30 px-3 py-2">
								<p className="text-xs text-foreground whitespace-pre-wrap break-words font-mono">
									{(controls.file_extension_block_message || "").trim()}
								</p>
							</div>
						)}
					</div>

					{/* Quick Select Buttons & Custom Adder */}
					<div className="space-y-3 bg-muted/20 border border-border/60 rounded-lg p-3.5">
						<p className="text-[11px] font-medium text-muted-foreground">
							Quick Presets:
						</p>
						<div className="flex flex-wrap gap-1.5">
							{[
								{ cat: "Docs", exts: ["pdf", "docx", "xlsx", "pptx", "csv", "txt"] },
								{ cat: "Code", exts: ["py", "js", "ts", "sh", "sql", "json"] },
								{ cat: "Exec/Archive", exts: ["exe", "msi", "zip", "tar", "gz"] },
								{ cat: "Media", exts: ["png", "jpg", "jpeg", "webp"] },
							].map((group) => (
								<div key={group.cat} className="flex items-center gap-1 border-r border-border/50 pr-2 mr-1">
									<span className="text-[10px] text-muted-foreground font-semibold mr-0.5">{group.cat}:</span>
									{group.exts.map((ext) => {
										const isSelected = controls.file_extension_mode === "allow_listed"
											? configuredAllowedExts.includes(ext)
											: configuredRestrictedExts.includes(ext);
										return (
											<Badge
												key={ext}
												variant={isSelected ? "default" : "outline"}
												className={`cursor-pointer text-[10px] px-2 py-0.5 transition-all select-none ${
													isSelected
														? (controls.file_extension_mode === "allow_listed" ? "bg-blue-600 text-white" : "bg-destructive text-destructive-foreground")
														: "hover:bg-muted text-muted-foreground"
												}`}
												onClick={() => handleToggleFileExtension(ext)}
											>
												.{ext}
											</Badge>
										);
									})}
								</div>
							))}
						</div>

						{/* Custom extension adder */}
						<div className="flex items-center gap-2 pt-2 border-t border-border/40">
							<Input
								placeholder="Add extension (e.g. env, pem)..."
								value={customFileExtensionInput}
								onChange={(e) => setCustomFileExtensionInput(e.target.value)}
								className="h-7 text-xs font-mono max-w-[240px]"
								onKeyDown={(e) => {
									if (e.key === "Enter") {
										e.preventDefault();
										void handleAddCustomFileExtension();
									}
								}}
							/>
							<Button
								type="button"
								size="sm"
								variant="outline"
								className="h-7 text-xs"
								onClick={handleAddCustomFileExtension}
							>
								+ Add
							</Button>
						</div>

						{/* Active configured extensions pills */}
						{((controls.file_extension_mode === "allow_listed" ? configuredAllowedExts : configuredRestrictedExts).length > 0) && (
							<div className="flex items-center gap-1.5 flex-wrap pt-2">
								<span className="text-[11px] text-muted-foreground">
									{controls.file_extension_mode === "allow_listed" ? "Allowed:" : "Blocked:"}
								</span>
								{(controls.file_extension_mode === "allow_listed" ? configuredAllowedExts : configuredRestrictedExts).map((ext) => (
									<Badge
										key={ext}
										variant="secondary"
										className="text-[11px] font-mono px-2 py-0.5 gap-1 inline-flex items-center"
									>
										.{ext}
										<button
											type="button"
											onClick={() => handleToggleFileExtension(ext)}
											className="text-muted-foreground hover:text-foreground text-[10px] ml-0.5"
										>
											✕
										</button>
									</Badge>
								))}
							</div>
						)}
					</div>

					{/* Target Websites */}
					<PolicyTargetWebsitesSelector
						policyName="File Extension"
						value={controls.file_extension_target_websites || "none"}
						targets={scopedTargets}
						onChange={(val) => patchControlWithErrorToast({ file_extension_target_websites: val }, "Could not save file extension target websites")}
					/>
				</div>
			)}

			{/* Divider between Upload and Download */}
			<div className="border-t border-border/60 my-4" />

			{/* PART B: File Download & Export Restrictions */}
			<div className="space-y-4">
				<div className="flex items-center justify-between pb-2 border-b border-border/40">
					<div className="flex items-center gap-2.5">
						<div className="p-1.5 rounded-md border border-border bg-muted/40 text-muted-foreground">
							<HardDriveDownload className="h-4 w-4" />
						</div>
						<div>
							<p className="text-xs font-semibold">File Download &amp; Export Policy</p>
							<p className="text-[11px] text-muted-foreground">Block page export actions and browser-managed downloads on AI platforms.</p>
						</div>
					</div>
					<Switch
						checked={!!controls.block_download}
						onCheckedChange={(val) => handleToggleDownloadGovernance(val)}
						aria-label="Toggle download blocking"
					/>
				</div>

				{controls.block_download && (
					<div className="rounded-lg border border-border/70 bg-muted/15 p-4 space-y-3.5">
						<div className="space-y-1.5">
							<div className="flex items-center justify-between">
								<Label className="text-xs font-semibold">Download &amp; Export Warning Message</Label>
								{downloadMsgEditing || !(controls.download_block_message || "").trim() ? null : (
									<Button
										type="button"
										size="sm"
										variant="ghost"
										className="h-6 text-xs text-muted-foreground hover:text-foreground"
										onClick={() => {
											setDownloadMsgDraft(controls.download_block_message || "");
											setDownloadMsgEditing(true);
										}}
									>
										<Pencil className="h-3 w-3 mr-1" />
										Edit
									</Button>
								)}
							</div>
							{downloadMsgEditing || !(controls.download_block_message || "").trim() ? (
								<div className="space-y-2">
									<Input
										placeholder="e.g. File downloads and exports are blocked by corporate policy."
										value={downloadMsgDraft}
										onChange={(e) => setDownloadMsgDraft(e.target.value)}
										className="text-xs font-sans"
										onKeyDown={(e) => {
											if (e.key === "Enter") {
												e.preventDefault();
												void saveDownloadMsg();
											}
										}}
									/>
									<div className="flex items-center justify-between gap-2">
										<p className="text-[11px] text-muted-foreground">
											Message shown when file download or export is blocked.
										</p>
										<div className="flex items-center gap-2">
											{downloadMsgEditing && (controls.download_block_message || "").trim() ? (
												<Button
													type="button"
													size="sm"
													variant="ghost"
													className="h-7 text-xs"
													onClick={() => {
														setDownloadMsgDraft(controls.download_block_message || "");
														setDownloadMsgEditing(false);
													}}
												>
													Cancel
												</Button>
											) : null}
											<Button
												type="button"
												size="sm"
												variant="outline"
												className="h-7 text-xs"
												onClick={saveDownloadMsg}
											>
												<Save className="h-3 w-3 mr-1" />
												Save
											</Button>
										</div>
									</div>
								</div>
							) : (
								<div className="rounded-md border border-border bg-muted/30 px-3 py-2">
									<p className="text-xs text-foreground whitespace-pre-wrap break-words font-mono">
										{(controls.download_block_message || "").trim()}
									</p>
								</div>
							)}
						</div>

						<PolicyTargetWebsitesSelector
							policyName="Download"
							value={controls.download_target_websites || "none"}
							targets={scopedTargets}
							onChange={(val) => patchControlWithErrorToast({ download_target_websites: val }, "Could not save download target websites")}
						/>
					</div>
				)}
			</div>
		</div>
	)}
</Card>

{/* POLICY 3: Drag-and-Drop Ingestion Blocking */}
<Card className="border border-border bg-card overflow-hidden">
	<div
		className="flex items-center justify-between p-4 cursor-pointer select-none hover:bg-muted/30 transition-colors"
		onClick={() => togglePolicyExpanded("drag_drop")}
	>
		<div className="flex items-center gap-3.5 min-w-0">
			<div className="p-2.5 rounded-lg border border-border bg-muted/40 text-muted-foreground">
				<FileSpreadsheet className="h-5 w-5" />
			</div>
			<div>
				<div className="flex items-center gap-2">
					<p className="text-sm font-semibold">2. Drag &amp; Drop Blocking</p>
					{controls.block_drag_drop ? (
						<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">Active</Badge>
					) : (
						<Badge variant="outline" className="text-[10px] text-muted-foreground">Disabled</Badge>
					)}
				</div>
				<p className="text-xs text-muted-foreground mt-0.5">
					Block dragging and dropping files or text into AI tools.
				</p>
			</div>
		</div>
		<div className="flex items-center gap-3 shrink-0" onClick={(e) => e.stopPropagation()}>
			<Switch
				checked={!!controls.block_drag_drop}
				onCheckedChange={(val) => {
					if (val) setExpandedPolicies((p) => ({ ...p, drag_drop: true }));
					handleToggleDragDropGovernance(val);
				}}
				aria-label="Toggle Drag-and-Drop Blocking"
			/>
			<button
				type="button"
				onClick={() => togglePolicyExpanded("drag_drop")}
				className="p-1 rounded-md text-muted-foreground hover:text-foreground transition-transform"
			>
				<ChevronDown className={`h-4 w-4 transition-transform duration-200 ${expandedPolicies.drag_drop ? "rotate-180" : ""}`} />
			</button>
		</div>
	</div>

	{expandedPolicies.drag_drop && (
		<div className="p-4 pt-3 border-t border-border/60 space-y-3">
			<div className="space-y-1.5">
				<div className="flex items-center justify-between">
					<p className="text-xs font-semibold text-foreground">Warning Message</p>
					{dragDropMsgEditing || !(controls.drag_drop_block_message || "").trim() ? null : (
						<Button
							type="button"
							size="sm"
							variant="ghost"
							className="h-6 text-xs text-muted-foreground hover:text-foreground"
							onClick={() => {
								setDragDropMsgDraft(controls.drag_drop_block_message || "");
								setDragDropMsgEditing(true);
							}}
						>
							Edit
						</Button>
					)}
				</div>
				{dragDropMsgEditing || !(controls.drag_drop_block_message || "").trim() ? (
					<div className="space-y-2">
						<Input
							placeholder="e.g. File drag and drop is restricted by corporate policy."
							value={dragDropMsgDraft}
							onChange={(e) => setDragDropMsgDraft(e.target.value)}
							className="text-xs font-sans"
							onKeyDown={(e) => {
								if (e.key === "Enter") {
									e.preventDefault();
									void saveDragDropMsg();
								}
							}}
						/>
						<div className="flex items-center justify-between gap-2">
							<p className="text-[11px] text-muted-foreground">
								Message shown when drag and drop is blocked.
							</p>
							<div className="flex items-center gap-2">
								{dragDropMsgEditing && (controls.drag_drop_block_message || "").trim() ? (
									<Button
										type="button"
										size="sm"
										variant="ghost"
										className="h-7 text-xs"
										onClick={() => {
											setDragDropMsgDraft(controls.drag_drop_block_message || "");
											setDragDropMsgEditing(false);
										}}
									>
										Cancel
									</Button>
								) : null}
								<Button
									type="button"
									size="sm"
									variant="outline"
									className="h-7 text-xs"
									onClick={saveDragDropMsg}
								>
									<Save className="h-3 w-3 mr-1" />
									Save
								</Button>
							</div>
						</div>
					</div>
				) : (
					<div className="rounded-md border border-border bg-muted/30 px-3 py-2">
						<p className="text-xs text-foreground whitespace-pre-wrap break-words font-mono">
							{(controls.drag_drop_block_message || "").trim()}
						</p>
					</div>
				)}
			</div>

			<PolicyTargetWebsitesSelector
				policyName="Drag & Drop"
				value={controls.drag_drop_target_websites || "none"}
				targets={scopedTargets}
				onChange={(val) => patchControlWithErrorToast({ drag_drop_target_websites: val }, "Could not save target websites")}
			/>
		</div>
	)}
</Card>

{/* POLICY 4: Clipboard Restriction (Copy & Paste) */}
<Card className="border border-border bg-card overflow-hidden">
	<div
		className="flex items-center justify-between p-4 cursor-pointer select-none hover:bg-muted/30 transition-colors"
		onClick={() => togglePolicyExpanded("clipboard")}
	>
		<div className="flex items-center gap-3.5 min-w-0">
			<div className="p-2.5 rounded-lg border border-border bg-muted/40 text-muted-foreground">
				<Copy className="h-5 w-5" />
			</div>
			<div>
				<div className="flex items-center gap-2">
					<p className="text-sm font-semibold">3. Clipboard Restriction (Copy &amp; Paste)</p>
					{controls.block_clipboard ? (
						<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">Active</Badge>
					) : (
						<Badge variant="outline" className="text-[10px] text-muted-foreground">Disabled</Badge>
					)}
				</div>
				<p className="text-xs text-muted-foreground mt-0.5">
					Block unauthorized clipboard copying and pasting on monitored AI tools (restricts both copying from AI outputs and pasting into AI inputs).
				</p>
			</div>
		</div>
		<div className="flex items-center gap-3 shrink-0" onClick={(e) => e.stopPropagation()}>
			<Switch
				checked={!!controls.block_clipboard}
				onCheckedChange={(val) => {
					if (val) setExpandedPolicies((p) => ({ ...p, clipboard: true }));
					handleToggleClipboardGovernance(val);
				}}
				aria-label="Toggle Copy-Paste Blocking"
			/>
			<button
				type="button"
				onClick={() => togglePolicyExpanded("clipboard")}
				className="p-1 rounded-md text-muted-foreground hover:text-foreground transition-transform"
			>
				<ChevronDown className={`h-4 w-4 transition-transform duration-200 ${expandedPolicies.clipboard ? "rotate-180" : ""}`} />
			</button>
		</div>
	</div>

	{expandedPolicies.clipboard && (
		<div className="p-4 pt-3 border-t border-border/60 space-y-3">
			<div className="space-y-1.5">
				<div className="flex items-center justify-between">
					<p className="text-xs font-semibold text-foreground">Warning Message</p>
					{clipboardMsgEditing || !(controls.clipboard_block_message || "").trim() ? null : (
						<Button
							type="button"
							size="sm"
							variant="ghost"
							className="h-6 text-xs text-muted-foreground hover:text-foreground"
							onClick={() => {
								setClipboardMsgDraft(controls.clipboard_block_message || "");
								setClipboardMsgEditing(true);
							}}
						>
							Edit
						</Button>
					)}
				</div>
				{clipboardMsgEditing || !(controls.clipboard_block_message || "").trim() ? (
					<div className="space-y-2">
						<Input
							placeholder="e.g. Clipboard copy-paste is restricted by corporate policy."
							value={clipboardMsgDraft}
							onChange={(e) => setClipboardMsgDraft(e.target.value)}
							className="text-xs font-sans"
							onKeyDown={(e) => {
								if (e.key === "Enter") {
									e.preventDefault();
									void saveClipboardMsg();
								}
							}}
						/>
						<div className="flex items-center justify-between gap-2">
							<p className="text-[11px] text-muted-foreground">
								Message shown when copy or paste is blocked.
							</p>
							<div className="flex items-center gap-2">
								{clipboardMsgEditing && (controls.clipboard_block_message || "").trim() ? (
									<Button
										type="button"
										size="sm"
										variant="ghost"
										className="h-7 text-xs"
										onClick={() => {
											setClipboardMsgDraft(controls.clipboard_block_message || "");
											setClipboardMsgEditing(false);
										}}
									>
										Cancel
									</Button>
								) : null}
								<Button
									type="button"
									size="sm"
									variant="outline"
									className="h-7 text-xs"
									onClick={saveClipboardMsg}
								>
									<Save className="h-3 w-3 mr-1" />
									Save
								</Button>
							</div>
						</div>
					</div>
				) : (
					<div className="rounded-md border border-border bg-muted/30 px-3 py-2">
						<p className="text-xs text-foreground whitespace-pre-wrap break-words font-mono">
							{(controls.clipboard_block_message || "").trim()}
						</p>
					</div>
				)}
			</div>

			<PolicyTargetWebsitesSelector
				policyName="Clipboard"
				value={controls.clipboard_target_websites || "none"}
				targets={scopedTargets}
				onChange={(val) => patchControlWithErrorToast({ clipboard_target_websites: val }, "Could not save target websites")}
			/>
		</div>
	)}
</Card>

{/* POLICY 5: Screenshot Capture Deterrent */}
<Card className="border border-border bg-card overflow-hidden">
	<div
		className="flex items-center justify-between p-4 cursor-pointer select-none hover:bg-muted/30 transition-colors"
		onClick={() => togglePolicyExpanded("screenshot")}
	>
		<div className="flex items-center gap-3.5 min-w-0">
			<div className="p-2.5 rounded-lg border border-border bg-muted/40 text-muted-foreground">
				<Camera className="h-5 w-5" />
			</div>
			<div>
				<div className="flex items-center gap-2">
					<p className="text-sm font-semibold">4. Screenshot Deterrent</p>
					{controls.block_screenshot ? (
						<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">Active</Badge>
					) : (
						<Badge variant="outline" className="text-[10px] text-muted-foreground">Disabled</Badge>
					)}
				</div>
				<p className="text-xs text-muted-foreground mt-0.5">
					Block print and screenshot capture shortcuts on monitored AI tools.
				</p>
			</div>
		</div>
		<div className="flex items-center gap-3 shrink-0" onClick={(e) => e.stopPropagation()}>
			<Switch
				checked={!!controls.block_screenshot}
				onCheckedChange={(val) => {
					if (val) setExpandedPolicies((p) => ({ ...p, screenshot: true }));
					handleToggleScreenshotProtection(val);
				}}
				aria-label="Toggle screenshot capture deterrent"
			/>
			<button
				type="button"
				onClick={() => togglePolicyExpanded("screenshot")}
				className="p-1 rounded-md text-muted-foreground hover:text-foreground transition-transform"
			>
				<ChevronDown className={`h-4 w-4 transition-transform duration-200 ${expandedPolicies.screenshot ? "rotate-180" : ""}`} />
			</button>
		</div>
	</div>

	{expandedPolicies.screenshot && (
		<div className="p-4 pt-3 border-t border-border/60 space-y-3">
			<div className="space-y-1.5">
				<div className="flex items-center justify-between">
					<p className="text-xs font-semibold text-foreground">Warning Message</p>
					{screenshotMsgEditing || !(controls.screenshot_block_message || "").trim() ? null : (
						<Button
							type="button"
							size="sm"
							variant="ghost"
							className="h-6 text-xs text-muted-foreground hover:text-foreground"
							onClick={() => {
								setScreenshotMsgDraft(controls.screenshot_block_message || "");
								setScreenshotMsgEditing(true);
							}}
						>
							Edit
						</Button>
					)}
				</div>
				{screenshotMsgEditing || !(controls.screenshot_block_message || "").trim() ? (
					<div className="space-y-2">
						<Input
							placeholder="e.g. Screen capture is restricted by corporate policy."
							value={screenshotMsgDraft}
							onChange={(e) => setScreenshotMsgDraft(e.target.value)}
							className="text-xs font-sans"
							onKeyDown={(e) => {
								if (e.key === "Enter") {
									e.preventDefault();
									void saveScreenshotMsg();
								}
							}}
						/>
						<div className="flex items-center justify-between gap-2">
							<p className="text-[11px] text-muted-foreground">
								Message shown when screen capture shortcut is detected.
							</p>
							<div className="flex items-center gap-2">
								{screenshotMsgEditing && (controls.screenshot_block_message || "").trim() ? (
									<Button
										type="button"
										size="sm"
										variant="ghost"
										className="h-7 text-xs"
										onClick={() => {
											setScreenshotMsgDraft(controls.screenshot_block_message || "");
											setScreenshotMsgEditing(false);
										}}
									>
										Cancel
									</Button>
								) : null}
								<Button
									type="button"
									size="sm"
									variant="outline"
									className="h-7 text-xs"
									onClick={saveScreenshotMsg}
								>
									<Save className="h-3 w-3 mr-1" />
									Save
								</Button>
							</div>
						</div>
					</div>
				) : (
					<div className="rounded-md border border-border bg-muted/30 px-3 py-2">
						<p className="text-xs text-foreground whitespace-pre-wrap break-words font-mono">
							{(controls.screenshot_block_message || "").trim()}
						</p>
					</div>
				)}
			</div>

			<PolicyTargetWebsitesSelector
				policyName="Screen Capture"
				value={controls.screenshot_target_websites || "none"}
				targets={scopedTargets}
				onChange={(val) => patchControlWithErrorToast({ screenshot_target_websites: val }, "Could not save target websites")}
			/>
		</div>
	)}
</Card>

{/* POLICY 5: Temporary File Storage & Retention Policy */}
<Card className="border border-border bg-card overflow-hidden">
	<div
		className="flex items-center justify-between p-4 cursor-pointer select-none hover:bg-muted/30 transition-colors"
		onClick={() => togglePolicyExpanded("retention")}
	>
		<div className="flex items-center gap-3.5 min-w-0">
			<div className="p-2.5 rounded-lg border border-border bg-muted/40 text-muted-foreground">
				<Clock className="h-5 w-5" />
			</div>
			<div>
				<div className="flex items-center gap-2">
					<p className="text-sm font-semibold">5. File Storage &amp; Retention</p>
					<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">
						Auto-Purge: {controls.attachment_retention || "1h"}
					</Badge>
				</div>
				<p className="text-xs text-muted-foreground mt-0.5">
					Retention period for uploaded files. The file copy and its extracted text are deleted together; the log entry and file name remain.
				</p>
			</div>
		</div>
		<div className="flex items-center gap-3 shrink-0" onClick={(e) => e.stopPropagation()}>
			<button
				type="button"
				onClick={() => togglePolicyExpanded("retention")}
				className="p-1 rounded-md text-muted-foreground hover:text-foreground transition-transform"
			>
				<ChevronDown className={`h-4 w-4 transition-transform duration-200 ${expandedPolicies.retention ? "rotate-180" : ""}`} />
			</button>
		</div>
	</div>

	{expandedPolicies.retention && (
		<div className="p-4 pt-0 border-t border-border/60 space-y-4 mt-2">
			<div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-3">
				<div className="space-y-0.5">
					<div className="flex items-center gap-1.5">
						<Label className="text-xs font-semibold">Storage Retention Period</Label>
						<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-emerald-500/40 text-emerald-600 dark:text-emerald-400">Disk auto-purge</Badge>
					</div>
					<p className="text-[11px] text-muted-foreground">
						Set how long cached files stay on disk before auto-purge.
					</p>
				</div>
				<Select
					value={["10m", "1h", "2h", "1d", "7d"].includes(controls.attachment_retention || "") ? controls.attachment_retention : "1h"}
					onValueChange={(val) => void patchControlWithErrorToast({ attachment_retention: val }, "Could not save attachment retention")}
				>
					<SelectTrigger className="h-8 w-[160px] text-xs">
						<SelectValue />
					</SelectTrigger>
					<SelectContent>
						<SelectItem value="10m">10 minutes</SelectItem>
						<SelectItem value="1h">1 hour (Default)</SelectItem>
						<SelectItem value="2h">2 hours</SelectItem>
						<SelectItem value="1d">1 day (24h)</SelectItem>
						<SelectItem value="7d">7 days (1w)</SelectItem>
					</SelectContent>
				</Select>
			</div>

			{/* Quick Select Retention Presets */}
			<div className="space-y-2.5 bg-muted/20 border border-border/60 rounded-lg p-3.5">
				<p className="text-[11px] font-medium text-muted-foreground">
					Presets:
				</p>
				<div className="flex flex-wrap gap-2">
					{[
						{ label: "10 Minutes", val: "10m", badge: "Shortest" },
						{ label: "1 Hour", val: "1h", badge: "Default" },
						{ label: "2 Hours", val: "2h", badge: "Standard" },
						{ label: "1 Day (24h)", val: "1d", badge: "Extended" },
						{ label: "7 Days (1w)", val: "7d", badge: "Weekly" },
					].map((item) => {
						const isSelected = (controls.attachment_retention || "1h") === item.val;
						return (
							<Button
								key={item.val}
								type="button"
								size="sm"
								variant={isSelected ? "default" : "outline"}
								className={`h-7 text-xs px-3 transition-all ${
									isSelected
										? "bg-primary text-primary-foreground font-semibold"
										: "hover:bg-muted text-muted-foreground"
								}`}
								onClick={() => void patchControlWithErrorToast({ attachment_retention: item.val }, "Could not save attachment retention")}
							>
								{item.label}
								{item.badge ? (
									<span className="ml-1 opacity-70 text-[10px]">({item.badge})</span>
								) : null}
							</Button>
						);
					})}
				</div>
			</div>
		</div>
	)}
</Card>

{/* POLICY 6: Local Ollama AI Deep Inspection (Hybrid Text & Vision DLP) */}
<Card className="border border-border bg-card overflow-hidden">
	<div
		className="flex items-center justify-between p-4 cursor-pointer select-none hover:bg-muted/30 transition-colors"
		onClick={() => togglePolicyExpanded("ollama")}
	>
		<div className="flex items-center gap-3.5 min-w-0">
			<div className="p-2.5 rounded-lg border border-border bg-muted/40 text-muted-foreground">
				<Server className="h-5 w-5" />
			</div>
			<div>
				<div className="flex items-center gap-2">
					<p className="text-sm font-semibold">6. Local Ollama AI Deep Inspection</p>
					{controls.enable_ollama_inspection ? (
						<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-emerald-500/50 text-emerald-600 dark:text-emerald-400 bg-emerald-500/10">Active</Badge>
					) : (
						<Badge variant="outline" className="text-[10px] text-muted-foreground">Disabled</Badge>
					)}
					{ollamaStatus?.online ? (
						<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-blue-500/50 text-blue-600 dark:text-blue-400 bg-blue-500/10">
							Server Online ({ollamaStatus?.text_model || "llama3.1:latest"})
						</Badge>
					) : (
						<Badge variant="outline" className="text-[10px] px-2 py-0.5 border-amber-500/50 text-amber-600 dark:text-amber-400 bg-amber-500/10">
							Server Offline
						</Badge>
					)}
				</div>
				<p className="text-xs text-muted-foreground mt-0.5">
					Private AI server screens outbound text prompts (llama3.1) and uploaded images (llava) before transmission.
				</p>
			</div>
		</div>
		<div className="flex items-center gap-3 shrink-0" onClick={(e) => e.stopPropagation()}>
			<Switch
				checked={!!controls.enable_ollama_inspection}
				onCheckedChange={(val) => {
					if (val) setExpandedPolicies((p) => ({ ...p, ollama: true }));
					handleToggleOllamaInspection(val);
				}}
				aria-label="Toggle local Ollama AI inspection"
			/>
			<button
				type="button"
				onClick={() => togglePolicyExpanded("ollama")}
				className="p-1 rounded-md text-muted-foreground hover:text-foreground transition-transform"
			>
				<ChevronDown className={`h-4 w-4 transition-transform duration-200 ${expandedPolicies.ollama ? "rotate-180" : ""}`} />
			</button>
		</div>
	</div>

	{expandedPolicies.ollama && (
		<div className="p-4 pt-0 border-t border-border/60 space-y-4 mt-2">
			{/* Server & Model Configuration Status */}
			<div className="rounded-lg border border-border bg-muted/20 p-3.5 space-y-2.5 mt-3">
				<div className="flex items-center justify-between text-xs">
					<span className="font-semibold text-foreground flex items-center gap-1.5">
						<Server className="h-3.5 w-3.5 text-primary" />
						Server Endpoint (.env)
					</span>
					<span className="font-mono text-muted-foreground">
						{ollamaStatus?.base_url || "Not configured"}
					</span>
				</div>
				<div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1 text-xs">
					<div className="p-2.5 rounded-md bg-background/50 border border-border/50 space-y-1">
						<span className="text-[11px] text-muted-foreground block">Text Inspection &amp; Regex Model:</span>
						<span className="font-mono font-medium text-foreground">{ollamaStatus?.text_model || "llama3.1:latest"}</span>
					</div>
					<div className="p-2.5 rounded-md bg-background/50 border border-border/50 space-y-1">
						<span className="text-[11px] text-muted-foreground block">Vision Inspection Model:</span>
						<span className="font-mono font-medium text-foreground">{ollamaStatus?.image_model || "llava:latest"}</span>
					</div>
				</div>
				<p className="text-[11px] text-muted-foreground leading-relaxed">
					Applies automatically across all monitored target websites and Guard Rule regex generation. When disabled, Ollama is deactivated globally with zero latency overhead.
				</p>
			</div>
		</div>
	)}
</Card>
					</div>
						</div>
					</div>
				</TabsContent>

				{/* TAB 4: TARGET WEBSITES */}
				<TabsContent value="targets" className="w-full min-w-0 max-w-full space-y-4">
					<div className="flex min-h-[70vh] w-full min-w-0 max-w-full items-stretch gap-2">
						<BrowserAiScopeSidebar selection={governanceScope} onSelectionChange={setGovernanceScope} />
						<div className="min-w-0 flex-1 space-y-4">
					<div
						className={`rounded-md border px-3 py-2 text-xs ${
							governanceScope.scopeType === "common"
								? "border-border bg-muted/40 text-muted-foreground"
								: scopeNeedsEntityPick(governanceScope)
									? "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
									: "border-primary/30 bg-primary/5 text-foreground"
						}`}
					>
						<span className="font-semibold">Scope: </span>
						{scopeActiveLabel(governanceScope)}
						{governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope) ? (
							<span className="text-muted-foreground">
								{" "}
								— Common defaults shown; enable/disable/edit saves here only (Common unchanged)
							</span>
						) : null}
					</div>
					<Card className="bg-card border-border w-full min-w-0">
						<CardHeader className="px-4">
							<div className="flex flex-col lg:flex-row justify-between items-start lg:items-center gap-4 w-full">
								<div className="min-w-0 flex-1">
									<CardTitle className="text-lg">Target Web AI Platforms ({scopedTargets.length} in scope)</CardTitle>
									<CardDescription>
										Monitor prompts on these sites, or turn on <strong>Block Website</strong> to lock one.
									</CardDescription>
								</div>
								<div className="flex shrink-0 flex-wrap lg:flex-nowrap items-center gap-2">
									<Button
										type="button"
										variant="outline"
										size="sm"
										onClick={downloadTargetsTemplate}
										className="h-9 gap-1.5 text-xs text-muted-foreground hover:text-foreground"
										title="Download Excel spreadsheet template for target websites"
									>
										<Download className="h-4 w-4" /> Download Template
									</Button>
									<Button
										type="button"
										variant="outline"
										size="sm"
										onClick={() => setTargetImportDialogOpen(true)}
										className="h-9 gap-1.5 text-xs border-emerald-500/30 text-emerald-400 hover:text-emerald-300 hover:bg-emerald-500/10"
										title="Import Target Websites from Excel (.xlsx, .xls) or CSV"
									>
										<FileSpreadsheet className="h-4 w-4 text-emerald-400" /> Import Targets
									</Button>
									<Dialog
										open={targetDialogOpen}
										onOpenChange={(open) => {
											setTargetDialogOpen(open);
											if (!open) {
												setCustomRelatedHosts([{ host: "", role: "" }]);
												setTargetError("");
											}
										}}
									>
										<DialogTrigger asChild>
											<Button size="sm" className="h-9 gap-1.5 text-xs">
												<Plus className="h-4 w-4" /> Add Target Domain
											</Button>
										</DialogTrigger>
									<DialogContent className="bg-card border-border text-foreground">
										<DialogHeader>
											<DialogTitle>Add Target Web Domain</DialogTitle>
											<DialogDescription>
												Any domain you add gets the same rules: exact prompt logging, DLP guardrails, and optional upload blocking. Enter hostname only (no https://).
											</DialogDescription>
										</DialogHeader>

										{targetError && (
											<div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950 dark:border-amber-700/60 dark:bg-amber-950/40 dark:text-amber-100">
												{targetError}
											</div>
										)}

										<div className="space-y-4 py-3">
											<div className="space-y-2">
												<Label>Domain Name</Label>
												<Input
													placeholder="e.g. chat.example.com"
													value={newTargetDomain}
													onChange={(e) => setNewTargetDomain(e.target.value)}
												/>
												<p className="text-[11px] text-muted-foreground">
													Subdomains are covered automatically. Label each host: Main UI, Chat domain, or File domain so Guard knows what to intercept.
												</p>
											</div>
											<div className="space-y-2">
												<Label>Host role (main domain)</Label>
												<Select value={newTargetHostRole || "auto"} onValueChange={(v) => setNewTargetHostRole(v === "auto" ? "" : (v as HostRole))}>
													<SelectTrigger>
														<SelectValue placeholder="Auto" />
													</SelectTrigger>
													<SelectContent>
														{HOST_ROLE_OPTIONS.map((opt) => (
															<SelectItem key={opt.value || "auto"} value={opt.value || "auto"}>
																{opt.label}
															</SelectItem>
														))}
													</SelectContent>
												</Select>
											</div>
											<div className="space-y-2 rounded-md border border-border p-3">
												<p className="text-sm font-medium">Add related host</p>
												<p className="text-[11px] text-muted-foreground">
													Add related hosts with a role: Chat domain (prompts), File domain (uploads). Leave Auto if unsure.
												</p>
												{newTargetRelatedGroup ? (
													<div className="space-y-1.5 rounded-md border border-dashed border-border bg-muted/20 p-2">
														<p className="text-[11px] font-medium">{newTargetRelatedGroup.label}</p>
														<p className="text-[10px] text-muted-foreground">{newTargetRelatedGroup.reason}</p>
														<div className="flex flex-wrap gap-1.5 pt-1">
															{newTargetRelatedGroup.hosts.map((host) => {
																const picked = customRelatedHosts.some((v) => normalizeTargetDomain(v.host) === host);
																const already = addedTargetDomains.some((d) => normalizeTargetDomain(d) === host);
																return (
																	<Button
																		key={host}
																		type="button"
																		size="sm"
																		variant={picked || already ? "secondary" : "outline"}
																		className="h-6 px-2 text-[10px] font-mono"
																		disabled={already}
																		onClick={() => fillSuggestedRelatedHost(host)}
																	>
																		{already ? host : picked ? host : `+ ${host}`}
																	</Button>
																);
															})}
														</div>
													</div>
												) : null}
												<div className="space-y-2 pt-1">
													{customRelatedHosts.map((entry, idx) => (
														<div key={idx} className="flex items-center gap-2">
															<Input
																placeholder="e.g. docs.example.com"
																className="font-mono text-sm flex-1"
																value={entry.host}
																onChange={(e) => {
																	const next = [...customRelatedHosts];
																	next[idx] = { ...next[idx], host: e.target.value };
																	setCustomRelatedHosts(next);
																}}
															/>
															<Select
																value={entry.role || "auto"}
																onValueChange={(v) => {
																	const next = [...customRelatedHosts];
																	next[idx] = { ...next[idx], role: v === "auto" ? "" : (v as HostRole) };
																	setCustomRelatedHosts(next);
																}}
															>
																<SelectTrigger className="w-[130px]">
																	<SelectValue />
																</SelectTrigger>
																<SelectContent>
																	{HOST_ROLE_OPTIONS.map((opt) => (
																		<SelectItem key={opt.value || "auto"} value={opt.value || "auto"}>
																			{opt.label}
																		</SelectItem>
																	))}
																</SelectContent>
															</Select>
															{customRelatedHosts.length > 1 && (
																<Button
																	type="button"
																	variant="ghost"
																	size="icon"
																	onClick={() => setCustomRelatedHosts(customRelatedHosts.filter((_, i) => i !== idx))}
																>
																	<X className="h-4 w-4" />
																</Button>
															)}
														</div>
													))}
													<Button
														type="button"
														variant="outline"
														size="sm"
														className="gap-1"
														onClick={() => setCustomRelatedHosts([...customRelatedHosts, { host: "", role: "" }])}
													>
														<Plus className="h-3.5 w-3.5" /> Add related host
													</Button>
												</div>
											</div>
											<div className="space-y-2">
												<Label>Platform Name</Label>
												<Input placeholder="e.g. Gemini" value={newTargetPlatform} onChange={(e) => setNewTargetPlatform(e.target.value)} />
											</div>
											<div className="flex items-center justify-between gap-4 rounded-md border border-border p-3">
												<div>
													<p className="text-sm font-medium">Block entire website</p>
													<p className="text-xs text-muted-foreground">
														ON = employees cannot open this domain at all. OFF = only filter/block prompts (current Guard mode).
													</p>
												</div>
												<Switch checked={newTargetBlockSite} onCheckedChange={setNewTargetBlockSite} />
											</div>
										</div>
										<DialogFooter>
											<Button variant="outline" onClick={() => setTargetDialogOpen(false)}>
												Cancel
											</Button>
											<Button onClick={handleCreateTarget}>Add Domain</Button>
										</DialogFooter>
									</DialogContent>
								</Dialog>
								</div>
							</div>

							<div className="relative mt-3">
								<Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
								<Input
									placeholder="Search target websites..."
									value={targetSearch}
									onChange={(e) => setTargetSearch(e.target.value)}
									className="pl-9 bg-background border-border"
								/>
							</div>
						</CardHeader>
						<CardContent className="px-4">
							<div className="rounded-md border border-border overflow-x-auto">
								<Table className="table-fixed min-w-[1000px]">
									<TableHeader>
										<TableRow className="border-border hover:bg-transparent">
											<TableHead className="w-[300px]"><SortHeader label="Domain" sortKey="domain" currentKey={targetSortKey} currentDir={targetSortDir} onSort={toggleTargetSort} /></TableHead>
											<TableHead className="w-[110px]"><SortHeader label="Platform Name" sortKey="platform_name" currentKey={targetSortKey} currentDir={targetSortDir} onSort={toggleTargetSort} /></TableHead>
											<TableHead className="w-[100px]"><SortHeader label="Intercepted" sortKey="intercepted_count" currentKey={targetSortKey} currentDir={targetSortDir} onSort={toggleTargetSort} /></TableHead>
											<TableHead className="w-[90px]"><SortHeader label="Status" sortKey="status" currentKey={targetSortKey} currentDir={targetSortDir} onSort={toggleTargetSort} /></TableHead>
											<TableHead className="w-[110px]">Monitoring</TableHead>
											<TableHead className="w-[120px]">Block Website</TableHead>
											<TableHead className="w-[90px] text-right">Actions</TableHead>
										</TableRow>
									</TableHeader>
									<TableBody>
										{visibleTargetRows.map(({ tgt, isChild }) => (
											<TableRow key={tgt.id} className={`border-border transition-colors ${isChild ? "bg-muted/15" : "hover:bg-accent/50"}`}>
												<TableCell className="align-top whitespace-normal">
													<div className={isChild ? "pl-5 space-y-1" : "space-y-1.5"}>
														<div className="flex items-center gap-1.5 font-semibold text-sm font-mono min-w-0">
															{isChild ? (
																<CornerDownRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
															) : null}
															<span className="truncate" title={tgt.domain}>{tgt.domain}</span>
															{rowIsInheritedCommon(tgt, governanceScope) ? (
																<Badge variant="outline" className="text-[9px] px-1.5 py-0 font-sans font-medium text-muted-foreground">
																	Common
																</Badge>
															) : targetOverridesCommon(tgt) ? (
																<Badge variant="outline" className="text-[9px] px-1.5 py-0 font-sans font-medium border-amber-500/40 text-amber-600 dark:text-amber-400">
																	Overridden
																</Badge>
															) : null}
															<ExternalLink className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
														</div>
														{isChild ? (
															<p className="text-[10px] text-muted-foreground pl-5">{hostRoleLabel(tgt.host_role)}</p>
														) : (
															<div className="space-y-1.5 pt-0.5">
																{tgt.host_role ? (
																	<p className="text-[10px] text-muted-foreground">{hostRoleLabel(tgt.host_role)}</p>
																) : null}
																{(() => {
																	const leftover = relatedHostOptions(tgt.domain, addedTargetDomains);
																	if (leftover.length === 0) return null;
																	return (
																		<div className="flex flex-wrap gap-1">
																			{leftover.map((host) => (
																				<Button
																					key={host}
																					type="button"
																					variant="outline"
																					size="sm"
																					className="h-6 px-2 text-[10px] font-mono"
																					onClick={() => handleAddRelatedHost(tgt, host)}
																				>
																					+ {host}
																				</Button>
																			))}
																		</div>
																	);
																})()}
																<p className="text-[10px] font-medium text-muted-foreground">Add subdomain / related host</p>
																<div className="flex items-center gap-1 flex-wrap">
																	<Select
																		value={extraHostRoleDrafts[tgt.id] || "auto"}
																		onValueChange={(v) =>
																			setExtraHostRoleDrafts((prev) => ({
																				...prev,
																				[tgt.id]: v === "auto" ? "" : (v as HostRole),
																			}))
																		}
																	>
																		<SelectTrigger className="h-7 text-[10px] w-[110px]">
																			<SelectValue />
																		</SelectTrigger>
																		<SelectContent>
																			{HOST_ROLE_OPTIONS.map((opt) => (
																				<SelectItem key={opt.value || "auto"} value={opt.value || "auto"}>
																					{opt.label}
																				</SelectItem>
																			))}
																		</SelectContent>
																	</Select>
																	<Input
																		id={`subdomain-input-${tgt.id}`}
																		placeholder="e.g. clients6.google.com"
																		className="h-7 text-[10px] font-mono max-w-[200px]"
																		value={extraHostDrafts[tgt.id] || ""}
																		onChange={(e) => setExtraHostDrafts((prev) => ({ ...prev, [tgt.id]: e.target.value }))}
																		onKeyDown={(e) => {
																			if (e.key === "Enter") {
																				e.preventDefault();
																				const host = extraHostDrafts[tgt.id];
																				if (host?.trim()) {
																					handleAddRelatedHost(tgt, host, extraHostRoleDrafts[tgt.id] || "");
																					setExtraHostDrafts((prev) => ({ ...prev, [tgt.id]: "" }));
																				}
																			}
																		}}
																	/>
																	<Button
																		type="button"
																		variant="secondary"
																		size="sm"
																		className="h-7 px-2 text-[10px] gap-1"
																		onClick={() => {
																			const host = extraHostDrafts[tgt.id];
																			if (host?.trim()) {
																				handleAddRelatedHost(tgt, host, extraHostRoleDrafts[tgt.id] || "");
																				setExtraHostDrafts((prev) => ({ ...prev, [tgt.id]: "" }));
																			}
																		}}
																	>
																		<Plus className="h-3 w-3" />
																		Add
																	</Button>
																</div>
															</div>
														)}
													</div>
												</TableCell>
												<TableCell className="text-sm text-muted-foreground truncate" title={tgt.platform_name || ""}>{tgt.platform_name}</TableCell>
												<TableCell className="font-mono text-sm truncate">{tgt.intercepted_count} requests</TableCell>
												<TableCell className="overflow-hidden">
													<Badge
														className={
															tgt.block_site
																? "bg-red-950/80 text-red-400 border-red-800 text-[11px]"
																: tgt.monitored
																	? "bg-emerald-950/80 text-emerald-400 border-emerald-800 text-[11px]"
																	: "bg-slate-800 text-slate-400 border-slate-700 text-[11px]"
														}
													>
														{tgt.block_site ? "BLOCKED" : tgt.monitored ? "MONITORED" : "PAUSED"}
													</Badge>
												</TableCell>
												<TableCell className="overflow-hidden">
													<div className="flex items-center gap-2 min-w-0">
														<Switch
															checked={!!tgt.monitored}
															onAsyncCheckedChange={(val) => handleToggleTargetFlags(tgt, { monitored: val })}
														/>
														<span className="text-xs text-muted-foreground truncate">{tgt.monitored ? "Active" : "Paused"}</span>
													</div>
												</TableCell>
												<TableCell className="overflow-hidden">
													<div className="flex items-center gap-2 min-w-0">
														<Switch
															checked={!!tgt.block_site}
															onAsyncCheckedChange={(val) => handleToggleTargetFlags(tgt, { block_site: val })}
														/>
														<span className={`text-xs truncate ${tgt.block_site ? "text-red-400" : "text-muted-foreground"}`}>
															{tgt.block_site ? "Locked" : "Off"}
														</span>
													</div>
												</TableCell>
												<TableCell className="text-right">
													<div className="flex items-center justify-end gap-1">
														<Button
															variant="ghost"
															size="icon"
															onClick={() => {
																setEditTarget(tgt);
																setEditTargetDomain(tgt.domain);
																setEditTargetPlatform(tgt.platform_name);
																setEditTargetBlockSite(!!tgt.block_site);
																setEditTargetHostRole((tgt.host_role as HostRole) || "");
																setEditTargetDialogOpen(true);
															}}
															className="h-8 w-8 text-muted-foreground hover:text-foreground"
															title="Edit Target Domain"
														>
															<Pencil className="h-4 w-4" />
														</Button>
														{targetOverridesCommon(tgt) ? (
															<Button
																variant="ghost"
																size="icon"
																onClick={() => handleConfirmDeleteTarget(tgt)}
																className="h-8 w-8 text-muted-foreground hover:text-foreground"
																title="Reset to Common"
															>
																<RotateCcw className="h-4 w-4" />
															</Button>
														) : !rowIsInheritedCommon(tgt, governanceScope) ? (
															<Button
																variant="ghost"
																size="icon"
																onClick={() => handleConfirmDeleteTarget(tgt)}
																className="h-8 w-8 text-muted-foreground hover:text-destructive"
																title="Delete Target Domain"
															>
																<Trash2 className="h-4 w-4" />
															</Button>
														) : null}
													</div>
												</TableCell>
											</TableRow>
										))}
										{targetsLoading && visibleTargetRows.length === 0 ? (
											<TableRow>
												<TableCell colSpan={7} className="text-center py-8 text-muted-foreground">
													<div className="flex items-center justify-center gap-2">
														<RefreshCw className="h-4 w-4 animate-spin text-primary" />
														<span>Loading target websites...</span>
													</div>
												</TableCell>
											</TableRow>
										) : visibleTargetRows.length === 0 ? (
											<TableRow>
												<TableCell colSpan={7} className="text-center py-8 text-muted-foreground">
													{targets.length === 0
														? "No target web domains configured."
														: "No target websites found matching your search."}
												</TableCell>
											</TableRow>
										) : null}
									</TableBody>
								</Table>
							</div>

							{targets.length > 0 ? (
								<DataTablePagination
									offset={targetPageOffset}
									limit={targetPageLimit}
									totalCount={totalTargetParents}
									onOffsetChange={setTargetPageOffset}
									onLimitChange={(newLimit) => {
										setTargetPageLimit(newLimit);
										setTargetPageOffset(0);
									}}
									pageSizeOptions={[5, 10, 25, 50]}
									itemLabel="parent domains"
									perPageLabel="Parent domains per page"
									dataTestId="browser-ai-targets-pagination"
								/>
							) : null}
						</CardContent>
					</Card>

					<TargetImportDialog
						open={targetImportDialogOpen}
						onOpenChange={setTargetImportDialogOpen}
						onImportSuccess={refetchTargets}
						scopeType={scopePayloadFromSelection(governanceScope).scope_type}
						scopeId={scopePayloadFromSelection(governanceScope).scope_id}
						scopeLabel={scopePayloadFromSelection(governanceScope).scope_label}
					/>
						</div>
					</div>
				</TabsContent>

				{/* TAB: TARGET APPS */}
				<TabsContent value="target-apps" className="w-full min-w-0 max-w-full space-y-4">
					<div className="flex min-h-[70vh] w-full min-w-0 max-w-full items-stretch gap-2">
						<BrowserAiScopeSidebar selection={governanceScope} onSelectionChange={setGovernanceScope} />
						<div className="min-w-0 flex-1 space-y-4">
							<div
								className={`rounded-md border px-3 py-2 text-xs ${
									governanceScope.scopeType === "common"
										? "border-border bg-muted/40 text-muted-foreground"
										: scopeNeedsEntityPick(governanceScope)
											? "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
											: "border-primary/30 bg-primary/5 text-foreground"
								}`}
							>
								<span className="font-semibold">Scope: </span>
								{scopeActiveLabel(governanceScope)}
								{governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope) ? (
									<span className="text-muted-foreground">
										{" "}
										— Common defaults shown; enable/disable saves here only (Common unchanged)
									</span>
								) : null}
							</div>
							<TargetDesktopApps
								scopedTargets={scopedTargets}
								scopeLocked={scopeNeedsEntityPick(governanceScope)}
								governanceScope={governanceScope}
								scopeHint={
									governanceScope.scopeType !== "common" && !scopeNeedsEntityPick(governanceScope)
										? scopeActiveLabel(governanceScope)
										: undefined
								}
								onToggleApp={handleToggleDesktopApp}
							/>
						</div>
					</div>
				</TabsContent>

				{/* EDIT TARGET DIALOG */}
				<Dialog open={editTargetDialogOpen} onOpenChange={setEditTargetDialogOpen}>
					<DialogContent className="bg-card border-border text-foreground">
						<DialogHeader>
							<DialogTitle>Edit Target Web Domain</DialogTitle>
							<DialogDescription>Modify domain, platform name, or full-site lock.</DialogDescription>
						</DialogHeader>
						<div className="space-y-4 py-3">
							<div className="space-y-2">
								<Label>Domain Name</Label>
								<Input value={editTargetDomain} onChange={(e) => setEditTargetDomain(e.target.value)} />
							</div>
							<div className="space-y-2">
								<Label>Platform Name</Label>
								<Input value={editTargetPlatform} onChange={(e) => setEditTargetPlatform(e.target.value)} />
							</div>
							<div className="space-y-2">
								<Label>Host role</Label>
								<Select value={editTargetHostRole || "auto"} onValueChange={(v) => setEditTargetHostRole(v === "auto" ? "" : (v as HostRole))}>
									<SelectTrigger>
										<SelectValue />
									</SelectTrigger>
									<SelectContent>
										{HOST_ROLE_OPTIONS.map((opt) => (
											<SelectItem key={opt.value || "auto"} value={opt.value || "auto"}>
												{opt.label}
											</SelectItem>
										))}
									</SelectContent>
								</Select>
							</div>
							<div className="flex items-center justify-between gap-4 rounded-md border border-border p-3">
								<div>
									<p className="text-sm font-medium">Block entire website</p>
									<p className="text-xs text-muted-foreground">
										ON = cannot open this domain. OFF = prompt Guard only.
									</p>
								</div>
								<Switch checked={editTargetBlockSite} onCheckedChange={setEditTargetBlockSite} />
							</div>
						</div>
						<DialogFooter>
							<Button variant="outline" onClick={() => setEditTargetDialogOpen(false)}>
								Cancel
							</Button>
							<Button onClick={handleEditTarget}>Save Changes</Button>
						</DialogFooter>
					</DialogContent>
				</Dialog>

				{/* EDIT RULE DIALOG */}
				<Dialog open={editRuleDialogOpen} onOpenChange={setEditRuleDialogOpen}>
					<DialogContent className="bg-card border-border text-foreground w-[calc(100%-2rem)] sm:max-w-xl max-h-[88vh] flex flex-col p-0 overflow-hidden">
						<DialogHeader className="p-5 pb-3 shrink-0 border-b border-border/60">
							<DialogTitle className="flex items-center gap-2 text-base">
								<Pencil className="h-5 w-5 text-primary" />
								Edit Guard Rule
							</DialogTitle>
							<DialogDescription className="text-xs">
								Save one regex. A model can write that pattern from a short description. Paste a prompt below the pattern to see BLOCK, REDACT, or WARN before you save.
							</DialogDescription>
					</DialogHeader>

						{ruleError && <div className="mx-5 mt-3 p-3 bg-red-950/60 border border-red-800 text-red-400 rounded-md text-xs">{ruleError}</div>}

						<div className="flex-1 overflow-y-auto overflow-x-hidden px-5 py-4 space-y-4 min-w-0 no-scrollbar">
							<div className="space-y-1.5">
								<Label>Rule Name</Label>
								<Input value={editRuleName} onChange={(e) => setEditRuleName(e.target.value)} />
							</div>

							<div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
								<div className="space-y-1.5 min-w-0">
									<Label>Severity</Label>
									<Select value={editRuleSeverity} onValueChange={(v: any) => setEditRuleSeverity(v)}>
										<SelectTrigger className="w-full">
											<SelectValue />
										</SelectTrigger>
										<SelectContent>
											<SelectItem value="CRITICAL">CRITICAL</SelectItem>
											<SelectItem value="HIGH">HIGH</SelectItem>
											<SelectItem value="MEDIUM">MEDIUM</SelectItem>
										</SelectContent>
									</Select>
								</div>
								<div className="space-y-1.5 min-w-0">
									<Label>Action</Label>
									<Select value={editRuleAction} onValueChange={(v: any) => setEditRuleAction(v)}>
										<SelectTrigger className="w-full">
											<SelectValue />
										</SelectTrigger>
										<SelectContent>
											<SelectItem value="BLOCK">BLOCK</SelectItem>
											<SelectItem value="REDACT">REDACT</SelectItem>
											<SelectItem value="WARN">WARN</SelectItem>
										</SelectContent>
									</Select>
									<p className="text-[11px] text-muted-foreground break-words">
										{guardRuleActionHint(editRuleAction)}
									</p>
								</div>
							</div>

							<div className="space-y-3 rounded-lg border border-border bg-muted/10 p-3">
								<Label className="text-xs font-semibold">Describe the rule (optional)</Label>
								<Textarea
									placeholder="Example: block post codes and 6-digit PINs"
									value={editRuleBotPrompt}
									onChange={(e) => setEditRuleBotPrompt(e.target.value)}
									rows={2}
									className="text-xs"
								/>

								<div className="space-y-2.5 pt-1">
									<div className={`rounded-lg border p-3 transition-all ${
										editRuleRegexEngine === "api_key"
											? "border-primary/50 bg-background shadow-xs"
											: "border-border/60 bg-muted/20 opacity-75"
									}`}>
										<div className="flex items-center justify-between">
											<div className="flex items-center gap-2">
												<div className="p-1.5 rounded-md bg-primary/10 text-primary">
													<KeyRound className="h-3.5 w-3.5" />
												</div>
												<div>
													<span className="text-xs font-semibold text-foreground">Option 1: Cloud Provider (API Key)</span>
													<p className="text-[11px] text-muted-foreground">
														Use external cloud model providers with configured API keys
													</p>
												</div>
											</div>
											<div className="flex items-center gap-2">
												<span className="text-[11px] font-medium text-muted-foreground">
													{editRuleRegexEngine === "api_key" ? "Enabled" : "Disabled"}
												</span>
												<Switch
													checked={editRuleRegexEngine === "api_key"}
													onCheckedChange={(val) => {
														if (val) {
															setEditRuleRegexEngine("api_key");
															if (!editRuleBotProvider || editRuleBotProvider.toLowerCase() === "ollama") {
																const firstCloud = cloudProviderOptions[0]?.value || "";
																setEditRuleBotProvider(firstCloud);
																setEditRuleBotModel("");
															}
														} else {
															// Always allow turning Cloud Provider off (do not lock ON when Ollama is unavailable).
															setEditRuleRegexEngine("ollama");
															if (controls.enable_ollama_inspection) {
																setEditRuleBotProvider("ollama");
																setEditRuleBotModel(ollamaStatus?.text_model || "llama3.1:latest");
															} else {
																setEditRuleBotProvider("");
																setEditRuleBotModel("");
															}
														}
													}}
													aria-label="Toggle Cloud API Key regex engine"
												/>
											</div>
										</div>

										{editRuleRegexEngine === "api_key" && (
											<div className="space-y-2 mt-3 pt-2.5 border-t border-border/50">
												<div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
													<Select
														value={editRuleBotProvider}
														onValueChange={(v) => {
															setEditRuleBotProvider(v);
															setEditRuleBotModel("");
														}}
													>
														<SelectTrigger className="h-8 text-xs">
															<SelectValue placeholder="Select Cloud Provider" />
														</SelectTrigger>
														<SelectContent>
															{cloudProviderOptions.length === 0 ? (
																<SelectItem value="__none" disabled>
																	No providers with API keys configured
																</SelectItem>
															) : (
																cloudProviderOptions.map((opt) => (
																	<SelectItem key={opt.value} value={opt.value}>
																		{opt.label}
																	</SelectItem>
																))
															)}
														</SelectContent>
													</Select>
													<GuardBotOutsourceModelPicker
														provider={editRuleBotProvider}
														value={editRuleBotModel}
														onChange={setEditRuleBotModel}
													/>
												</div>
											</div>
										)}
									</div>

									<div className={`rounded-lg border p-3 transition-all ${
										editRuleRegexEngine === "ollama" && controls.enable_ollama_inspection
											? "border-primary/50 bg-background shadow-xs"
											: "border-border/60 bg-muted/20 opacity-75"
									}`}>
										<div className="flex items-center justify-between">
											<div className="flex items-center gap-2">
												<div className="p-1.5 rounded-md bg-blue-500/10 text-blue-500">
													<Server className="h-3.5 w-3.5" />
												</div>
												<div>
													<div className="flex items-center gap-1.5">
														<span className="text-xs font-semibold text-foreground">Option 2: Local Ollama Model (.env)</span>
														{!controls.enable_ollama_inspection ? (
															<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-amber-500/50 text-amber-500 bg-amber-500/10">
																Disabled in Browser Settings
															</Badge>
														) : ollamaStatus?.online ? (
															<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-emerald-500/50 text-emerald-500 bg-emerald-500/10">
																Online
															</Badge>
														) : (
															<Badge variant="outline" className="text-[9px] px-1.5 py-0 border-muted text-muted-foreground">
																Offline
															</Badge>
														)}
													</div>
													<p className="text-[11px] text-muted-foreground">
														Use private Llama server from .env — only when Browser Settings toggle is ON
													</p>
												</div>
											</div>
											<div className="flex items-center gap-2">
												<span className="text-[11px] font-medium text-muted-foreground">
													{editRuleRegexEngine === "ollama" && controls.enable_ollama_inspection ? "Enabled" : "Disabled"}
												</span>
												<Switch
													checked={editRuleRegexEngine === "ollama" && !!controls.enable_ollama_inspection}
													disabled={!controls.enable_ollama_inspection}
													onCheckedChange={(val) => {
														if (val) {
															setEditRuleRegexEngine("ollama");
															setEditRuleBotProvider("ollama");
															setEditRuleBotModel(ollamaStatus?.text_model || "llama3.1:latest");
														} else {
															setEditRuleRegexEngine("api_key");
														}
													}}
													aria-label="Toggle Local Ollama AI regex engine"
												/>
											</div>
										</div>
										{!controls.enable_ollama_inspection && (
											<p className="text-[11px] text-amber-500 mt-2">
												To use this option, turn on <strong>Local Ollama AI Deep Inspection</strong> in <em>Browser Settings</em>.
											</p>
										)}
									</div>
								</div>

								<Button
									type="button"
									variant="outline"
									size="sm"
									disabled={generatingRegex || (editRuleRegexEngine === "ollama" && !controls.enable_ollama_inspection)}
									onClick={() => void generatePatternIntoEditRule()}
								>
									<Sparkles className="h-3.5 w-3.5 mr-1 text-primary" />
									{generatingRegex ? "Writing regex…" : "Write regex from this description"}
								</Button>
								{editRuleGenerateError ? <p className="text-[11px] text-red-400">{editRuleGenerateError}</p> : null}
								<p className="text-[11px] text-muted-foreground">
									The model only fills the regex below. The saved rule is that regex. Live traffic is not sent to the model.
								</p>
							</div>

							<div className="space-y-1.5">
								<Label>Regex Pattern</Label>
								<Input
									placeholder="Enter the regex you want to match"
									value={editRulePattern}
									onChange={(e) => setEditRulePattern(e.target.value)}
								/>
								<p className="text-[11px] text-muted-foreground">
									One RE2 regex per rule. Only this pattern is enforced.
								</p>
								<RegexLiveTestPanel pattern={editRulePattern} action={editRuleAction} />
							</div>

							<div className="space-y-1.5">
								<Label>Description</Label>
								<Textarea value={editRuleDescription} onChange={(e) => setEditRuleDescription(e.target.value)} />
							</div>
							<div className="space-y-1.5">
								<Label>{guardRuleNoticeCopy(editRuleAction).label}</Label>
								<Textarea
									value={editRuleWarningMessage}
									onChange={(e) => setEditRuleWarningMessage(e.target.value)}
									placeholder={guardRuleNoticeCopy(editRuleAction).placeholder}
									rows={3}
								/>
								<p className="text-xs text-muted-foreground break-words">
									{guardRuleNoticeCopy(editRuleAction).hint}
								</p>
							</div>
						</div>
						<DialogFooter className="p-4 px-5 shrink-0 border-t border-border/60 bg-card">
							<Button variant="outline" onClick={() => setEditRuleDialogOpen(false)}>
								Cancel
							</Button>
							<Button onClick={handleEditRuleSubmit}>Save Changes</Button>
						</DialogFooter>
					</DialogContent>
				</Dialog>

				{/* TAB 5: GUARD AGENTS */}
				<TabsContent value="agents" className="w-full space-y-6">
					<div className="flex flex-col sm:flex-row gap-3">
						<div className="relative flex-1 max-w-md">
							<Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
							<Input
								placeholder="Search hostname, user, IP, MAC, agent id..."
								className="pl-9"
								id="yp-guard-agent-filter"
								name="yp-guard-agent-filter"
								type="text"
								role="searchbox"
								autoComplete="new-password"
								autoCorrect="off"
								autoCapitalize="off"
								spellCheck={false}
								inputMode="search"
								readOnly={agentSearchAutofillLock}
								data-lpignore="true"
								data-1p-ignore="true"
								data-bwignore="true"
								data-form-type="other"
								value={agentSearch}
								onFocus={() => setAgentSearchAutofillLock(false)}
								onChange={(e) => {
									setAgentSearch(e.target.value);
									setAgentPageOffset(0);
								}}
							/>
						</div>
						<Select
							value={agentStatusFilter}
							onValueChange={(v) => {
								setAgentStatusFilter(v);
								setAgentPageOffset(0);
							}}
						>
							<SelectTrigger className="w-[160px]">
								<SelectValue placeholder="Status" />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="all">All statuses</SelectItem>
								<SelectItem value="active">Active (Live)</SelectItem>
								<SelectItem value="offline">Offline</SelectItem>
								<SelectItem value="paused">Paused (Standby)</SelectItem>
								<SelectItem value="uninstall_pending">Uninstall pending</SelectItem>
								<SelectItem value="uninstalled">Uninstalled</SelectItem>
							</SelectContent>
						</Select>
						<Select
							value={agentTypeFilter}
							onValueChange={(v) => {
								setAgentTypeFilter(v);
								setAgentPageOffset(0);
							}}
						>
							<SelectTrigger className="w-[160px]">
								<SelectValue placeholder="Source" />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="all">All sources</SelectItem>
								<SelectItem value="endpoint">Laptop Guard</SelectItem>
								<SelectItem value="network">Network / server</SelectItem>
							</SelectContent>
						</Select>
						<DropdownMenu>
							<DropdownMenuTrigger asChild>
								<Button variant="outline" className="gap-2 sm:ml-auto" data-testid="guard-agent-columns-trigger">
									<SlidersHorizontal className="h-4 w-4" />
									Columns ({agentVisibleColumns.size}/{GUARD_AGENT_COLUMNS.length})
								</Button>
							</DropdownMenuTrigger>
							<DropdownMenuContent align="end" className="w-60">
								<DropdownMenuLabel>Show columns</DropdownMenuLabel>
								<DropdownMenuSeparator />
								{GUARD_AGENT_COLUMNS.map((col) => (
									<DropdownMenuCheckboxItem
										key={col.key}
										checked={agentVisibleColumns.has(col.key)}
										disabled={agentVisibleColumns.has(col.key) && agentVisibleColumns.size === 1}
										onCheckedChange={(checked) => toggleAgentColumn(col.key, checked === true)}
										onSelect={(e) => e.preventDefault()}
									>
										{col.label}
									</DropdownMenuCheckboxItem>
								))}
								<DropdownMenuSeparator />
								<DropdownMenuItem onSelect={() => updateAgentVisibleColumns(defaultGuardAgentColumns())}>
									Reset to default
								</DropdownMenuItem>
								<DropdownMenuItem
									onSelect={() => updateAgentVisibleColumns(new Set(GUARD_AGENT_COLUMNS.map((c) => c.key)))}
								>
									Show all
								</DropdownMenuItem>
							</DropdownMenuContent>
						</DropdownMenu>
					</div>

					<div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-4">
						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription>Total registered</CardDescription>
								<CardTitle className="text-2xl">{totalAgents}</CardTitle>
							</CardHeader>
						</Card>
						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription>Active (Live)</CardDescription>
								<CardTitle className="text-2xl text-emerald-400">{activeAgentsCount}</CardTitle>
							</CardHeader>
						</Card>
						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription>Offline</CardDescription>
								<CardTitle className="text-2xl text-slate-400">{offlineAgentsCount}</CardTitle>
							</CardHeader>
						</Card>
						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription>Paused (Standby)</CardDescription>
								<CardTitle className="text-2xl text-amber-400">{pausedAgentsCount}</CardTitle>
							</CardHeader>
						</Card>
						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription>Uninstalled</CardDescription>
								<CardTitle className="text-2xl text-slate-400">{uninstalledAgentsCount}</CardTitle>
							</CardHeader>
						</Card>
						<Card className="bg-card border-border">
							<CardHeader className="pb-2 px-4">
								<CardDescription>Uninstall key</CardDescription>
								<CardTitle className="text-lg">
									{agentSettings?.key_configured ? "Configured · Always required" : "Not set · Set key first"}
								</CardTitle>
							</CardHeader>
						</Card>
					</div>

					<Card className="bg-card border-border">
						<CardHeader>
							<div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
								<div>
									<CardTitle className="text-lg">Guard Agents (laptop + network)</CardTitle>
									<CardDescription>
										Same Browser AI dashboard for laptop Guard EXE and shared server/network proxy. Rules and Prompt Logs are shared.
									</CardDescription>
								</div>
								<div className="flex items-center gap-2">
									{selectedAgentCount > 0 ? (
										<span className="text-xs text-muted-foreground whitespace-nowrap">
											{selectedAgentCount} selected
										</span>
									) : null}
									<Select
										value={agentBulkAction}
										onValueChange={handleAgentBulkAction}
										disabled={selectedAgentCount === 0 || deletingAgents}
									>
										<SelectTrigger className="w-[160px]">
											<SelectValue placeholder="Choose option" />
										</SelectTrigger>
										<SelectContent>
											<SelectItem value="delete" className="text-destructive focus:text-destructive">
												Delete
											</SelectItem>
										</SelectContent>
									</Select>
									<DropdownMenu>
										<DropdownMenuTrigger asChild>
											<Button variant="outline" size="sm" className="h-9 gap-1.5 text-xs" data-testid="guard-agent-columns-trigger-card">
												<SlidersHorizontal className="h-3.5 w-3.5" />
												<span>Columns ({agentVisibleColumns.size}/{GUARD_AGENT_COLUMNS.length})</span>
											</Button>
										</DropdownMenuTrigger>
										<DropdownMenuContent align="end" className="w-60 bg-card border-border">
											<DropdownMenuLabel className="text-xs font-semibold text-muted-foreground">Show columns</DropdownMenuLabel>
											<DropdownMenuSeparator />
											{GUARD_AGENT_COLUMNS.map((col) => (
												<DropdownMenuCheckboxItem
													key={col.key}
													checked={agentVisibleColumns.has(col.key)}
													disabled={agentVisibleColumns.has(col.key) && agentVisibleColumns.size === 1}
													onCheckedChange={(checked) => toggleAgentColumn(col.key, checked === true)}
													onSelect={(e) => e.preventDefault()}
													className="text-xs cursor-pointer"
												>
													{col.label}
												</DropdownMenuCheckboxItem>
											))}
											<DropdownMenuSeparator />
											<DropdownMenuItem
												onSelect={() => updateAgentVisibleColumns(defaultGuardAgentColumns())}
												className="text-xs cursor-pointer"
											>
												Reset to default
											</DropdownMenuItem>
											<DropdownMenuItem
												onSelect={() => updateAgentVisibleColumns(new Set(GUARD_AGENT_COLUMNS.map((c) => c.key)))}
												className="text-xs cursor-pointer"
											>
												Show all
											</DropdownMenuItem>
										</DropdownMenuContent>
									</DropdownMenu>
								</div>
							</div>
						</CardHeader>
						<CardContent className="p-0 overflow-x-auto">
							<Table className="table-fixed" style={{ minWidth: agentTableMinWidth }}>
								<TableHeader>
									<TableRow className="hover:bg-transparent border-border">
										<TableHead className="w-[44px]">
											<Checkbox
												checked={allVisibleAgentsSelected || (someVisibleAgentsSelected ? "indeterminate" : false)}
												onCheckedChange={(checked) => toggleSelectAllVisibleAgents(checked === true)}
												aria-label="Select all Guard agents on this page"
												disabled={agents.length === 0}
											/>
										</TableHead>
										{showAgentCol("host") && <TableHead className="w-[200px]"><SortHeader label="Host" sortKey="hostname" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("source") && <TableHead className="w-[90px]"><SortHeader label="Source" sortKey="agent_type" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("user") && <TableHead className="w-[170px]"><SortHeader label="User" sortKey="username" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("email") && <TableHead className="w-[220px]"><SortHeader label="Email" sortKey="contact_email" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("ip") && <TableHead className="w-[140px]"><SortHeader label="IP" sortKey="ip_address" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("mac") && <TableHead className="w-[180px] pr-4">Physical address (MAC)</TableHead>}
										{showAgentCol("transport") && <TableHead className="w-[200px] px-4">Transport name</TableHead>}
										{showAgentCol("version") && <TableHead className="w-[190px]"><SortHeader label="Version" sortKey="agent_version" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("extension") && <TableHead className="w-[150px]"><SortHeader label="Extension" sortKey="extension_status" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("guard") && <TableHead className="w-[150px]"><SortHeader label="Guard" sortKey="status" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("last_seen") && <TableHead className="w-[170px]"><SortHeader label="Last seen" sortKey="last_seen_at" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										{showAgentCol("installed") && <TableHead className="w-[170px]"><SortHeader label="Installed" sortKey="installed_at" currentKey={agentSortKey} currentDir={agentSortDir} onSort={toggleAgentSort} /></TableHead>}
										<TableHead className="w-[70px] text-right">Actions</TableHead>
									</TableRow>
								</TableHeader>
								<TableBody>
									{sortedAgents.map((agent) => (
										<TableRow key={agent.id} className="border-border">
											<TableCell>
												<Checkbox
													checked={selectedAgentIds.has(agent.id)}
													onCheckedChange={(checked) => toggleSelectAgent(agent.id, checked === true)}
													aria-label={`Select ${agent.hostname || agent.id}`}
												/>
											</TableCell>
											{showAgentCol("host") && (
											<TableCell className="align-top whitespace-normal">
												<button
													type="button"
													onClick={() => handleOpenAgentDetails(agent)}
													className="font-medium text-sm truncate text-left hover:underline hover:text-primary transition-colors block w-full"
													title={`Click to view device details & daily uninstall key for ${agent.hostname || agent.id}`}
												>
													{agent.hostname || "—"}
												</button>
												<div className="text-[11px] text-muted-foreground font-mono truncate" title={agent.id}>
													{agent.id}
												</div>
												{agent.has_uninstall_key && (
													<button
														type="button"
														onClick={() => handleOpenAgentDetails(agent)}
														className="text-[10px] text-emerald-400 hover:text-emerald-300 flex items-center gap-1 mt-0.5 transition-colors cursor-pointer"
														title="Click to view today's daily auto-rotating key"
													>
														<KeyRound className="h-3 w-3" />
														<span>Daily Key Active</span>
													</button>
												)}
											</TableCell>
											)}
											{showAgentCol("source") && (
											<TableCell className="text-sm">
												{(agent.agent_type || "endpoint") === "network" ? "Network" : "Laptop"}
											</TableCell>
											)}
											{showAgentCol("user") && (
											<TableCell className="text-sm">
												<div className="truncate font-medium" title={agent.ad_upn || agent.username || ""}>
													{agent.ad_upn ? agent.ad_upn : agent.ad_domain ? `${agent.ad_domain}\\${agent.username}` : (agent.username || "—")}
												</div>
												{agent.is_domain_joined ? (
													<div className="text-[10px] text-emerald-400 font-normal">
														AD: {agent.ad_domain}
													</div>
												) : null}
											</TableCell>
											)}
											{showAgentCol("email") && (
											<TableCell className="text-sm">
												{(() => {
													const mail =
														(agent.contact_email && agent.contact_email.includes("@")
															? agent.contact_email
															: agent.ad_upn && agent.ad_upn.includes("@")
																? agent.ad_upn
																: agent.username && agent.username.includes("@")
																	? agent.username
																	: "") || "";
													return mail ? (
														<button
															type="button"
															onClick={(e) => {
																e.stopPropagation();
																setAgentEmailsDialogAgent(agent);
															}}
															className="truncate text-left text-xs font-mono text-primary underline-offset-2 hover:underline transition-colors block w-full"
															title={`Email IDs for ${agent.hostname || "this Guard"}. Click to view list.`}
														>
															{mail}
														</button>
													) : (
														<button
															type="button"
															onClick={(e) => {
																e.stopPropagation();
																setAgentEmailsDialogAgent(agent);
															}}
															className="text-xs text-muted-foreground hover:underline hover:text-foreground"
															title="View email IDs for this Guard"
														>
															View emails
														</button>
													);
												})()}
											</TableCell>
											)}
											{showAgentCol("ip") && (
											<TableCell className="text-xs font-mono truncate">{agent.ip_address || "—"}</TableCell>
											)}
											{showAgentCol("mac") && (
											<TableCell className="text-xs font-mono truncate pr-4" data-testid="guard-agent-mac-cell" title={agent.mac_address || ""}>
												{agent.mac_address || "—"}
											</TableCell>
											)}
											{showAgentCol("transport") && (
											<TableCell className="text-[11px] font-mono text-muted-foreground truncate px-4" data-testid="guard-agent-transport-cell" title={nicGuidOnly(agent.transport_name) || ""}>
												{nicGuidOnly(agent.transport_name) || "—"}
											</TableCell>
											)}
											{showAgentCol("version") && (
											<TableCell className="text-xs align-top whitespace-normal">
												<div className="font-medium font-mono">
													{agent.agent_version ? `v${agent.agent_version}` : "—"}
												</div>
												{agent.version_updated_at ? (
													<div className="mt-0.5 text-[10px] text-muted-foreground" title="When this version first reported in">
														since {new Date(agent.version_updated_at).toLocaleString()}
													</div>
												) : null}
											</TableCell>
											)}
											{showAgentCol("extension") && (
											<TableCell className="align-top whitespace-nowrap">
												<div className="flex flex-col items-start gap-1">
													{(() => {
														const isAgentUninstalled = (agent.status || "").toLowerCase() === "uninstalled" || agent.uninstall_requested;
														const extStatus = isAgentUninstalled ? "uninstalled" : (agent.extension_status || "installed").toLowerCase();
														const liveCopies = extensionCopies(agent, now);
														// 2+ live extensions → list each; never show generic Connected.
														if (liveCopies.length >= 2) {
															return <ExtensionCopiesList agent={agent} now={now} />;
														}
														// 0 or 1 live copy → single Connected badge when paired.
														if (extStatus === "connected" || liveCopies.length === 1) {
															return (
																<Badge
																	variant="outline"
																	className="border-foreground/40 bg-foreground text-background flex items-center gap-1 w-fit font-medium text-[10px] py-0 px-1.5"
																	title={`Browser extension is actively paired with Guard EXE on ${GUARD_LOCAL_BASE} (monitoring & blocking live)`}
																>
																	<span className="h-1 w-1 rounded-full bg-background inline-block" />
																	Connected
																</Badge>
															);
														}
														if (extStatus === "not_installed") {
															return (
																<Badge
																	variant="outline"
																	className="border-foreground/30 bg-muted text-foreground flex items-center gap-1 w-fit font-medium text-[10px] py-0 px-1.5"
																	title="Browser extension not detected on this laptop"
																>
																	<span className="h-1 w-1 rounded-full bg-foreground inline-block" />
																	Not installed
																</Badge>
															);
														}
														if (extStatus === "installed" || extStatus === "install") {
															return (
																<Badge
																	variant="outline"
																	className="border-foreground/30 bg-muted text-foreground flex items-center gap-1 w-fit font-medium text-[10px] py-0 px-1.5"
																	title="Browser extension installed on device (waiting for browser connection)"
																>
																	<span className="h-1 w-1 rounded-full bg-foreground inline-block" />
																	Installed
																</Badge>
															);
														}
														if (extStatus === "uninstalled" || extStatus === "uninstall" || extStatus === "removed") {
															return (
																<Badge
																	variant="outline"
																	className="border-foreground/40 bg-foreground text-background flex items-center gap-1 w-fit font-medium text-[10px] py-0 px-1.5"
																	title="Browser extension uninstalled or removed from browser"
																>
																	<X className="h-2.5 w-2.5 shrink-0" />
																	Uninstalled
																</Badge>
															);
														}
														return (
															<Badge
																variant="outline"
																className="border-foreground/30 bg-muted text-foreground flex items-center gap-1 w-fit font-medium text-[10px] py-0 px-1.5"
																title="Browser extension is turned off or disconnected"
															>
																<PowerOff className="h-2.5 w-2.5 shrink-0" />
																Off
															</Badge>
														);
													})()}

													{/* Static since-time only — skip when multi-extension list already shows per-copy since. */}
													{(() => {
														if (extensionCopies(agent, now).length >= 2) return null;
														const agentStatus = (agent.status || "").toLowerCase();
														const extStatus = (agent.extension_status || "").toLowerCase();
														if (
															agentStatus === "uninstalled" ||
															agentStatus === "uninstall_pending" ||
															agent.uninstall_requested ||
															extStatus === "uninstalled" ||
															extStatus === "uninstall" ||
															extStatus === "removed"
														) {
															return null;
														}
														if (!isAgentLive(agent)) {
															return null;
														}
														const startMs = agent.extension_status_started_at
															? new Date(agent.extension_status_started_at).getTime()
															: (extStatus === "connected" && agent.extension_last_seen_at
																? new Date(agent.extension_last_seen_at).getTime()
																: 0);
														if (!startMs || Number.isNaN(startMs)) return null;
														const sinceLabel = formatSinceShort(startMs);
														if (extStatus === "connected" || extensionCopies(agent, now).length === 1) {
															return (
																<span
																	className="font-mono text-[9px] leading-none text-muted-foreground"
																	title={`Extension connected since ${new Date(startMs).toLocaleString()}`}
																>
																	since {sinceLabel}
																</span>
															);
														}
														if (extStatus === "off" || extStatus === "installed" || extStatus === "not_installed") {
															return (
																<span
																	className="font-mono text-[9px] leading-none text-muted-foreground"
																	title={`Extension inactive since ${new Date(startMs).toLocaleString()}`}
																>
																	Off since {sinceLabel}
																</span>
															);
														}
														return null;
													})()}

													{/* History Modal Trigger Button */}
													<button
														type="button"
														onClick={() => setHistoryAgentModal(agent)}
														className="inline-flex items-center gap-0.5 text-[9px] text-muted-foreground hover:text-foreground hover:underline pt-0.5 cursor-pointer font-normal"
														title="View extension connection lifecycle logs and on/off history"
													>
														<Clock className="h-2.5 w-2.5" /> History
													</button>
												</div>
											</TableCell>
											)}
											{showAgentCol("guard") && <TableCell className="align-top whitespace-nowrap overflow-hidden">{getAgentStatusBadge(agent.status, agent.uninstall_requested, agent.last_seen_at, agent.health_status)}</TableCell>}
											{showAgentCol("last_seen") && (
											<TableCell className="align-top text-xs text-muted-foreground whitespace-nowrap">
												{agent.last_seen_at ? new Date(agent.last_seen_at).toLocaleString() : "—"}
											</TableCell>
											)}
											{showAgentCol("installed") && (
											<TableCell className="align-top text-xs text-muted-foreground whitespace-nowrap">
												{agent.installed_at ? new Date(agent.installed_at).toLocaleString() : "—"}
											</TableCell>
											)}
											<TableCell className="text-right">
												<DropdownMenu>
													<DropdownMenuTrigger asChild>
														<Button variant="ghost" size="icon" className="h-8 w-8 p-0 text-muted-foreground hover:text-foreground">
															<MoreHorizontal className="h-4 w-4" />
															<span className="sr-only">Actions</span>
														</Button>
													</DropdownMenuTrigger>
													<DropdownMenuContent align="end" className="w-64 bg-card border-border">
														<DropdownMenuItem
															onClick={() => handleOpenAgentDetails(agent)}
															className="cursor-pointer gap-2 font-medium"
														>
															<KeyRound className="h-4 w-4 text-emerald-400" />
															View Device &amp; Daily Key
														</DropdownMenuItem>

														{/* Clear Tamper Alert */}
														{(agent.health_status?.toLowerCase().includes("tamper") || agent.status?.toLowerCase() === "tampered") && (
															<DropdownMenuItem
																onClick={() => handleClearTamper(agent)}
																disabled={isClearingTamper}
																className="text-emerald-400 focus:text-emerald-400 focus:bg-emerald-950/40 cursor-pointer gap-2 font-medium"
															>
																<ShieldCheck className="h-4 w-4 text-emerald-400" />
																Acknowledge & Clear Tamper Alert
															</DropdownMenuItem>
														)}

														{/* Pause / Standby when active */}
														{agent.status !== "uninstalled" && agent.status !== "paused" && (
															<DropdownMenuItem
																onClick={() => handlePauseAgent(agent)}
																disabled={isPausing}
																className="text-amber-400 focus:text-amber-400 focus:bg-amber-950/40 cursor-pointer gap-2"
															>
																<PauseCircle className="h-4 w-4 text-amber-400" />
																Pause / Turn Off Guard (Standby)
															</DropdownMenuItem>
														)}

														{/* Resume when paused */}
														{agent.status === "paused" && (
															<DropdownMenuItem
																onClick={() => handleResumeAgent(agent)}
																disabled={isResuming}
																className="text-emerald-400 focus:text-emerald-400 focus:bg-emerald-950/40 cursor-pointer gap-2 font-medium"
															>
																<PlayCircle className="h-4 w-4 text-emerald-400" />
																Turn On / Resume Guard
															</DropdownMenuItem>
														)}

														{/* Permanent Uninstall */}
														{agent.status !== "uninstalled" && agent.status !== "uninstall_pending" && (
															<DropdownMenuItem
																onClick={() => handleOpenRemoteUninstall(agent)}
																className="text-red-400 focus:text-red-400 focus:bg-red-950/40 cursor-pointer gap-2"
															>
																<PowerOff className="h-4 w-4 text-red-400" />
																Uninstall Guard (Permanent)
															</DropdownMenuItem>
														)}

														{/* Stuck in Uninstalling? Allow clear from fleet */}
														{agent.status === "uninstall_pending" && (
															<DropdownMenuItem
																onClick={async () => {
																	try {
																		await deleteSingleAgent(agent.id).unwrap();
																		refetchAgents();
																		toast({
																			title: "Record Removed",
																			description: `Cleared ${agent.hostname || agent.id} from fleet.`,
																		});
																	} catch (err: any) {
																		toast({
																			variant: "destructive",
																			title: "Error",
																			description: err?.data?.error?.message || err?.data?.message || err?.message || "Failed to remove agent",
																		});
																	}
																}}
																className="text-amber-400 focus:text-amber-400 focus:bg-amber-950/40 cursor-pointer gap-2"
															>
																<CheckCircle2 className="h-4 w-4 text-amber-400" />
																Dismiss / Clear Record
															</DropdownMenuItem>
														)}

														<DropdownMenuSeparator />
														<DropdownMenuItem
															onClick={() => handleCopyGuardUninstallKey(agent)}
															className="cursor-pointer gap-2"
														>
															<KeyRound className="h-4 w-4" />
															Copy Today&apos;s Key (Daily)
														</DropdownMenuItem>
														<DropdownMenuItem
															onClick={() => handleRotateGuardUninstallKey(agent)}
															disabled={isRotatingGuardKey}
															className="cursor-pointer gap-2"
														>
															<RefreshCw className="h-4 w-4" />
															Rotate Guard Key Now
														</DropdownMenuItem>
														<DropdownMenuSeparator />
														<DropdownMenuItem
															onClick={() => handleDeleteSingleAgent(agent)}
															className="text-muted-foreground focus:text-destructive cursor-pointer gap-2"
														>
															<Trash2 className="h-4 w-4" />
															Remove from Fleet
														</DropdownMenuItem>
													</DropdownMenuContent>
												</DropdownMenu>
											</TableCell>
										</TableRow>
									))}
									{agentsLoading && agents.length === 0 ? (
										<TableRow>
											<TableCell colSpan={2 + agentVisibleColumns.size} className="text-center py-12 text-muted-foreground text-sm">
												<div className="flex flex-col items-center justify-center gap-2">
													<RefreshCw className="h-5 w-5 animate-spin text-primary" />
													<span>Loading Guard fleet...</span>
												</div>
											</TableCell>
										</TableRow>
									) : agents.length === 0 ? (
										<TableRow>
											<TableCell colSpan={2 + agentVisibleColumns.size} className="text-center py-10 text-muted-foreground text-sm">
												No Guard agents yet. Install YP_Raksha_Setup.exe (Windows) or YP_Raksha_macOS.zip (Mac) on laptops and/or run the network proxy: docker compose --profile network-proxy up -d gateway_browser_ai_proxy (or Guard with server_mode). Same dashboard for both.
											</TableCell>
										</TableRow>
									) : null}
								</TableBody>
							</Table>
						</CardContent>
					</Card>

					{/* Guard Agents pagination —  always visible (Prompt Logs style) */}
					<DataTablePagination
						offset={agentPageOffset}
						limit={agentPageLimit}
						totalCount={totalAgents}
						onOffsetChange={setAgentPageOffset}
						onLimitChange={(newLimit) => {
							setAgentPageLimit(newLimit);
							setAgentPageOffset(0);
						}}
						itemLabel="entries"
						perPageLabel="Rows per page"
						dataTestId="browser-ai-agents-pagination"
					/>

					<AlertDialog
						open={showAgentDeleteDialog}
						onOpenChange={(open) => {
							setShowAgentDeleteDialog(open);
							if (!open) {
								setAgentBulkAction("");
								setAgentDeleteError("");
							}
						}}
					>
						<AlertDialogContent>
							<AlertDialogHeader>
								<AlertDialogTitle>Delete selected Guard agents?</AlertDialogTitle>
								<AlertDialogDescription>
									This removes {selectedAgentCount} selected {selectedAgentCount === 1 ? "record" : "records"} from the Guard Agents list.
									Installed agents on employee laptops are not uninstalled automatically.
								</AlertDialogDescription>
							</AlertDialogHeader>
							{agentDeleteError ? <p className="text-sm text-red-400">{agentDeleteError}</p> : null}
							<AlertDialogFooter>
								<AlertDialogCancel disabled={deletingAgents}>Cancel</AlertDialogCancel>
								<AlertDialogAction
									onClick={(e) => {
										e.preventDefault();
										void handleDeleteSelectedAgents();
									}}
									disabled={deletingAgents || selectedAgentCount === 0}
									className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
								>
									{deletingAgents ? "Deleting..." : "Delete"}
								</AlertDialogAction>
							</AlertDialogFooter>
						</AlertDialogContent>
					</AlertDialog>
				</TabsContent>

				{/* TAB 6: SETUP */}
				<TabsContent value="setup" className="w-full space-y-6">
					<Alert variant="warning">
						<HardDriveDownload className="h-4 w-4" />
						<AlertTitle>Browser AI data is on the config database</AlertTitle>
						<AlertDescription>
							<p>
								{setupInfo?.persistence_warning ||
									"Targets, rules, agents, prompt/search logs, and fleet settings live on the config DB (config_store) — not the logs database. Include the config DB in backups and sizing."}
							</p>
							{setupInfo?.persistence_map_url ? (
								<p className="mt-1">
									Full inventory:{" "}
									<code className="rounded border border-border bg-card px-1.5 py-0.5 font-mono text-[11px]">
										{setupInfo.persistence_map_url}
									</code>
								</p>
							) : null}
						</AlertDescription>
					</Alert>
					{/* Enterprise On-Premise License Card */}
					<Card className="bg-card border-border w-full">
						<CardHeader>
							<div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
								<div className="flex items-center gap-3">
									<div className="flex h-10 w-10 items-center justify-center rounded-lg bg-sky-500/10 border border-sky-500/20 text-sky-400">
										<ShieldCheck className="h-5 w-5" />
									</div>
									<div>
										<CardTitle className="text-lg flex items-center gap-2">
											Enterprise On-Premise License &amp; Seat Quota
											{licenseInfo?.is_licensed && licenseInfo.is_active && !licenseInfo.is_expired ? (
												<Badge className="bg-emerald-500/10 text-emerald-400 border-emerald-500/20 text-xs">
													Active
												</Badge>
											) : licenseInfo?.is_expired ? (
												<Badge variant="outline" className="border-rose-500/30 text-rose-400 text-xs">
													Expired
												</Badge>
											) : (
												<Badge variant="outline" className="border-amber-500/30 text-amber-400 text-xs">
													Not activated
												</Badge>
											)}
										</CardTitle>
										<CardDescription>
											{licenseInfo?.is_licensed
												? "Signed Ed25519 license. Seat quota comes from that file."
												: "No signed license yet. Upload a .lic file from YesPanchi to set the laptop quota and expiry."}
										</CardDescription>
									</div>
								</div>
								<Button
									variant="outline"
									size="sm"
									onClick={() => void fetchLicense()}
									disabled={loadingLicense}
									className="gap-1.5 self-start sm:self-auto text-xs"
								>
									<RefreshCw className={`h-3.5 w-3.5 ${loadingLicense ? "animate-spin" : ""}`} />
									Refresh Quota
								</Button>
							</div>
						</CardHeader>
						<CardContent className="space-y-6">
							{/* Quota Progress Bar & Stats */}
							<div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-4 p-4 rounded-lg bg-muted/40 border border-border">
								<div>
									<p className="text-xs text-muted-foreground font-medium">Vendor / Issuer</p>
									<p className="text-base font-semibold text-foreground mt-0.5 truncate">
										{licenseInfo?.is_licensed ? licenseInfo.issuer || "—" : "—"}
									</p>
									<p className="text-[11px] text-sky-400 truncate">{licenseInfo?.is_licensed ? licenseInfo.product || "—" : "Upload a signed .lic"}</p>
								</div>
								<div>
									<p className="text-xs text-muted-foreground font-medium">Licensed Organization</p>
									<p className="text-base font-semibold text-foreground mt-0.5 truncate">
										{licenseInfo?.is_licensed ? licenseInfo.client_name || "—" : "Not licensed"}
									</p>
									<p className="text-[11px] text-muted-foreground">
										{licenseInfo?.is_licensed && licenseInfo.license_id ? `ID: ${licenseInfo.license_id}` : "No license ID"}
									</p>
								</div>
								<div>
									<p className="text-xs text-muted-foreground font-medium">Seat Capacity</p>
									<p className="text-base font-semibold text-foreground mt-0.5">
										{licenseInfo?.is_licensed
											? `${licenseInfo.active_seats || 0} / ${licenseInfo.max_seats || 0} Laptops`
											: `${licenseInfo?.active_seats || 0} online`}
									</p>
									<p className={`text-[11px] font-medium ${licenseInfo?.is_active ? "text-emerald-800 dark:text-emerald-200" : "text-amber-800 dark:text-amber-200"}`}>
										{licenseInfo?.is_licensed
											? licenseInfo.is_active
												? `${licenseInfo.remaining_seats ?? 0} seats available`
												: "Not active until the signature verifies"
											: "Quota starts after activation"}
									</p>
								</div>
								<div>
									<p className="text-xs text-muted-foreground font-medium">Validity / Expiry</p>
									{licenseInfo?.is_licensed && licenseInfo.expires_at ? (
										(() => {
											const expDate = new Date(licenseInfo.expires_at);
											const diffMs = expDate.getTime() - Date.now();
											const daysLeft = Math.max(0, Math.ceil(diffMs / (1000 * 60 * 60 * 24)));
											const formattedDate = Number.isNaN(expDate.getTime())
												? licenseInfo.expires_at
												: expDate.toLocaleDateString("en-US", {
														year: "numeric",
														month: "short",
														day: "numeric",
													});
											const isExpired = licenseInfo.is_expired || diffMs < 0;
											return (
												<>
													<p className={`text-base font-semibold mt-0.5 ${isExpired ? "text-rose-400" : "text-foreground"}`}>
														{formattedDate}
													</p>
													<p className={`text-[11px] font-medium ${isExpired ? "text-rose-400" : daysLeft <= 30 ? "text-amber-400" : "text-emerald-400"}`}>
														{isExpired ? "License Expired" : `${daysLeft} days remaining`}
													</p>
												</>
											);
										})()
									) : (
										<>
											<p className="text-base font-semibold mt-0.5 text-foreground">—</p>
											<p className="text-[11px] font-medium text-muted-foreground">Set by the signed license</p>
										</>
									)}
								</div>
							</div>

							{/* Visual Progress Bar */}
							<div className="space-y-1.5">
								<div className="flex justify-between text-xs text-muted-foreground">
									<span>Seat Allocation Usage</span>
									<span className="font-mono">
										{licenseInfo?.is_licensed && licenseInfo.max_seats > 0
											? `${Math.min(100, Math.round(((licenseInfo.active_seats || 0) / licenseInfo.max_seats) * 100))}%`
											: "—"}
									</span>
								</div>
								<div className="h-2.5 w-full overflow-hidden rounded-full bg-secondary">
									<div
										className="h-full bg-gradient-to-r from-sky-500 to-emerald-500 transition-all duration-500"
										style={{
											width: `${
												licenseInfo?.is_licensed && licenseInfo.max_seats > 0
													? Math.min(100, Math.round(((licenseInfo.active_seats || 0) / licenseInfo.max_seats) * 100))
													: 0
											}%`,
										}}
									/>
								</div>
							</div>

							{licenseInfo?.status_message ? (
								<p className={`text-sm ${licenseInfo.is_licensed && licenseInfo.is_active && !licenseInfo.is_expired ? "text-emerald-400" : "text-amber-400"}`}>
									{licenseInfo.status_message}
								</p>
							) : null}

							{/* Upload / Enter License Key Section */}
							<div className="space-y-3 pt-2 border-t border-border">
								<div className="flex items-center justify-between">
									<Label className="text-sm font-medium">Activate license</Label>
									<span className="text-xs text-muted-foreground">
										Upload the issued <code>.lic</code> file. A new file replaces the saved one.
									</span>
								</div>

								<div className="flex flex-wrap items-center gap-2">
									<label className="cursor-pointer">
										<input
											type="file"
											accept=".lic"
											className="hidden"
											disabled={activatingLicense}
											onChange={(e) => {
												const file = e.target.files?.[0];
												e.target.value = "";
												if (!file) return;
												const reader = new FileReader();
												reader.onload = (evt) => {
													const text = evt.target?.result;
													if (typeof text === "string") void handleActivateLicense(text);
												};
												reader.readAsText(file);
											}}
										/>
										<Button variant="outline" size="sm" type="button" disabled={activatingLicense} className="gap-2 pointer-events-none text-xs">
											<Upload className="h-3.5 w-3.5" />
											{activatingLicense ? "Verifying..." : "Upload .lic file"}
										</Button>
									</label>
								</div>

								{licenseMessage ? <p className="text-sm text-emerald-400 font-medium">{licenseMessage}</p> : null}
								{licenseError ? <p className="text-sm text-red-400 font-medium">{licenseError}</p> : null}
							</div>
						</CardContent>
					</Card>

					<Card className="bg-card border-border">
						<CardHeader>
							<div className="flex items-center gap-3">
								<FileKey className="h-6 w-6 text-amber-400" />
								<div>
									<CardTitle className="text-lg">Uninstall Key</CardTitle>
									<CardDescription>
										Saved encrypted in the database. This company key works on every Guard. Each laptop also has its own key, and that key uninstalls only that laptop.
									</CardDescription>
								</div>
							</div>
						</CardHeader>
						<CardContent className="space-y-4">
							<div className="space-y-3">
								{agentSettings?.key_configured && !uninstallKeyEditing ? (
									<div className="space-y-2 rounded-md border border-border p-3">
										<div className="flex items-center justify-between gap-2">
											<Label>Saved uninstall key</Label>
											<p className="text-xs text-muted-foreground">
												{agentSettings?.updated_at ? `Updated ${new Date(agentSettings.updated_at).toLocaleString()}` : "Configured"}
											</p>
										</div>
										<div className="flex flex-col sm:flex-row gap-2">
											<div className="relative min-w-0 flex-1">
												<Input
													readOnly
													type={showUninstallKey ? "text" : "password"}
													value={
														showUninstallKey
															? (savedUninstallKeyDisplay || agentSettingsData?.uninstall_key || "")
															: "••••••••••••••••••••••••"
													}
													className="pr-10 font-mono"
												/>
												<Button
													type="button"
													variant="ghost"
													size="icon"
													className="absolute right-1 top-1/2 h-8 w-8 -translate-y-1/2 text-muted-foreground hover:text-foreground"
													onClick={async () => {
														let currentKey = savedUninstallKeyDisplay || agentSettingsData?.uninstall_key;
														if (!currentKey) {
															try {
																const res = await fetch("/api/browser-ai/agents/uninstall-key", { credentials: "include" });
																if (res.ok) {
																	const json = await res.json();
																	if (json.uninstall_key) {
																		currentKey = json.uninstall_key;
																		setSavedUninstallKeyDisplay(json.uninstall_key);
																	}
																}
															} catch {
																/* key stays hidden */
															}
														}
														if (currentKey) {
															setSavedUninstallKeyDisplay(currentKey);
															setUninstallKeyMessage("");
														}
														setShowUninstallKey((v) => !v);
													}}
													title={showUninstallKey ? "Hide key" : "Show key"}
												>
													{showUninstallKey ? (
														<EyeOff className="h-4 w-4" />
													) : (
														<Eye className="h-4 w-4" />
													)}
												</Button>
											</div>
											<Button
												variant="outline"
												className="gap-2 shrink-0"
												onClick={() => {
													setUninstallKeyEditing(true);
													setUninstallKeyInput("");
													setUninstallKeyMessage("");
													setUninstallKeyError("");
													setShowUninstallKey(false);
												}}
											>
												<Pencil className="h-4 w-4" />
												Edit
											</Button>
										</div>
										<p className="text-xs text-muted-foreground">
											Click the eye icon to view or hide the company uninstall key. Use Edit to rotate.
										</p>
									</div>
								) : (
									<div className="space-y-2">
										<Label>{agentSettings?.key_configured ? "Edit / rotate uninstall key" : "Set uninstall key"}</Label>
										<div className="flex flex-col sm:flex-row gap-2">
											<div className="relative min-w-0 flex-1">
												<Input
													type={showUninstallKey ? "text" : "password"}
													placeholder={agentSettings?.key_configured ? "Enter new key to rotate…" : "Enter company uninstall key…"}
													value={uninstallKeyInput}
													onChange={(e) => setUninstallKeyInput(e.target.value)}
													autoComplete="new-password"
													className="pr-10 font-mono"
												/>
												<Button
													type="button"
													variant="ghost"
													size="icon"
													className="absolute right-1 top-1/2 h-8 w-8 -translate-y-1/2 text-muted-foreground hover:text-foreground"
													onClick={() => setShowUninstallKey((v) => !v)}
													title={showUninstallKey ? "Hide key" : "Show key"}
												>
													{showUninstallKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
												</Button>
											</div>
											<Button onClick={handleSaveUninstallKey} disabled={savingUninstallKey || !uninstallKeyInput.trim()} className="gap-2 shrink-0">
												<Save className="h-4 w-4" />
												{savingUninstallKey ? "Saving…" : "Save"}
											</Button>
											{agentSettings?.key_configured ? (
												<Button
													type="button"
													variant="outline"
													className="shrink-0"
													onClick={() => {
														setUninstallKeyEditing(false);
														setUninstallKeyInput("");
														setUninstallKeyError("");
													}}
													disabled={savingUninstallKey}
												>
													Cancel
												</Button>
											) : null}
										</div>
									</div>
								)}
								{uninstallKeyMessage ? <p className="text-sm text-emerald-400">{uninstallKeyMessage}</p> : null}
								{uninstallKeyError ? <p className="text-sm text-red-400">{uninstallKeyError}</p> : null}
							</div>
						</CardContent>
					</Card>

					<Card className="bg-card border-border">
						<CardHeader>
							<div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
								<div className="flex min-w-0 flex-1 items-start gap-3">
									<CheckCircle2 className="mt-0.5 h-5 w-5 text-emerald-400 shrink-0" />
									<div className="min-w-0">
										<CardTitle className="text-lg">Enterprise Guard Deployment Suite</CardTitle>
										<CardDescription>
											One download with three folders: Windows (Setup + EXE), Browser Extension, and macOS.
										</CardDescription>
									</div>
								</div>
								<div className="flex shrink-0 flex-col items-end gap-2">
									<Button
										onClick={() => handleDownloadSetupPackage("all")}
										disabled={downloadingSuite}
										size="default"
										className="h-10 px-5 gap-2 font-medium bg-emerald-600 hover:bg-emerald-500 text-white shadow-md transition-all"
									>
										{downloadingSuite ? (
											<RefreshCw className="h-4 w-4 animate-spin text-white" />
										) : (
											<Download className="h-4 w-4" />
										)}
										{downloadingSuite ? "Downloading..." : "Download ZIP"}
									</Button>
									{setupPackageError ? (
										<p className="max-w-sm text-right text-xs text-red-400">{setupPackageError}</p>
									) : null}
								</div>
							</div>
						</CardHeader>
						<CardContent className="pt-0 space-y-4">
							<div className="p-3.5 rounded-lg border border-emerald-500/30 bg-emerald-500/5 flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs">
								<div className="space-y-1">
									<p className="font-semibold text-emerald-400 flex items-center gap-1.5">
										<ShieldCheck className="h-4 w-4" />
										Decoupled Independent Architecture
									</p>
									<p className="text-muted-foreground text-[11px]">
										Install the Desktop Agent and the browser extension separately. Each works on its own; together they connect automatically on localhost ({GUARD_LOCAL_BASE}) within a second.
									</p>
								</div>
								<Badge variant="outline" className="border-emerald-500/40 text-emerald-400 font-mono text-[11px] self-start md:self-auto shrink-0">
									All-in-One ZIP
								</Badge>
							</div>

							<div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
								<div className="rounded-md border border-border bg-card p-3 space-y-1.5">
									<div className="flex items-center gap-2 text-xs font-semibold text-foreground">
										<span className="h-2 w-2 rounded-full bg-sky-500 shrink-0" />
										1. Windows Desktop
									</div>
									<p className="text-[11px] text-muted-foreground">
										<code>windows/</code>: <code>YP_Raksha_Setup.exe</code> (install, updates, secure uninstall), portable <code>YP_Raksha.exe</code>, and config.
									</p>
								</div>

								<div className="rounded-md border border-border bg-card p-3 space-y-1.5">
									<div className="flex items-center gap-2 text-xs font-semibold text-foreground">
										<span className="h-2 w-2 rounded-full bg-amber-500 shrink-0" />
										2. Browser Extension
									</div>
									<p className="text-[11px] text-muted-foreground">
										<code>extension/</code>: Unpacked extension files for Chrome, Edge, Brave, Opera; <code>.crx</code>; Safari guide.
									</p>
								</div>

								<div className="rounded-md border border-border bg-card p-3 space-y-1.5">
									<div className="flex items-center gap-2 text-xs font-semibold text-foreground">
										<span className="h-2 w-2 rounded-full bg-primary shrink-0" />
										3. macOS Desktop
									</div>
									<p className="text-[11px] text-muted-foreground">
										<code>mac/</code>: <code>YP_Raksha_macOS.zip</code> with Install and Uninstall scripts.
									</p>
								</div>
							</div>
						</CardContent>
					</Card>

					<Card className="bg-card border-border">
						<CardHeader>
							<CardTitle className="text-lg">Deployment &amp; Install Guide</CardTitle>
							<CardDescription>Simple 3-step setup: Run the background Desktop Agent, load your browser extension, and start protected browsing.</CardDescription>
						</CardHeader>
						<CardContent className="space-y-6">
							<div className="space-y-3">
								<div className="flex items-center gap-2 font-semibold text-foreground">
									<span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-white text-xs font-bold">1</span>
									<span>Download Deployment Suite</span>
								</div>
								<p className="text-sm text-foreground/80 pl-8 leading-relaxed">
									Click <strong>Download ZIP</strong> above and extract the downloaded <code className="rounded border border-border bg-muted px-1.5 py-0.5 text-foreground font-mono text-xs">UnifAI_Guard_Suite.zip</code> archive.
								</p>
							</div>

							<div className="space-y-4">
								<div className="flex items-center gap-2 font-semibold text-foreground">
									<span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-white text-xs font-bold">2</span>
									<span>Start Desktop Agent (Windows / macOS)</span>
								</div>
								
								<div className="pl-8 space-y-3">
									<div className="rounded-md border border-border bg-muted/30 p-3 space-y-2">
										<div className="flex items-center gap-2 font-medium text-sm text-foreground">
											<span className="flex h-5 px-1.5 items-center justify-center rounded bg-sky-500/20 text-sky-400 font-bold text-xs">Win</span>
											<span>Windows Setup</span>
										</div>
										<p className="text-xs text-foreground/80 leading-relaxed">
											Go to <code className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-[11px]">windows/</code> and double-click{" "}
											<code className="rounded border border-border bg-muted px-1.5 py-0.5 text-foreground font-mono font-semibold">
												YP_Raksha_Setup.exe
											</code>
											. One install sets up the agent, company config, start at login, automatic updates and secure uninstall. Silent deployment: <code className="font-mono text-[11px]">/VERYSILENT /SUPPRESSMSGBOXES /NORESTART</code>. The portable <code className="font-mono text-[11px]">YP_Raksha.exe</code> is the same agent without the installer.
										</p>
										<p className="text-xs text-muted-foreground">
											<strong>To uninstall:</strong> Guard Agents → Uninstall on this website, or Windows Settings → Apps → YP Raksha → Uninstall with the company uninstall key.
										</p>
									</div>

									<div className="rounded-md border border-border bg-muted/30 p-3 space-y-2">
										<div className="flex items-center gap-2 font-medium text-sm text-foreground">
											<span className="flex h-5 px-1.5 items-center justify-center rounded bg-primary/20 text-primary font-bold text-xs">Mac</span>
											<span>macOS Desktop Daemon</span>
										</div>
										<p className="text-xs text-foreground/80 leading-relaxed">
											Go to <code className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-[11px]">mac/</code>, extract{" "}
											<code className="rounded border border-border bg-muted px-1.5 py-0.5 text-foreground font-mono font-semibold">
												YP_Raksha_macOS.zip
											</code>
											, and double-click{" "}
											<code className="rounded border border-border bg-muted px-1.5 py-0.5 text-foreground font-mono">
												Install_YP_Raksha.command
											</code>{" "}
											(Right-click → Open if Gatekeeper blocks).
										</p>
										<p className="text-xs text-muted-foreground">
											<strong>To uninstall:</strong> Double-click <code className="font-mono text-[11px]">Uninstall_YP_Raksha.command</code> and enter the company uninstall key.
										</p>
									</div>
								</div>
							</div>

							<div className="space-y-3">
								<div className="flex items-center gap-2 font-semibold text-foreground">
									<span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-white text-xs font-bold">3</span>
									<span>Add Browser Extension</span>
								</div>
								<div className="pl-8 space-y-2 text-xs text-foreground/80 leading-relaxed">
									<p>Open the <code className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-[11px]">extension/</code> folder:</p>
									<ul className="list-disc pl-5 space-y-1 text-muted-foreground">
										<li>
											<strong className="text-foreground">Chrome / Brave / Edge / Opera:</strong> In browser extensions (<code className="font-mono text-[11px]">chrome://extensions</code> or <code className="font-mono text-[11px]">brave://extensions</code>), toggle <strong>Developer mode ON</strong>, click <strong>Load unpacked</strong> and select the <code className="font-mono text-[11px]">extension</code> folder.
										</li>
										<li>
											<strong className="text-foreground">Firefox:</strong> Install <code className="font-mono text-[11px]">Firefox_Extension.xpi</code> (included only when Mozilla-signed).
										</li>
										<li>
											<strong className="text-foreground">Safari:</strong> Open Safari → Settings → Extensions → Enable <strong>YP-Raksha Enterprise AI Guard</strong>.
										</li>
									</ul>
									<p className="text-xs text-emerald-400 font-medium pt-1">
										✓ The extension automatically connects to YP_Raksha.exe on {GUARD_LOCAL_BASE} and shows &quot;Protected &amp; Active&quot;.
									</p>
								</div>
							</div>

							<div className="space-y-3">
								<div className="flex items-center gap-2 font-semibold text-foreground">
									<span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-white text-xs font-bold">4</span>
									<span>Open Monitored AI Websites &amp; Verify Real-time DLP</span>
								</div>
								<p className="text-sm text-foreground/80 pl-8 leading-relaxed">
									Open any monitored AI site (ChatGPT, Claude, Gemini, etc.) and send a prompt. DLP rules (Allowed, Blocked, Warned, Redacted) are enforced instantly, and all activity is recorded live in <strong>Prompt Logs</strong>.
								</p>
							</div>

							<div className="rounded-md border border-border bg-muted/40 p-4 text-sm space-y-2">
								<p className="font-semibold text-foreground">Package contents</p>
								<ul className="list-disc pl-5 text-foreground/80 space-y-1.5 text-xs">
									<li>
										<code className="rounded border border-border bg-card px-1.5 py-0.5 text-foreground font-mono">
											windows/
										</code>{" "}
										— <code className="rounded border border-border bg-card px-1.5 py-0.5 text-foreground font-mono">YP_Raksha_Setup.exe</code> (installer), portable <code className="rounded border border-border bg-card px-1.5 py-0.5 text-foreground font-mono">YP_Raksha.exe</code>, and config
									</li>
									<li>
										<code className="rounded border border-border bg-card px-1.5 py-0.5 text-foreground font-mono">
											mac/
										</code>{" "}
										— macOS <code className="rounded border border-border bg-card px-1.5 py-0.5 text-foreground font-mono">YP_Raksha_macOS.zip</code> + Install &amp; Uninstall scripts
									</li>
									<li>
										<code className="rounded border border-border bg-card px-1.5 py-0.5 text-foreground font-mono">
											extension/
										</code>{" "}
										— Unpacked extension files for Chrome, Edge, Brave, Opera, plus .crx and Safari guide
									</li>
									<li>
										<code className="rounded border border-border bg-card px-1.5 py-0.5 text-foreground font-mono">README_INSTRUCTIONS.txt</code> — Complete employee deployment &amp; setup guide
									</li>
								</ul>
							</div>
						</CardContent>
					</Card>
				</TabsContent>

				{/* TAB: AGENT SECURITY TELEMETRY */}
				<TabsContent value="telemetry" className="w-full space-y-6">
					{/* Top Section Filter Cards */}
					<div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3.5">
						<Card
							onClick={() => setTelemetryFilter("active")}
							className={`bg-card border-border cursor-pointer transition-all hover:border-primary/50 ${
								telemetryFilter === "active" ? "ring-2 ring-primary border-primary" : ""
							}`}
						>
							<CardHeader className="p-3.5 pb-1.5">
								<CardDescription className="flex items-center gap-1.5 text-xs">
									<Radio className="h-3.5 w-3.5 text-emerald-400" /> Active Agents
								</CardDescription>
								<CardTitle className="text-2xl font-bold">{telemetryTotals.totalActive} / {telemetryAgentsRaw?.total ?? telemetryAgents.length}</CardTitle>
							</CardHeader>
							<CardContent className="p-3.5 pt-0">
								<p className="text-[11px] text-muted-foreground">Online within 5m · click to filter</p>
							</CardContent>
						</Card>

						<Card
							onClick={() => setTelemetryFilter("allowed")}
							className={`bg-card border-border cursor-pointer transition-all hover:border-emerald-500/50 ${
								telemetryFilter === "allowed" ? "ring-2 ring-emerald-500 border-emerald-500" : ""
							}`}
						>
							<CardHeader className="p-3.5 pb-1.5">
								<CardDescription className="flex items-center gap-1.5 text-xs">
									<CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" /> Allowed Hits
								</CardDescription>
								<CardTitle className="text-2xl font-bold text-emerald-400">{telemetryTotals.totalAllowed}</CardTitle>
							</CardHeader>
							<CardContent className="p-3.5 pt-0">
								<p className="text-[11px] text-muted-foreground">Passed clean</p>
							</CardContent>
						</Card>

						<Card
							onClick={() => setTelemetryFilter("blocked")}
							className={`bg-card border-border cursor-pointer transition-all hover:border-red-500/50 ${
								telemetryFilter === "blocked" ? "ring-2 ring-red-500 border-red-500" : ""
							}`}
						>
							<CardHeader className="p-3.5 pb-1.5">
								<CardDescription className="flex items-center gap-1.5 text-xs">
									<AlertTriangle className="h-3.5 w-3.5 text-red-400" /> Blocked Hits
								</CardDescription>
								<CardTitle className="text-2xl font-bold text-red-400">{telemetryTotals.totalBlocked}</CardTitle>
							</CardHeader>
							<CardContent className="p-3.5 pt-0">
								<p className="text-[11px] text-muted-foreground">Policy violations</p>
							</CardContent>
						</Card>

						<Card
							onClick={() => setTelemetryFilter("warn")}
							className={`bg-card border-border cursor-pointer transition-all hover:border-amber-500/50 ${
								telemetryFilter === "warn" ? "ring-2 ring-amber-500 border-amber-500" : ""
							}`}
						>
							<CardHeader className="p-3.5 pb-1.5">
								<CardDescription className="flex items-center gap-1.5 text-xs">
									<AlertCircle className="h-3.5 w-3.5 text-amber-400" /> Warn Hits
								</CardDescription>
								<CardTitle className="text-2xl font-bold text-amber-400">{telemetryTotals.totalWarn}</CardTitle>
							</CardHeader>
							<CardContent className="p-3.5 pt-0">
								<p className="text-[11px] text-muted-foreground">Warnings issued</p>
							</CardContent>
						</Card>

						<Card
							onClick={() => setTelemetryFilter("redact")}
							className={`bg-card border-border cursor-pointer transition-all hover:border-purple-500/50 ${
								telemetryFilter === "redact" ? "ring-2 ring-purple-500 border-purple-500" : ""
							}`}
						>
							<CardHeader className="p-3.5 pb-1.5">
								<CardDescription className="flex items-center gap-1.5 text-xs">
									<ShieldCheck className="h-3.5 w-3.5 text-purple-400" /> Redact Hits
								</CardDescription>
								<CardTitle className="text-2xl font-bold text-purple-400">{telemetryTotals.totalRedact}</CardTitle>
							</CardHeader>
							<CardContent className="p-3.5 pt-0">
								<p className="text-[11px] text-muted-foreground">Redaction enforcement</p>
							</CardContent>
						</Card>
					</div>

					{/* Main Telemetry Table Card */}
					<Card className="bg-card border-border">
						<CardHeader className="pb-4 border-b border-border px-4">
							<div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
								<div>
									<CardTitle className="text-lg font-bold flex items-center gap-2">
										<Shield className="h-5 w-5 text-primary" /> Guard Insights
									</CardTitle>
									<CardDescription className="text-xs mt-0.5">
										Fleet-wide agents (independent of Agents tab page) with intercept hit counts from recent prompt logs
										{(insightStatsRaw?.totals?.total || 0) > 0
											? ` · counts from full database (${(insightStatsRaw?.totals?.total || 0).toLocaleString()} prompt logs)`
											: (telemetryLogsRaw?.total || 0) > TELEMETRY_LOG_LIMIT
												? ` · counts use latest ${TELEMETRY_LOG_LIMIT.toLocaleString()} of ${(telemetryLogsRaw?.total || 0).toLocaleString()} logs`
												: ""}
									</CardDescription>
								</div>

								{/* Section Filter Buttons & Search Input */}
								<div className="flex items-center gap-2 flex-wrap">
									<div className="relative w-full sm:w-64">
										<Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
										<Input
											placeholder="Search Host, User, IP, MAC..."
											value={telemetrySearch}
											onChange={(e) => setTelemetrySearch(e.target.value)}
											className="pl-8 h-8 text-xs bg-background border-border"
											id="yp-telemetry-filter"
											name="yp-telemetry-filter"
											type="text"
											role="searchbox"
											autoComplete="new-password"
											autoCorrect="off"
											spellCheck={false}
											data-lpignore="true"
											data-1p-ignore="true"
											data-bwignore="true"
											data-form-type="other"
										/>
									</div>

									<div className="flex items-center gap-1 bg-muted/40 p-1 rounded-md border border-border">
										<Button
											size="sm"
											variant="ghost"
											onClick={() => setTelemetryFilter("all")}
											className={`h-6 text-[11px] px-2 ${
												telemetryFilter === "all"
													? "bg-foreground/10 text-foreground hover:bg-foreground/15"
													: "text-muted-foreground hover:text-foreground"
											}`}
										>
											All ({telemetryAgents.length})
										</Button>
										<Button
											size="sm"
											variant="ghost"
											onClick={() => setTelemetryFilter("active")}
											className={`h-6 text-[11px] px-2 ${
												telemetryFilter === "active"
													? "bg-emerald-500/20 text-emerald-300 hover:bg-emerald-500/25 hover:text-emerald-300"
													: "text-emerald-400/80 hover:text-emerald-300 hover:bg-emerald-500/10"
											}`}
										>
											Active
										</Button>
										<Button
											size="sm"
											variant="ghost"
											onClick={() => setTelemetryFilter("allowed")}
											className={`h-6 text-[11px] px-2 ${
												telemetryFilter === "allowed"
													? "bg-emerald-500/20 text-emerald-300 hover:bg-emerald-500/25 hover:text-emerald-300"
													: "text-emerald-400/80 hover:text-emerald-300 hover:bg-emerald-500/10"
											}`}
										>
											Allowed
										</Button>
										<Button
											size="sm"
											variant="ghost"
											onClick={() => setTelemetryFilter("blocked")}
											className={`h-6 text-[11px] px-2 ${
												telemetryFilter === "blocked"
													? "bg-red-500/20 text-red-300 hover:bg-red-500/25 hover:text-red-300"
													: "text-red-400/80 hover:text-red-300 hover:bg-red-500/10"
											}`}
										>
											Blocked
										</Button>
										<Button
											size="sm"
											variant="ghost"
											onClick={() => setTelemetryFilter("warn")}
											className={`h-6 text-[11px] px-2 ${
												telemetryFilter === "warn"
													? "bg-amber-500/20 text-amber-300 hover:bg-amber-500/25 hover:text-amber-300"
													: "text-amber-400/80 hover:text-amber-300 hover:bg-amber-500/10"
											}`}
										>
											Warned
										</Button>
										<Button
											size="sm"
											variant="ghost"
											onClick={() => setTelemetryFilter("redact")}
											className={`h-6 text-[11px] px-2 ${
												telemetryFilter === "redact"
													? "bg-purple-500/20 text-purple-300 hover:bg-purple-500/25 hover:text-purple-300"
													: "text-purple-400/80 hover:text-purple-300 hover:bg-purple-500/10"
											}`}
										>
											Redacted
										</Button>
									</div>
								</div>
							</div>
						</CardHeader>

						<CardContent className="pt-4 p-0">
							{filteredTelemetryAgents.length === 0 ? (
								<div className="p-8 text-center space-y-2">
									<Terminal className="h-8 w-8 text-muted-foreground mx-auto" />
									<p className="text-sm font-medium">No agents match these Guard Insights filters</p>
									<p className="text-xs text-muted-foreground">Try clearing search query or section filters</p>
								</div>
							) : (
								<div className="overflow-x-auto">
									<Table className="w-full text-xs min-w-[1050px]">
										<TableHeader>
											<TableRow className="border-border hover:bg-transparent bg-muted/30">
												<TableHead className="w-[180px] font-semibold">Host / User</TableHead>
												<TableHead className="w-[120px] font-semibold">Host User IP</TableHead>
												<TableHead className="w-[150px] font-semibold">Physical Address (MAC)</TableHead>
												<TableHead className="w-[150px] font-semibold">Transport Name</TableHead>
												<TableHead className="w-[90px] text-center font-semibold text-emerald-400">Allowed</TableHead>
												<TableHead className="w-[90px] text-center font-semibold text-red-400">Blocked</TableHead>
												<TableHead className="w-[90px] text-center font-semibold text-amber-400">Warned</TableHead>
												<TableHead className="w-[90px] text-center font-semibold text-purple-400">Redacted</TableHead>
												<TableHead className="w-[120px] font-semibold">Status</TableHead>
												<TableHead className="w-[80px] text-right font-semibold">Actions</TableHead>
											</TableRow>
										</TableHeader>
										<TableBody>
											{filteredTelemetryAgents.map((item) => {
												const { agent, allowedCount, blockedCount, warnCount, redactCount, isOnline } = item;
												return (
													<TableRow key={agent.id} className="border-border hover:bg-muted/40 transition-colors">
														<TableCell className="font-mono py-3">
															<div className="font-semibold text-foreground truncate max-w-[170px]" title={agent.hostname || "—"}>
																{agent.hostname || "Unknown Host"}
															</div>
															{agent.is_domain_joined ? (
																<div className="text-[11px] text-sky-400 font-medium truncate flex items-center gap-1" title={agent.ad_upn || `${agent.ad_domain}\\${agent.username}`}>
																	<span className="w-1.5 h-1.5 rounded-full bg-emerald-400 inline-block shrink-0" />
																	<span>{agent.ad_upn || `${agent.ad_domain}\\${agent.username}`}</span>
																</div>
															) : (
																<div className="text-[11px] text-muted-foreground truncate" title={agent.username || ""}>
																	{agent.username ? `user: ${agent.username}` : "—"}
																</div>
															)}
														</TableCell>
														<TableCell className="font-mono text-muted-foreground">{agent.ip_address || "—"}</TableCell>
														<TableCell className="font-mono text-xs">
															{agent.mac_address ? (
																<Badge variant="outline" className="font-mono text-[10px] bg-background border-border">
																	{agent.mac_address}
																</Badge>
															) : (
																<span className="text-muted-foreground">—</span>
															)}
														</TableCell>
														<TableCell className="text-muted-foreground">
															<div className="font-medium text-foreground truncate max-w-[140px]">
																{agent.transport_name || (agent.agent_type === "network" ? "Network Proxy" : `${PRODUCT_NAME} Guard`)}
															</div>
															<div className="text-[10px] text-muted-foreground">v{agent.agent_version || "1.0"}</div>
														</TableCell>

														{/* Action Hits */}
														<TableCell className="text-center font-mono">
															<Badge className="bg-emerald-950/80 text-emerald-400 border-emerald-700/60 font-semibold px-2 py-0.5 text-xs">
																{allowedCount}
															</Badge>
														</TableCell>
														<TableCell className="text-center font-mono">
															<Badge
																className={
																	blockedCount > 0
																		? "bg-red-950/80 text-red-400 border-red-700/60 font-bold px-2 py-0.5 text-xs"
																		: "bg-muted/40 text-muted-foreground border-border px-2 py-0.5 text-xs"
																}
															>
																{blockedCount}
															</Badge>
														</TableCell>
														<TableCell className="text-center font-mono">
															<Badge
																className={
																	warnCount > 0
																		? "bg-amber-950/80 text-amber-400 border-amber-700/60 font-semibold px-2 py-0.5 text-xs"
																		: "bg-muted/40 text-muted-foreground border-border px-2 py-0.5 text-xs"
																}
															>
																{warnCount}
															</Badge>
														</TableCell>
														<TableCell className="text-center font-mono">
															<Badge
																className={
																	redactCount > 0
																		? "bg-purple-950/80 text-purple-300 border-purple-700/60 font-semibold px-2 py-0.5 text-xs"
																		: "bg-muted/40 text-muted-foreground border-border px-2 py-0.5 text-xs"
																}
															>
																{redactCount}
															</Badge>
														</TableCell>

														{/* Heartbeat Status */}
														<TableCell>
															<div className="flex items-center gap-1.5">
																<span className={`h-2 w-2 rounded-full shrink-0 ${isOnline ? "bg-emerald-500 animate-pulse" : "bg-zinc-600"}`} />
																<span className={isOnline ? "text-emerald-400 font-medium" : "text-muted-foreground"}>
																	{isOnline ? "Active" : "Offline"}
																</span>
															</div>
															<div className="text-[10px] text-muted-foreground mt-0.5">
																{agent.last_seen_at ? new Date(agent.last_seen_at).toLocaleTimeString() : "—"}
															</div>
														</TableCell>

														{/* Actions */}
														<TableCell className="text-right">
															<div className="flex items-center justify-end gap-1.5">
																<Button
																	variant="outline"
																	size="sm"
																	className="h-7 px-2 text-[11px] gap-1 border-border hover:bg-accent"
																	onClick={() => setSelectedTelemetryAgentId(agent.id)}
																>
																	<Activity className="h-3 w-3 text-primary" /> Inspect
																</Button>
																<DropdownMenu>
																	<DropdownMenuTrigger asChild>
																		<Button
																			variant="ghost"
																			size="sm"
																			className="h-7 w-7 p-0 text-muted-foreground hover:text-foreground hover:bg-muted"
																			title="Agent Options"
																		>
																			<MoreHorizontal className="h-4 w-4" />
																		</Button>
																	</DropdownMenuTrigger>
																	<DropdownMenuContent align="end" className="w-56">
																		<DropdownMenuItem
																			onClick={() =>
																				handleOpenWarningMail(agent, {
																					allowed: allowedCount,
																					blocked: blockedCount,
																					warn: warnCount,
																					redact: redactCount,
																				})
																			}
																			className="gap-2 cursor-pointer text-amber-500 focus:text-amber-400 focus:bg-amber-950/30"
																		>
																			<Mail className="h-3.5 w-3.5" />
																			Send Security Warning Mail
																		</DropdownMenuItem>
																		<DropdownMenuItem
																			onClick={() => setSelectedTelemetryAgentId(agent.id)}
																			className="gap-2 cursor-pointer"
																		>
																			<Activity className="h-3.5 w-3.5 text-primary" />
																			View Intercept Telemetry
																		</DropdownMenuItem>
																	</DropdownMenuContent>
																</DropdownMenu>
															</div>
														</TableCell>
													</TableRow>
												);
											})}
										</TableBody>
									</Table>
								</div>
							)}
						</CardContent>
					</Card>
				</TabsContent>
			</Tabs>

			{/* Agent Telemetry Inspector Dialog */}
			<Dialog open={selectedTelemetryAgentId !== null} onOpenChange={(open) => !open && setSelectedTelemetryAgentId(null)}>
				<DialogContent className="max-w-2xl bg-card border-border text-foreground max-h-[min(90vh,820px)] overflow-hidden flex flex-col no-scrollbar">
					<DialogHeader className="shrink-0">
						<DialogTitle className="flex items-center gap-2 text-base font-semibold">
							<Shield className="h-4 w-4 text-primary" />
							Guard Insights — {selectedTelemetryAgent?.hostname || "Host Agent"}
						</DialogTitle>
						<DialogDescription>
							Hardware identity, Guard version, and recent allow / block / warn / redact activity from this device
						</DialogDescription>
					</DialogHeader>

					{selectedTelemetryAgent && selectedTelemetryItem && (
						<div className="space-y-4 text-xs overflow-y-auto flex-1 min-h-0 pr-1 no-scrollbar">
							<div className="grid grid-cols-2 gap-3">
								<div className="rounded-md border border-border bg-background p-3 space-y-1">
									<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Device &amp; User</p>
									<p className="font-mono text-sm text-foreground font-semibold">
										{selectedTelemetryAgent.hostname || "—"} / {selectedTelemetryAgent.username || "—"}
									</p>
								</div>
								<div className="rounded-md border border-border bg-background p-3 space-y-1">
									<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Host User IP</p>
									<p className="font-mono text-sm text-emerald-400 font-semibold">{selectedTelemetryAgent.ip_address || "—"}</p>
								</div>
							</div>

							<div className="grid grid-cols-2 gap-3">
								<div className="rounded-md border border-border bg-background p-3 space-y-1">
									<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Physical MAC Address</p>
									<p className="font-mono text-xs text-foreground font-medium">{selectedTelemetryAgent.mac_address || "—"}</p>
								</div>
								<div className="rounded-md border border-border bg-background p-3 space-y-1">
									<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Transport / OS / Version</p>
									<p className="font-mono text-xs text-foreground">
										{selectedTelemetryAgent.transport_name || `${PRODUCT_NAME} Guard`} ({selectedTelemetryAgent.os_version || "OS"})
									</p>
									<p className="font-mono text-xs text-primary font-semibold mt-0.5">
										Guard v{selectedTelemetryAgent.agent_version || "—"}
									</p>
								</div>
							</div>

							<div className="grid grid-cols-4 gap-2">
								<div className="rounded-md border border-border bg-background p-2 text-center">
									<p className="text-[10px] text-muted-foreground uppercase">Allowed</p>
									<p className="text-sm font-bold text-emerald-400">{selectedTelemetryItem.allowedCount}</p>
								</div>
								<div className="rounded-md border border-border bg-background p-2 text-center">
									<p className="text-[10px] text-muted-foreground uppercase">Blocked</p>
									<p className="text-sm font-bold text-red-400">{selectedTelemetryItem.blockedCount}</p>
								</div>
								<div className="rounded-md border border-border bg-background p-2 text-center">
									<p className="text-[10px] text-muted-foreground uppercase">Warned</p>
									<p className="text-sm font-bold text-amber-400">{selectedTelemetryItem.warnCount}</p>
								</div>
								<div className="rounded-md border border-border bg-background p-2 text-center">
									<p className="text-[10px] text-muted-foreground uppercase">Redacted</p>
									<p className="text-sm font-bold text-purple-400">{selectedTelemetryItem.redactCount}</p>
								</div>
							</div>

							<div className="rounded-md border border-border bg-background p-3 space-y-2">
								<div className="flex items-center justify-between gap-2">
									<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">
										Prompt logs ({telemetryDrawerTotal.toLocaleString()})
									</p>
									{telemetryDrawerTotal > TELEMETRY_DRAWER_PAGE ? (
										<div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
											<Button
												variant="outline"
												size="sm"
												className="h-6 px-2 text-[10px]"
												disabled={telemetryDrawerPage === 0 || telemetryDrawerFetching}
												onClick={() => setTelemetryDrawerPage((p) => Math.max(0, p - 1))}
											>
												Prev
											</Button>
											<span className="tabular-nums">
												{telemetryDrawerPage + 1} / {telemetryDrawerPages}
											</span>
											<Button
												variant="outline"
												size="sm"
												className="h-6 px-2 text-[10px]"
												disabled={telemetryDrawerPage + 1 >= telemetryDrawerPages || telemetryDrawerFetching}
												onClick={() => setTelemetryDrawerPage((p) => p + 1)}
											>
												Next
											</Button>
										</div>
									) : null}
								</div>
								{(telemetryDrawerLogs?.logs || []).length === 0 ? (
									<p className="text-muted-foreground py-4 text-center">
										{telemetryDrawerFetching ? "Loading…" : "No prompt logs for this agent yet."}
									</p>
								) : (
									<div className="space-y-2 max-h-[280px] overflow-y-auto no-scrollbar">
										{(telemetryDrawerLogs?.logs || []).map((log) => (
											<div key={log.id} className="rounded border border-border/70 bg-card/50 p-2.5 space-y-1">
												<div className="flex flex-wrap items-center gap-2 justify-between">
													<div className="flex items-center gap-2 min-w-0">
														{getPlatformBadge(log.platform)}
														{logActionBadge(log)}
													</div>
													<span className="text-[10px] text-muted-foreground shrink-0">
														{log.timestamp ? new Date(log.timestamp).toLocaleString() : "—"}
													</span>
												</div>
												<p className="text-[11px] text-foreground/90 line-clamp-2 break-words">
													{((log.user_prompt_full && !log.user_prompt_full.toUpperCase().startsWith("[REDACTED]")) ? log.user_prompt_full : ((log.user_prompt_preview && !log.user_prompt_preview.toUpperCase().startsWith("[REDACTED]")) ? log.user_prompt_preview : (log.user_prompt_full || log.user_prompt_preview || "—")))}
												</p>
												{log.rule_triggered ? (
													<p className="text-[10px] text-muted-foreground truncate">Rule: {log.rule_triggered}</p>
												) : null}
											</div>
										))}
									</div>
								)}
							</div>
						</div>
					)}

					<DialogFooter className="shrink-0">
						<Button variant="outline" size="sm" onClick={() => setSelectedTelemetryAgentId(null)}>
							Close
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>

			{/* Prompt Details — centered modal */}
			<Dialog
				open={!!selectedLog}
				onOpenChange={(open) => {
					if (!open) setSelectedLog(null);
				}}
			>
				<DialogContent
					disableOutsideClick={false}
					className="bg-card border-border text-foreground sm:max-w-2xl w-[calc(100%-2rem)] p-0 gap-0 overflow-hidden flex flex-col max-h-[min(88vh,860px)] no-scrollbar"
				>
					{selectedLog && (
						<>
							<DialogHeader className="px-6 pt-5 pb-4 shrink-0 border-b border-border/70 space-y-1.5 text-left">
								<DialogTitle className="flex flex-wrap items-center gap-2 text-lg pr-8">
									Prompt Details
									{getPlatformBadge(selectedLog.platform)}
								</DialogTitle>
								<DialogDescription className="text-xs">
									Captured {new Date(selectedLog.timestamp).toLocaleString()}
								</DialogDescription>
							</DialogHeader>

							<div className="px-6 py-5 space-y-5 overflow-y-auto flex-1 min-h-0 no-scrollbar">
								<div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
									<div className="rounded-lg border border-border/80 bg-background/60 p-3.5 space-y-1.5">
										<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Action / Status</Label>
										<div className="space-y-1">
											{logActionBadge(selectedLog)}
											{selectedLog.status ? (
												<p className="text-[11px] text-muted-foreground leading-snug">{selectedLog.status}</p>
											) : null}
										</div>
									</div>
									<div className="rounded-lg border border-border/80 bg-background/60 p-3.5 space-y-1.5">
										<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Desktop Name</Label>
										<p className="text-sm font-medium truncate">{selectedLog.agent_hostname || "—"}</p>
										<p className="text-[11px] text-muted-foreground font-mono truncate">
											{selectedLog.agent_id || selectedLog.client_ip || ""}
										</p>
									</div>
									<div className="rounded-lg border border-border/80 bg-background/60 p-3.5 space-y-1.5">
										<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Monitor</Label>
										<div>
											<Badge
												variant="outline"
												className={
													logMonitorLabel(selectedLog) === "App"
														? "text-[11px] border-violet-500/40 bg-violet-500/10 text-violet-300"
														: "text-[11px] border-sky-500/40 bg-sky-500/10 text-sky-300"
												}
											>
												{logMonitorLabel(selectedLog)}
											</Badge>
										</div>
									</div>
								</div>

								{(() => {
									const v = securityVerdictFromLog(selectedLog);
									const tone =
										v.tone === "ok"
											? "border-emerald-800 bg-emerald-950/30 text-emerald-100"
											: v.tone === "bad"
												? "border-red-800 bg-red-950/30 text-red-100"
												: v.tone === "warn"
													? "border-amber-800 bg-amber-950/30 text-amber-100"
													: "border-border bg-background/60 text-foreground";
									return (
										<div className={`rounded-lg border p-3.5 space-y-1 ${tone}`}>
											<p className="text-[11px] uppercase tracking-wide opacity-80">Security analysis</p>
											<p className="text-sm font-semibold">{v.title}</p>
											{v.detail ? <p className="text-xs opacity-90">{v.detail}</p> : null}
										</div>
									);
								})()}

								<div className="rounded-lg border border-border/80 bg-background/60 p-4 space-y-2.5">
									<div className="flex justify-between items-center text-xs font-semibold gap-3">
										<span className="flex items-center gap-1.5 text-purple-300">
											<BrainCircuit className="h-4 w-4 shrink-0" /> Predictive Risk Score
										</span>
										<span
											className={
												(selectedLog.risk_score || 0) >= 70
													? "text-red-400 font-bold"
													: (selectedLog.risk_score || 0) >= 40
														? "text-amber-400"
														: "text-emerald-400"
											}
										>
											{selectedLog.risk_score || 10}% ({selectedLog.predictive_risk || "LOW"})
										</span>
									</div>
									<div className="w-full bg-slate-800 h-2 rounded-full overflow-hidden">
										<div
											className={`h-full rounded-full transition-all ${(selectedLog.risk_score || 0) >= 70
													? "bg-red-500"
													: (selectedLog.risk_score || 0) >= 40
														? "bg-amber-500"
														: "bg-emerald-500"
												}`}
											style={{ width: `${Math.min(100, Math.max(5, selectedLog.risk_score || 10))}%` }}
										/>
									</div>
									<div className="flex flex-wrap justify-between gap-2 text-[11px] text-muted-foreground pt-0.5">
										<span>
											Category: <code className="text-foreground">{selectedLog.predicted_category || "SAFE"}</code>
										</span>
										<span>Threat Level: {selectedLog.predictive_risk || "LOW"}</span>
									</div>
								</div>

								<div className="space-y-2">
									<div className="flex justify-between items-center gap-2">
										<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">
											{isFileUploadLog(selectedLog)
												? "File upload event"
												: isClipboardLog(selectedLog)
													? (isClipboardCopyLog(selectedLog) ? "Clipboard Copy Event" : "Clipboard Paste Event")
													: isDragDropLog(selectedLog)
														? "Drag & Drop Event"
														: isScreenshotLog(selectedLog)
															? "Screen Capture Restriction Event"
															: isDownloadLog(selectedLog)
																? "Download Blocked Event"
																: "Full Intercepted Prompt Text"}
										</Label>
										<Button
											variant="ghost"
											size="sm"
											onClick={() =>
												handleCopyPrompt(
													isFileUploadLog(selectedLog)
														? logFileStatusLine(selectedLog)
														: isClipboardLog(selectedLog)
															? `${isClipboardCopyLog(selectedLog) ? "Clipboard Copy" : "Clipboard Paste"}${logClipboardPromptText(selectedLog) ? ` -- ${logClipboardPromptText(selectedLog)}` : ""}`
															: isDragDropLog(selectedLog)
																? `Drag & Drop${logDragDropPromptText(selectedLog) ? ` -- ${logDragDropPromptText(selectedLog)}` : ""}`
																: isScreenshotLog(selectedLog)
																	? `Screen Capture Restricted${logScreenshotPromptText(selectedLog) ? ` -- ${logScreenshotPromptText(selectedLog)}` : ""}`
																	: isDownloadLog(selectedLog)
																		? `Download Blocked${logDownloadPromptText(selectedLog) ? ` -- ${logDownloadPromptText(selectedLog)}` : ""}`
																		: selectedLog.user_prompt_full,
												)
											}
											className="h-7 text-xs gap-1 shrink-0"
										>
											{copiedPrompt ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
											{copiedPrompt ? "Copied" : "Copy"}
										</Button>
									</div>
									{(() => {
										const dMeta = parseBrowserAiLogMetadata(selectedLog);
										const dOrig = (typeof dMeta.original_prompt === "string" && dMeta.original_prompt.trim()) || (typeof dMeta.prompt === "string" && dMeta.prompt.trim()) || "";
										const dRed = (typeof dMeta.redacted_prompt === "string" && dMeta.redacted_prompt.trim()) || "";
										const fullText = (selectedLog.user_prompt_full && !selectedLog.user_prompt_full.toUpperCase().startsWith("[REDACTED]"))
											? selectedLog.user_prompt_full
											: (dOrig || selectedLog.user_prompt_full || "");

										return (
											<div className="space-y-3">
												<div className="p-3.5 bg-background border border-border rounded-lg font-mono text-xs max-h-52 overflow-y-auto whitespace-pre-wrap leading-relaxed no-scrollbar select-text break-words">
													{isFileUploadLog(selectedLog)
														? logFileStatusLine(selectedLog)
														: isClipboardLog(selectedLog)
															? `${isClipboardCopyLog(selectedLog) ? "Clipboard Copy" : "Clipboard Paste"}${logClipboardPromptText(selectedLog) ? ` -- ${logClipboardPromptText(selectedLog)}` : ""}`
															: isDragDropLog(selectedLog)
																? `Drag & Drop${logDragDropPromptText(selectedLog) ? ` -- ${logDragDropPromptText(selectedLog)}` : ""}`
																: isScreenshotLog(selectedLog)
																	? `Screen Capture Restricted${logScreenshotPromptText(selectedLog) ? ` -- ${logScreenshotPromptText(selectedLog)}` : ""}`
																	: isDownloadLog(selectedLog)
																		? `Download Blocked${logDownloadPromptText(selectedLog) ? ` -- ${logDownloadPromptText(selectedLog)}` : ""}`
																		: fullText}
												</div>
												{(normalizeLogAction(selectedLog.action) === "Redacted" || dRed) && (
													<div className="rounded-lg border border-purple-800/60 bg-purple-950/20 p-3 space-y-1.5">
														<p className="text-[11px] font-semibold text-purple-400 uppercase tracking-wide">
															Redacted Content Sent to AI Provider
														</p>
														<p className="font-mono text-xs text-foreground/90 whitespace-pre-wrap select-text break-words">
															{dRed || "[REDACTED]"}
														</p>
													</div>
												)}
											</div>
										);
									})()}
									{isFileUploadLog(selectedLog) && logExtractedTextFromPrompt(selectedLog) ? (
										<p className="text-[11px] text-muted-foreground">
											Extracted file text is available under <strong className="font-medium text-foreground">View → Extracted text</strong>.
										</p>
									) : null}
								</div>

								{selectedLog.reply_bot_text ? (
									<div className="space-y-2">
										<div className="flex justify-between items-center gap-2">
											<Label className="text-[11px] uppercase tracking-wide text-emerald-400 font-semibold flex items-center gap-1.5">
												<Bot className="h-3.5 w-3.5 text-emerald-400" />
												<span>AI Response / Model Output</span>
												{selectedLog.reply_bot_model ? (
													<span className="text-[10px] text-muted-foreground font-mono">({selectedLog.reply_bot_model})</span>
												) : null}
											</Label>
											<Button
												variant="ghost"
												size="sm"
												onClick={() => handleCopyPrompt(selectedLog.reply_bot_text || "")}
												className="h-7 text-xs gap-1 shrink-0"
											>
												<Copy className="h-3 w-3" />
												Copy Response
											</Button>
										</div>
										<div className="p-3.5 bg-emerald-950/20 border border-emerald-800/40 rounded-lg font-mono text-xs max-h-52 overflow-y-auto whitespace-pre-wrap leading-relaxed no-scrollbar text-foreground">
											{selectedLog.reply_bot_text}
										</div>
									</div>
								) : null}

								{isFileUploadLog(selectedLog) ? (
									<div className="rounded-lg border border-sky-900/50 bg-sky-950/20 p-3.5 flex flex-wrap items-center justify-between gap-3">
										<div className="flex min-w-0 items-center gap-2">
											<Paperclip className="h-4 w-4 shrink-0 text-sky-400" />
											<div className="min-w-0">
												<p className="text-[11px] uppercase tracking-wide text-muted-foreground">Attached file</p>
												<p className="text-sm font-medium truncate">{logAttachmentLabel(selectedLog)}</p>
											</div>
										</div>
										{logHasStoredAttachment(selectedLog) ? (
											<div className="flex items-center gap-2 shrink-0">
												<Button size="sm" variant="outline" className="h-8 gap-1.5" onClick={() => openPdfViewer(selectedLog)}>
													<Eye className="h-3.5 w-3.5" /> View
												</Button>
												<Button size="sm" className="h-8 gap-1.5" onClick={() => downloadPdfAttachment(selectedLog)}>
													<Download className="h-3.5 w-3.5" /> Download
												</Button>
											</div>
										) : (
											<p className="text-xs text-muted-foreground shrink-0 max-w-[14rem] text-right leading-snug">
												{(selectedLog.action || "").toLowerCase() === "blocked"
													? "File bytes not stored — View unavailable for this block event"
													: "Filename logged — file bytes not stored yet"}
											</p>
										)}
									</div>
								) : null}

								<div className="rounded-lg border border-border/80 bg-background/60 p-3.5 space-y-1">
									<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Guard decision (predict)</Label>
									<p className="text-sm font-semibold break-words">{predictReasonLabel(selectedLog)}</p>
									<p className="text-[11px] text-muted-foreground">
										Risk: {selectedLog.predictive_risk || "LOW"}
										{selectedLog.risk_score != null ? ` · score ${selectedLog.risk_score}` : ""}
										{selectedLog.predicted_category ? ` · ${selectedLog.predicted_category}` : ""}
									</p>
								</div>

								{/* Token & Cost Consumption Card */}
								<div className="rounded-lg border border-border/80 bg-background/60 p-3.5 space-y-2.5">
									<div className="flex items-center justify-between">
										<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Token & Cost Consumption</Label>
										<span className="text-xs font-mono font-semibold text-emerald-400">
											{selectedLog.cost != null && selectedLog.cost > 0
												? (selectedLog.cost < 0.0001 ? `$${selectedLog.cost.toFixed(6)}` : `$${selectedLog.cost.toFixed(4)}`)
												: "$0.00"}
										</span>
									</div>
									<div className="grid grid-cols-2 gap-2 pt-1 border-t border-border/50 text-center">
										<div className="p-2 rounded bg-muted/40">
											<div className="text-[10px] text-muted-foreground uppercase font-medium">Input (Prompt)</div>
											<div className="text-sm font-semibold font-mono text-foreground mt-0.5">
												{selectedLog.prompt_tokens ?? selectedLog.est_tokens ?? 0}
											</div>
										</div>
										<div className="p-2 rounded bg-muted/40">
											<div className="text-[10px] text-muted-foreground uppercase font-medium">Total Input Tokens</div>
											<div className="text-sm font-semibold font-mono text-primary mt-0.5">
												{selectedLog.prompt_tokens ?? selectedLog.est_tokens ?? selectedLog.total_tokens ?? 0}
											</div>
										</div>
									</div>
									{selectedLog.audio_duration_sec && selectedLog.audio_duration_sec > 0 ? (
										<div className="flex items-center justify-between px-2.5 py-1.5 rounded bg-amber-500/10 border border-amber-500/20 text-xs">
											<span className="text-amber-400 font-medium flex items-center gap-1.5">
												🎙️ Audio Duration Consumed
											</span>
											<span className="font-mono font-semibold text-amber-300">
												{selectedLog.audio_duration_sec.toFixed(1)}s
											</span>
										</div>
									) : null}
								</div>

								<div className="rounded-lg border border-border/80 bg-background/60 p-3.5 space-y-1">
									<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Violated Rule</Label>
									<p className={`text-sm font-semibold ${selectedLog.rule_triggered && normalizeLogAction(selectedLog.action) !== "Allowed" ? "text-purple-300" : "text-muted-foreground"}`}>
										{normalizeLogAction(selectedLog.action) === "Allowed" && (selectedLog.predicted_category || "").toUpperCase() === "AI_GUARD_BOT_CLEAR"
											? "None (checked —  no violation)"
											: (selectedLog.rule_triggered || "None")}
									</p>
								</div>

								{isFileUploadLog(selectedLog) && logExtractedText(selectedLog) ? (
									<div className="space-y-2">
										<div className="flex items-center justify-between gap-2">
											<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Extracted file text (used for bot check)</Label>
											{logExtractedText(selectedLog).length > 4000 ? (
												<Button
													type="button"
													variant="ghost"
													size="sm"
													className="h-7 text-xs"
													onClick={() => setExtractedTextExpanded((v) => !v)}
												>
													{extractedTextExpanded ? "Show less" : "Show all"}
												</Button>
											) : null}
										</div>
										<pre className="p-3.5 bg-background border border-border rounded-lg font-mono text-[11px] max-h-64 overflow-auto whitespace-pre-wrap break-words no-scrollbar">
											{extractedTextExpanded
												? logExtractedText(selectedLog)
												: logExtractedText(selectedLog).slice(0, 4000)}
										</pre>
									</div>
								) : null}

								{selectedLog.metadata ? (
									<div className="space-y-2">
										<Label className="text-[11px] uppercase tracking-wide text-muted-foreground">Metadata Payload</Label>
										<pre className="p-3.5 bg-background border border-border rounded-lg font-mono text-[11px] max-h-36 overflow-auto no-scrollbar">
											{(() => {
												try {
													return JSON.stringify(JSON.parse(selectedLog.metadata || "{}"), null, 2);
												} catch {
													return selectedLog.metadata;
												}
											})()}
										</pre>
									</div>
								) : null}
							</div>
						</>
					)}
				</DialogContent>
			</Dialog>

			{/* Attachment viewer — centered popup (PDF / image / download others) */}
			<Dialog
				open={!!pdfViewerLog}
				onOpenChange={(open) => {
					if (!open) {
						setPdfViewerLog(null);
						setPdfViewerTab("preview");
						setPdfError("");
						setAttachmentPreviewKind(null);
						setAttachmentPreviewHtml("");
						setAttachmentPreviewText("");
						setAttachmentBlob(null);
						setAttachmentSheets([]);
						setAttachmentSheetIndex(0);
						setAttachmentTruncated(false);
						setAttachmentShowAll(false);
					}
				}}
			>
				<DialogContent
					disableOutsideClick={false}
					className="bg-card border-border text-foreground sm:max-w-4xl w-[calc(100%-2rem)] p-0 gap-0 overflow-hidden flex flex-col max-h-[min(92vh,920px)] no-scrollbar"
				>
					{pdfViewerLog && (
						<>
							<DialogHeader className="px-5 pt-4 pb-3 shrink-0 border-b border-border/70 space-y-1 text-left">
								<DialogTitle className="flex flex-wrap items-center gap-2 text-base pr-8">
									<FileText className="h-4 w-4 text-sky-400" />
									{logAttachmentLabel(pdfViewerLog)}
								</DialogTitle>
								<DialogDescription className="text-xs">
									{pdfViewerLog.platform} · {pdfViewerLog.action || "—"} · Captured{" "}
									{new Date(pdfViewerLog.timestamp).toLocaleString()}
								</DialogDescription>
							</DialogHeader>
							<div className="px-5 py-3 flex flex-wrap items-center gap-2 shrink-0 border-b border-border/50">
								<Button size="sm" className="h-8 gap-1.5" onClick={() => downloadPdfAttachment(pdfViewerLog)} disabled={pdfLoading}>
									<Download className="h-3.5 w-3.5" /> Download
								</Button>
								{attachmentTruncated && attachmentBlob ? (
									<Button
										size="sm"
										variant="outline"
										className="h-8 gap-1.5"
										disabled={pdfLoading}
										onClick={() => reloadAttachmentPreview(true)}
									>
										{pdfLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
										Show all
									</Button>
								) : null}
								{attachmentShowAll ? (
									<Button
										size="sm"
										variant="ghost"
										className="h-8 text-xs"
										disabled={pdfLoading}
										onClick={() => reloadAttachmentPreview(false)}
									>
										Show less
									</Button>
								) : null}
								{attachmentSheets.length > 1 ? (
									<div className="flex flex-wrap items-center gap-1.5">
										{attachmentSheets.map((sheet, idx) => (
											<Button
												key={`${sheet.name}-${idx}`}
												size="sm"
												variant={idx === attachmentSheetIndex ? "secondary" : "outline"}
												className="h-7 text-[11px]"
												onClick={() => {
													setAttachmentSheetIndex(idx);
													setAttachmentPreviewHtml(sheet.html);
												}}
											>
												{sheet.name}
												<span className="opacity-70 ml-1">({sheet.rowCount})</span>
											</Button>
										))}
									</div>
								) : null}
								<div className="flex rounded-md border border-border overflow-hidden ml-auto">
									<Button
										size="sm"
										variant={pdfViewerTab === "preview" ? "default" : "ghost"}
										className="h-8 rounded-none"
										onClick={() => setPdfViewerTab("preview")}
									>
										Preview
									</Button>
									{(isFileUploadLog(pdfViewerLog) || logExtractedText(pdfViewerLog, attachmentPreviewText)) && (
										<Button
											size="sm"
											variant={pdfViewerTab === "extracted" ? "default" : "ghost"}
											className="h-8 rounded-none"
											onClick={() => setPdfViewerTab("extracted")}
										>
											Extracted text
										</Button>
									)}
									<Button
										size="sm"
										variant={pdfViewerTab === "matched" ? "default" : "ghost"}
										className="h-8 rounded-none"
										onClick={() => setPdfViewerTab("matched")}
									>
										Rule matched words
									</Button>
									<Button
										size="sm"
										variant={pdfViewerTab === "details" ? "default" : "ghost"}
										className="h-8 rounded-none"
										onClick={() => setPdfViewerTab("details")}
									>
										Prompt details
									</Button>
								</div>
							</div>
							<div className="flex-1 min-h-0 bg-black/40 flex items-center justify-center p-3 overflow-auto no-scrollbar">
								{pdfViewerTab === "details" ? (
									<div className="w-full max-h-[min(70vh,720px)] overflow-auto rounded-md border border-border bg-background p-4 space-y-3 no-scrollbar">
										<div className="flex flex-wrap items-center justify-between gap-2">
											<p className="text-xs text-muted-foreground">
												{pdfViewerLog.platform} · {pdfViewerLog.action || "—"}
												{pdfViewerLog.rule_triggered ? ` · ${pdfViewerLog.rule_triggered}` : ""}
											</p>
											<Button
												variant="ghost"
												size="sm"
												onClick={() =>
													handleCopyPrompt(
														isFileUploadLog(pdfViewerLog)
															? logFileStatusLine(pdfViewerLog)
															: pdfViewerLog.user_prompt_full || pdfViewerLog.user_prompt_preview || "",
													)
												}
												className="h-7 text-xs gap-1 shrink-0"
											>
												{copiedPrompt ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
												{copiedPrompt ? "Copied" : "Copy"}
											</Button>
										</div>
										<pre className="text-xs font-mono whitespace-pre-wrap leading-relaxed">
											{isFileUploadLog(pdfViewerLog)
												? logFileStatusLine(pdfViewerLog) || "File upload event."
												: pdfViewerLog.user_prompt_full || pdfViewerLog.user_prompt_preview || "No prompt text captured."}
										</pre>
									</div>
								) : pdfViewerTab === "matched" ? (
									<div className="w-full max-h-[min(70vh,720px)] overflow-auto rounded-md border border-border bg-background p-4 space-y-3 no-scrollbar">
										<p className="text-xs text-muted-foreground">
											Exact words/phrases from this file that matched the Guard Rule
											{pdfViewerLog.rule_triggered ? ` (${pdfViewerLog.rule_triggered})` : ""}.
										</p>
										{(() => {
											const extracted = logExtractedText(pdfViewerLog, attachmentPreviewText);
											const mw = logMatchedWordsForView(pdfViewerLog, extracted, rules);
											if (pdfLoading && !extracted && !mw) {
												return <p className="text-sm text-muted-foreground">Loading extracted text…</p>;
											}
											if (!mw) {
												return (
													<div className="space-y-2 text-sm text-muted-foreground">
														{pdfViewerLog.rule_triggered ? (
															<p>
																Blocked/flagged by rule <span className="text-foreground font-medium">{pdfViewerLog.rule_triggered}</span>
																{" — "}matched words could not be reconstructed from Extracted text yet.
															</p>
														) : (
															<p>No Guard Rule matched words for this file.</p>
														)}
														<p className="text-xs">Open the Extracted text tab, then come back here — or re-send with the latest agent so words are stored on the log.</p>
													</div>
												);
											}
											return (
												<div className="space-y-2">
													<p className="text-[11px] uppercase tracking-wide text-muted-foreground">Rule matched words</p>
													<pre className="text-sm font-mono text-foreground break-words whitespace-pre-wrap leading-relaxed">{mw}</pre>
													<Button
														variant="ghost"
														size="sm"
														className="h-7 text-xs gap-1"
														onClick={() => handleCopyPrompt(mw)}
													>
														{copiedPrompt ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
														{copiedPrompt ? "Copied" : "Copy"}
													</Button>
												</div>
											);
										})()}
									</div>
								) : pdfViewerTab === "extracted" ? (
									<div className="w-full max-h-[min(70vh,720px)] overflow-auto rounded-md border border-border bg-background p-4 space-y-2 no-scrollbar">
										<p className="text-xs text-muted-foreground">
											Text extracted from the uploaded file for DLP / rule scanning (not shown in the main log table).
										</p>
										<pre className="text-xs font-mono whitespace-pre-wrap leading-relaxed">
											{logExtractedText(pdfViewerLog, attachmentPreviewText) ||
												(pdfLoading ? "Loading…" : "No text could be extracted from this file.")}
										</pre>
									</div>
								) : pdfLoading ? (
									<p className="text-sm text-muted-foreground">Loading document…</p>
								) : pdfError ? (
									<p className="text-sm text-red-400">{pdfError}</p>
								) : attachmentPreviewKind === "image" && pdfBlobUrl ? (
									<img
										src={pdfBlobUrl}
										alt={logAttachmentLabel(pdfViewerLog)}
										className="max-h-[min(70vh,720px)] max-w-full rounded-md border border-border object-contain bg-black/20"
									/>
								) : attachmentPreviewKind === "pdf" && pdfBlobUrl ? (
									<embed
										title={logAttachmentLabel(pdfViewerLog)}
										src={pdfBlobUrl}
										type="application/pdf"
										className="w-full h-[min(70vh,720px)] rounded-md border border-border bg-neutral-900"
									/>
								) : attachmentPreviewKind === "html" && attachmentPreviewHtml ? (
									<div
										className="w-full max-h-[min(70vh,720px)] overflow-auto rounded-md border border-border bg-background p-4 text-foreground no-scrollbar"
										dangerouslySetInnerHTML={{ __html: attachmentPreviewHtml }}
									/>
								) : attachmentPreviewKind === "text" && attachmentPreviewText ? (
									<pre className="w-full max-h-[min(70vh,720px)] overflow-auto rounded-md border border-border bg-background p-4 text-xs font-mono whitespace-pre-wrap no-scrollbar">
										{attachmentPreviewText}
									</pre>
								) : (
									<div className="text-center space-y-3 p-6">
										<p className="text-sm text-muted-foreground">
											In-browser preview is not available for this file type. Download to open it locally.
										</p>
										<Button size="sm" className="gap-1.5" onClick={() => downloadPdfAttachment(pdfViewerLog)}>
											<Download className="h-3.5 w-3.5" /> Download
										</Button>
									</div>
								)}
							</div>
						</>
					)}
				</DialogContent>
			</Dialog>

			{/* Search Log Inspection Dialog */}
			<Dialog open={selectedSearchLog !== null} onOpenChange={(open) => !open && setSelectedSearchLog(null)}>
				<DialogContent className="max-w-xl bg-card border-border">
					<DialogHeader>
						<DialogTitle className="flex items-center gap-2 text-base font-semibold">
							<Search className="h-4 w-4 text-emerald-400" />
							Search Event Inspection
						</DialogTitle>
						<DialogDescription>
							Detailed telemetry captured from search engine session
						</DialogDescription>
					</DialogHeader>

					{selectedSearchLog && (
						<div className="space-y-4 text-xs">
							{/* Query box */}
							<div className="rounded-md border border-border bg-background p-3 space-y-1">
								<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Search Query / Prompt</p>
								<p className="font-mono text-sm text-foreground font-semibold">
									{selectedSearchLog.query || "[Direct Result Navigation without Query]"}
								</p>
							</div>

							<div className="rounded-md border border-border bg-background p-3 space-y-1">
								<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Clicked Destination Link</p>
								{selectedSearchLog.clicked_url ? (
									<a
										href={selectedSearchLog.clicked_url}
										target="_blank"
										rel="noopener noreferrer"
										className="inline-flex items-center gap-1.5 text-blue-400 hover:underline font-mono text-xs break-all"
									>
										<ExternalLink className="h-3 w-3 shrink-0" />
										{selectedSearchLog.clicked_url}
									</a>
								) : (
									<p className="text-sm text-muted-foreground">—</p>
								)}
							</div>

							{/* Threat Assessment */}
							<div className="grid grid-cols-2 gap-3">
								<div className="rounded-md border border-border bg-background p-3 space-y-1">
									<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Predictive Threat Risk</p>
									<div className="flex items-center gap-2">
										<Badge
											className={
												selectedSearchLog.predictive_risk === "CRITICAL"
													? "bg-red-950/80 text-red-400 border-red-800/80 font-bold"
													: selectedSearchLog.predictive_risk === "HIGH"
														? "bg-amber-950/80 text-amber-400 border-amber-800/80 font-bold"
														: "bg-emerald-950/80 text-emerald-400 border-emerald-800/80"
											}
										>
											{selectedSearchLog.predictive_risk} ({selectedSearchLog.risk_score}%)
										</Badge>
										<span className="text-muted-foreground">{selectedSearchLog.risk_category}</span>
									</div>
								</div>

								<div className="rounded-md border border-border bg-background p-3 space-y-1">
									<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Privacy Mode</p>
									<div>
										{selectedSearchLog.is_incognito ? (
											<Badge className="bg-purple-950/80 text-purple-300 border-purple-800/80 gap-1 font-medium">
												<EyeOff className="h-3 w-3 text-purple-400" /> Incognito / InPrivate Mode
											</Badge>
										) : (
											<Badge variant="outline" className="text-muted-foreground gap-1">
												<Eye className="h-3 w-3" /> Normal Browsing
											</Badge>
										)}
									</div>
								</div>
							</div>

							{/* Technical Details */}
							<div className="rounded-md border border-border bg-background p-3 space-y-2">
								<p className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Technical Metadata</p>
								<div className="grid grid-cols-2 gap-2 text-muted-foreground font-mono text-[11px]">
									<div><span className="text-foreground font-semibold">Engine:</span> {selectedSearchLog.engine}</div>
									<div><span className="text-foreground font-semibold">Browser:</span> {selectedSearchLog.browser}</div>
									<div><span className="text-foreground font-semibold">Client IP:</span> {selectedSearchLog.client_ip}</div>
									<div><span className="text-foreground font-semibold">Desktop Name:</span> {selectedSearchLog.agent_hostname || "Local Endpoint"}</div>
									<div className="col-span-2 break-all"><span className="text-foreground font-semibold">Host:</span> {selectedSearchLog.host}</div>
									<div className="col-span-2"><span className="text-foreground font-semibold">Timestamp:</span> {new Date(selectedSearchLog.timestamp).toLocaleString()}</div>
								</div>
							</div>
						</div>
					)}

					<DialogFooter>
						<Button variant="outline" size="sm" onClick={() => setSelectedSearchLog(null)}>
							Close
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>

			{/* REMOTE UNINSTALL DIALOG (PERMANENT) */}
			<Dialog open={remoteUninstallDialogOpen} onOpenChange={setRemoteUninstallDialogOpen}>
				<DialogContent className="bg-card border-border text-foreground w-[calc(100%-2rem)] sm:max-w-md">
					<DialogHeader>
						<DialogTitle className="flex items-center gap-2 text-base text-red-400">
							<PowerOff className="h-5 w-5 text-red-400" />
							Uninstall Guard (Permanent)
						</DialogTitle>
						<DialogDescription className="text-xs">
							Permanently uninstall {PRODUCT_NAME} Guard from{" "}
							<strong className="text-foreground">{targetAgentToUninstall?.hostname || targetAgentToUninstall?.id}</strong>.
							The laptop will clear PAC/autostart, terminate Guard, and delete the installed EXE from disk on the next heartbeat.
							<span className="block mt-1 text-amber-300">
								(Tip: To temporarily stop monitoring without deleting the app, use <strong>Pause / Turn Off Guard (Standby)</strong> instead.)
							</span>
						</DialogDescription>
					</DialogHeader>

					{remoteUninstallError && (
						<div className="p-3 bg-red-950/60 border border-red-800 text-red-400 rounded-md text-xs">
							{remoteUninstallError}
						</div>
					)}

					{remoteUninstallSuccess && (
						<div className="p-3 bg-emerald-950/60 border border-emerald-800 text-emerald-300 rounded-md text-xs flex items-center gap-2">
							<CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
							{remoteUninstallSuccess}
						</div>
					)}

					{!remoteUninstallSuccess && (
						<div className="space-y-3 py-2">
							<div className="space-y-1.5">
								<div className="flex items-center justify-between">
									<div className="flex items-center gap-1.5">
										<Label className="text-xs">Today&apos;s Daily Uninstall Key</Label>
										<Badge variant="outline" className="text-[10px] py-0 px-1 border-emerald-500/40 text-emerald-400 bg-emerald-500/10">
											24h Rolling
										</Badge>
									</div>
									<button
										type="button"
										onClick={() => setShowRemoteUninstallKey((v) => !v)}
										className="text-[11px] text-muted-foreground hover:text-foreground flex items-center gap-1"
									>
										{showRemoteUninstallKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
										{showRemoteUninstallKey ? "Hide" : "Show"}
									</button>
								</div>
								<Input
									type={showRemoteUninstallKey ? "text" : "password"}
									placeholder={guardKeyLoading ? "Loading Guard key…" : "Today's Guard key or company uninstall key"}
									value={remoteUninstallKey}
									onChange={(e) => setRemoteUninstallKey(e.target.value)}
									disabled={guardKeyLoading}
									className="bg-background border-border text-sm font-mono"
								/>
								<p className="text-[11px] text-muted-foreground">
									{guardKeyHint ||
										"Today's auto-rotating key for this Guard (rotates every 24h). Company uninstall key from Setup also works."}
								</p>
							</div>
						</div>
					)}

					<DialogFooter className="gap-2 sm:gap-0">
						<Button
							variant="outline"
							onClick={() => setRemoteUninstallDialogOpen(false)}
							disabled={isRemoteUninstalling}
						>
							Cancel
						</Button>
						{!remoteUninstallSuccess && (
							<Button
								variant="destructive"
								onClick={handleConfirmRemoteUninstall}
								disabled={isRemoteUninstalling || !remoteUninstallKey.trim()}
								className="gap-2 bg-red-600 hover:bg-red-700 text-white"
							>
								{isRemoteUninstalling ? (
									<Loader2 className="h-4 w-4 animate-spin" />
								) : (
									<PowerOff className="h-4 w-4" />
								)}
								Uninstall Permanently
							</Button>
						)}
					</DialogFooter>
				</DialogContent>
			</Dialog>



			<AgentEmailsDialog
				agent={agentEmailsDialogAgent}
				open={agentEmailsDialogAgent !== null}
				onOpenChange={(open) => {
					if (!open) setAgentEmailsDialogAgent(null);
				}}
			/>

			{/* GUARD AGENT DETAILS & DAILY UNINSTALL KEY DIALOG */}
			<Dialog
				open={selectedAgentDetails !== null}
				onOpenChange={(open) => {
					if (!open) {
						setSelectedAgentDetails(null);
						setContactEmailSuccess("");
						setContactEmailError("");
					}
				}}
			>
				<DialogContent className="bg-card border-border text-foreground w-[calc(100%-2rem)] sm:max-w-xl max-h-[min(90vh,760px)] overflow-y-auto no-scrollbar">
					<DialogHeader>
						<DialogTitle className="flex items-center gap-2 text-base text-foreground font-semibold">
							<ShieldCheck className="h-5 w-5 text-emerald-400" />
							<span>Guard Device Details & Daily Key</span>
							<Badge variant="outline" className="text-[10px] py-0 px-1.5 border-emerald-500/40 text-emerald-400 bg-emerald-500/10">
								100% Encrypted
							</Badge>
						</DialogTitle>
						<DialogDescription className="text-xs">
							View device telemetry, manage employee recipient email (TO MAIL), and inspect today&apos;s 24-hour rotating uninstall key.
						</DialogDescription>
					</DialogHeader>

					{selectedAgentDetails && (
						<div className="space-y-4 py-2 text-xs">
							{/* Device Telemetry Grid */}
							<div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 p-3 rounded-lg bg-muted/40 border border-border">
								<div>
									<span className="text-[10px] uppercase font-semibold text-muted-foreground block">Device / Hostname</span>
									<span className="font-mono text-xs font-semibold text-foreground break-all">
										{selectedAgentDetails.hostname || selectedAgentDetails.id}
									</span>
								</div>
								<div>
									<span className="text-[10px] uppercase font-semibold text-muted-foreground block">Platform / OS</span>
									<span className="inline-flex items-center gap-1 text-xs text-foreground capitalize">
										{selectedAgentDetails.os_version || "—"}
									</span>
								</div>
								<div>
									<span className="text-[10px] uppercase font-semibold text-muted-foreground block">Agent Version</span>
									<span className="font-mono text-xs text-foreground">
										{selectedAgentDetails.agent_version ? `v${selectedAgentDetails.agent_version}` : "—"}
									</span>
								</div>
								<div>
									<span className="text-[10px] uppercase font-semibold text-muted-foreground block">Agent ID</span>
									<span className="font-mono text-[11px] text-muted-foreground truncate block" title={selectedAgentDetails.id}>
										{selectedAgentDetails.id}
									</span>
								</div>
								<div>
									<span className="text-[10px] uppercase font-semibold text-muted-foreground block">Heartbeat Status</span>
									<span className="inline-flex items-center gap-1.5 text-xs font-semibold text-foreground">
										<span className={`h-2 w-2 rounded-full ${selectedAgentDetails.is_online ? "bg-foreground" : "bg-muted-foreground"}`} />
										{selectedAgentDetails.is_online ? "Active" : "Offline"}
									</span>
								</div>
								<div>
									<span className="text-[10px] uppercase font-semibold text-muted-foreground block">Browser Extension</span>
									<span className="font-mono text-xs">
										{(() => {
											const isAgentUninstalled = (selectedAgentDetails.status || "").toLowerCase() === "uninstalled" || selectedAgentDetails.uninstall_requested;
											const es = isAgentUninstalled ? "uninstalled" : (selectedAgentDetails.extension_status || "installed").toLowerCase();
											const liveCopies = extensionCopies(selectedAgentDetails, now);
											if (liveCopies.length >= 2) {
												return <span className="block mt-1"><ExtensionCopiesList agent={selectedAgentDetails} now={now} /></span>;
											}
											if (es === "connected" || liveCopies.length === 1) {
												return (
													<span className="text-foreground font-semibold flex items-center gap-1 mt-0.5">
														<span className="h-1.5 w-1.5 rounded-full bg-foreground" /> Connected
													</span>
												);
											}
											if (es === "installed" || es === "install" || es === "not_installed") {
												return (
													<span className="text-foreground font-medium flex items-center gap-1 mt-0.5">
														<span className="h-1.5 w-1.5 rounded-full bg-foreground" /> Installed
													</span>
												);
											}
											if (es === "uninstalled" || es === "uninstall" || es === "removed") {
												return (
													<span className="text-foreground font-medium flex items-center gap-1 mt-0.5">
														<X className="h-3 w-3 shrink-0 text-foreground" /> Uninstalled
													</span>
												);
											}
											return (
												<span className="text-foreground font-medium flex items-center gap-1 mt-0.5">
													<PowerOff className="h-3 w-3 shrink-0 text-foreground" /> Off
												</span>
											);
										})()}
									</span>
								</div>
								<div>
									<span className="text-[10px] uppercase font-semibold text-muted-foreground block">Last Seen</span>
									<span className="text-[11px] text-muted-foreground">
										{selectedAgentDetails.last_seen_at
											? new Date(selectedAgentDetails.last_seen_at).toLocaleString([], {
													month: "short",
													day: "numeric",
													hour: "2-digit",
													minute: "2-digit",
											  })
											: "Just now"}
									</span>
								</div>
							</div>

							<AgentExtensionStatusHistory agentId={selectedAgentDetails.id} agentType={selectedAgentDetails.agent_type} />

							{/* TODAY'S 24-HOUR ROLLING KEY CARD */}
							<div className="p-4 rounded-xl border border-border bg-muted/20 space-y-3">
								<div className="flex items-center justify-between">
									<div className="flex items-center gap-2">
										<KeyRound className="h-4 w-4 text-foreground" />
										<span className="font-semibold text-sm text-foreground">
											Today&apos;s Daily Uninstall Key
										</span>
									</div>
									<Badge
										variant="outline"
										className="text-[10px] py-0.5 px-2 border-foreground/30 text-foreground bg-muted font-mono"
									>
										24-Hour Rolling
									</Badge>
								</div>

								<p className="text-[11px] text-muted-foreground leading-relaxed">
									This key is mathematically rotated every 24 hours. Required for emergency local uninstallation or command-line guard disablement on this specific laptop.
								</p>

								{/* KEY BOX */}
								<div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 bg-background p-2.5 rounded-lg border border-border">
									<div className="flex-1 font-mono text-sm tracking-wider flex items-center gap-2 px-2 py-1 select-all break-all">
										{agentDetailsKeyLoading ? (
											<span className="text-muted-foreground flex items-center gap-2">
												<Loader2 className="h-4 w-4 animate-spin text-foreground" />
												Fetching today&apos;s rolling key…
											</span>
										) : agentDetailsKey ? (
											showAgentDetailsKey ? (
												<span className="font-bold text-foreground">{agentDetailsKey}</span>
											) : (
									<span className="text-muted-foreground tracking-widest">••••••••••••••••••••••••</span>
											)
										) : (
											<span className="text-muted-foreground italic">No daily key generated yet</span>
										)}
									</div>

									<div className="flex items-center gap-1.5 shrink-0 self-end sm:self-auto">
										<Button
											type="button"
											variant="ghost"
											size="sm"
											className="h-8 px-2 text-xs text-muted-foreground hover:text-foreground"
											onClick={() => setShowAgentDetailsKey((v) => !v)}
											disabled={!agentDetailsKey || agentDetailsKeyLoading}
										>
											{showAgentDetailsKey ? <EyeOff className="h-3.5 w-3.5 mr-1" /> : <Eye className="h-3.5 w-3.5 mr-1" />}
											{showAgentDetailsKey ? "Hide" : "Show"}
										</Button>
										<Button
											type="button"
											variant="secondary"
											size="sm"
											className={`h-8 px-2.5 text-xs gap-1.5 transition-all ${
												agentDetailsKeyCopied
													? "bg-foreground text-background hover:bg-foreground font-medium"
													: "bg-muted text-foreground hover:bg-muted/80 border border-border"
											}`}
											onClick={async () => {
												if (!agentDetailsKey) return;
												await navigator.clipboard.writeText(agentDetailsKey);
												setAgentDetailsKeyCopied(true);
												setTimeout(() => setAgentDetailsKeyCopied(false), 2000);
											}}
											disabled={!agentDetailsKey || agentDetailsKeyLoading}
										>
											{agentDetailsKeyCopied ? (
												<>
													<Check className="h-3.5 w-3.5" />
													Copied
												</>
											) : (
												<>
													<Copy className="h-3.5 w-3.5" />
													Copy Key
												</>
											)}
										</Button>
									</div>
								</div>

								<div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 pt-1 border-t border-border text-[11px] text-muted-foreground">
									<span>
										{agentDetailsKeyRotatedAt ? (
											<>
												Issued:{" "}
												<span className="font-medium text-foreground">
													{new Date(agentDetailsKeyRotatedAt).toLocaleString([], {
														month: "short",
														day: "numeric",
														hour: "2-digit",
														minute: "2-digit",
													})}
												</span>{" "}
												(Auto-rotates daily)
											</>
										) : (
											"Auto-rotates daily (rolling 24-hour validity)"
										)}
									</span>

									<Button
										type="button"
										variant="ghost"
										size="sm"
										className="h-7 px-2 text-[11px] text-foreground hover:text-foreground hover:bg-muted gap-1 ml-auto"
										onClick={handleRotateDetailsKey}
										disabled={isRotatingGuardKey || agentDetailsKeyLoading}
									>
										{isRotatingGuardKey ? (
											<Loader2 className="h-3 w-3 animate-spin" />
										) : (
											<RefreshCw className="h-3 w-3" />
										)}
										Rotate Key Now
									</Button>
								</div>
							</div>

							{/* RECIPIENT TO MAIL (CONTACT EMAIL) CONFIGURATION */}
							<div className="p-4 rounded-xl border border-border bg-card space-y-3">
								<div className="flex items-center justify-between">
									<div className="flex items-center gap-2">
										<Mail className="h-4 w-4 text-foreground" />
										<span className="font-semibold text-sm text-foreground">
											Device Contact Email (TO MAIL)
										</span>
									</div>
									<Badge variant="outline" className="text-[10px] py-0 px-1.5 border-foreground/30 text-foreground bg-muted">
										Security Alerts
									</Badge>
								</div>

								<p className="text-[11px] text-muted-foreground leading-relaxed">
									The registered recipient email address for this device. Security policy warning notifications, compliance alerts, and emergency recovery instructions will be dispatched to this email.
								</p>

								{contactEmailError && (
									<div className="p-2.5 rounded bg-muted border border-border text-foreground text-xs font-medium">
										{contactEmailError}
									</div>
								)}

								{contactEmailSuccess && (
									<div className="p-2.5 rounded bg-muted border border-border text-foreground text-xs flex items-center gap-2 font-medium">
										<CheckCircle2 className="h-4 w-4 shrink-0 text-foreground" />
										{contactEmailSuccess}
									</div>
								)}

								<div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
									<Input
										type="email"
										placeholder="employee.name@company.com"
										value={editingContactEmail}
										onChange={(e) => setEditingContactEmail(e.target.value)}
										className="bg-background border-border text-xs flex-1"
									/>
									<Button
										type="button"
										variant="secondary"
										size="sm"
										className="gap-1.5 shrink-0 bg-foreground text-background hover:bg-foreground/90"
										onClick={() => handleSaveContactEmail()}
										disabled={isUpdatingContactEmail}
									>
										{isUpdatingContactEmail ? (
											<Loader2 className="h-3.5 w-3.5 animate-spin" />
										) : (
											<Save className="h-3.5 w-3.5" />
										)}
										Save Email
									</Button>
									{(selectedAgentDetails.contact_email || "").trim() && (
										<Button
											type="button"
											variant="ghost"
											size="sm"
											className="gap-1.5 shrink-0 text-foreground hover:text-foreground hover:bg-muted"
											onClick={() => handleSaveContactEmail("")}
											disabled={isUpdatingContactEmail}
										>
											<Trash2 className="h-3.5 w-3.5" />
											Remove
										</Button>
									)}
								</div>
								{selectedAgentDetails.contact_email_pinned && (
									<p className="text-[10px] text-muted-foreground">
										Saved by admin — kept permanently (also after Guard reinstall on this laptop) until you edit or remove it.
									</p>
								)}
							</div>
						</div>
					)}

					<DialogFooter className="gap-2 sm:gap-0 pt-2 border-t border-border">
						<Button
							type="button"
							variant="outline"
							onClick={() => {
								setSelectedAgentDetails(null);
								setContactEmailSuccess("");
								setContactEmailError("");
							}}
						>
							Close
						</Button>
						{selectedAgentDetails && (
							<Button
								type="button"
								variant="default"
								className="gap-1.5 bg-amber-600 hover:bg-amber-500 text-white"
								onClick={() => {
									const agent = selectedAgentDetails;
									const tele = telemetryAgents.find((t) => t.agent.id === agent.id);
									const dbStats = (insightStatsRaw?.stats || []).find((st) => st.agent_id === agent.id);
									const stats = tele
										? { allowed: tele.allowedCount, blocked: tele.blockedCount, warn: tele.warnCount, redact: tele.redactCount }
										: {
												allowed: dbStats?.allowed_count ?? 0,
												blocked: dbStats?.blocked_count ?? 0,
												warn: dbStats?.warn_count ?? 0,
												redact: dbStats?.redact_count ?? 0,
											};
									setSelectedAgentDetails(null);
									handleOpenWarningMail(agent, stats);
								}}
							>
								<Send className="h-3.5 w-3.5" />
								Send Warning Mail
							</Button>
						)}
					</DialogFooter>
				</DialogContent>
			</Dialog>

			{/* Send Security Warning Email Dialog */}
			<Dialog open={warningMailTarget !== null} onOpenChange={(open) => !open && setWarningMailTarget(null)}>
				<DialogContent className="max-w-xl bg-card border-border text-foreground max-h-[min(90vh,750px)] overflow-hidden flex flex-col">
					<DialogHeader className="shrink-0">
						<DialogTitle className="flex items-center gap-2 text-base font-semibold">
							<AlertTriangle className="h-4 w-4 text-amber-500" />
							Send Security Warning Mail
						</DialogTitle>
						<DialogDescription>
							Dispatch an official enterprise security policy warning notification to the employee. Uses company SMTP settings configured in Settings &rarr; Security.
						</DialogDescription>
					</DialogHeader>

					{warningMailTarget && (
						<div className="space-y-4 text-xs overflow-y-auto flex-1 min-h-0 pr-1 no-scrollbar">
							{/* SMTP connection status (Settings → Security) */}
							<div
								className={`flex items-start gap-2 p-2.5 rounded-lg border text-[11px] ${
									smtpReady
										? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
										: "bg-amber-500/10 border-amber-500/30 text-amber-400"
								}`}
							>
								{smtpReady ? (
									<>
										<CheckCircle2 className="h-3.5 w-3.5 shrink-0 mt-0.5" />
										<span>
											SMTP connected via Settings → Security
											{smtpConfig?.host ? ` (${smtpConfig.host}${smtpConfig.port ? `:${smtpConfig.port}` : ""})` : ""}.
											Mail will be sent to the recipient below.
										</span>
									</>
								) : (
									<>
										<AlertCircle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
										<span>
											SMTP is not enabled. Open Settings → Security, configure SMTP, enable it, then return here to send the warning report.
										</span>
									</>
								)}
							</div>

							{/* Device Summary Badge */}
							<div className="flex flex-wrap items-center gap-2 p-2.5 rounded-lg bg-muted/40 border border-border">
								<Badge variant="outline" className="border-border bg-card">
									Host: <span className="font-mono font-bold text-foreground ml-1">{warningMailTarget.hostname}</span>
								</Badge>
								<Badge variant="outline" className="border-border bg-card">
									User: <span className="font-mono text-foreground ml-1">{warningMailTarget.username || "—"}</span>
								</Badge>
								<Badge variant="outline" className="border-border bg-card">
									IP: <span className="font-mono text-foreground ml-1">{warningMailTarget.ip_address}</span>
								</Badge>
								{warningMailStats && warningMailStats.blocked > 0 && (
									<Badge className="bg-red-950/80 text-red-400 border-red-800/80 font-bold">
										{warningMailStats.blocked} Blocked
									</Badge>
								)}
								{warningMailStats && warningMailStats.warn > 0 && (
									<Badge className="bg-amber-950/80 text-amber-400 border-amber-800/80 font-semibold">
										{warningMailStats.warn} Warn
									</Badge>
								)}
								{warningMailStats && warningMailStats.redact > 0 && (
									<Badge className="bg-purple-950/80 text-purple-300 border-purple-800/80 font-semibold">
										{warningMailStats.redact} Redact
									</Badge>
								)}
							</div>

							{/* Form fields */}
							<div className="space-y-3">
								<div className="space-y-1.5">
									<Label className="text-xs font-semibold">Recipient Email (To:)</Label>
									<Input
										placeholder="e.g. employee@company.com"
										value={warningMailTo}
										onChange={(e) => setWarningMailTo(e.target.value)}
										className="bg-background border-border text-xs"
									/>
									<p className="text-[11px] text-muted-foreground">
										Mail is delivered to this address using your organization SMTP server.
									</p>
								</div>

								<div className="space-y-1.5">
									<Label className="text-xs font-semibold">Email Subject</Label>
									<Input
										placeholder="Security Warning Subject"
										value={warningMailSubject}
										onChange={(e) => setWarningMailSubject(e.target.value)}
										className="bg-background border-border text-xs"
									/>
								</div>

								<div className="space-y-1.5">
									<Label className="text-xs font-semibold">Warning Report Message</Label>
									<Textarea
										rows={9}
										value={warningMailMessage}
										onChange={(e) => setWarningMailMessage(e.target.value)}
										className="bg-background border-border text-xs leading-relaxed font-mono"
										placeholder="Describe the policy violation and action required by the employee..."
									/>
									<p className="text-[11px] text-muted-foreground">
										Includes device + violation summary report. Sent via Settings → Security SMTP.
									</p>
								</div>

								{warningMailError && (
									<div className="p-3 rounded-md bg-destructive/15 border border-destructive/30 text-destructive text-xs">
										{warningMailError}
									</div>
								)}
							</div>
						</div>
					)}

					<DialogFooter className="gap-2 sm:gap-0 shrink-0 pt-2 border-t border-border">
						<Button
							variant="outline"
							size="sm"
							onClick={() => setWarningMailTarget(null)}
							disabled={isSendingWarningEmail}
							className="text-xs"
						>
							Cancel
						</Button>
						<Button
							variant="default"
							size="sm"
							onClick={handleSendWarningEmail}
							disabled={
								isSendingWarningEmail ||
								!warningMailTo.trim() ||
								!warningMailMessage.trim() ||
								!smtpReady
							}
							className="gap-2 text-xs bg-amber-600 hover:bg-amber-700 text-white font-medium"
						>
							{isSendingWarningEmail ? (
								<Loader2 className="h-3.5 w-3.5 animate-spin" />
							) : (
								<Send className="h-3.5 w-3.5" />
							)}
							Send Security Warning Mail
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>

			{/* Clear Prompt Logs Dialog */}
			<AlertDialog open={clearLogsDialogOpen} onOpenChange={setClearLogsDialogOpen}>
				<AlertDialogContent className="bg-card border-border text-foreground">
					<AlertDialogHeader>
						<AlertDialogTitle className="flex items-center gap-2 text-destructive">
							<Trash2 className="h-5 w-5" /> Clear Prompt Logs
						</AlertDialogTitle>
						<AlertDialogDescription>
							Permanently remove prompt and chat history logs from the database. This action cannot be undone.
						</AlertDialogDescription>
					</AlertDialogHeader>
					<div className="py-2 space-y-2">
						<Label className="text-xs font-medium">Retention / Time Window</Label>
						<Select value={clearLogsRetention} onValueChange={(val: "all" | "1d" | "7d" | "30d") => setClearLogsRetention(val)}>
							<SelectTrigger className="bg-background border-border text-xs">
								<SelectValue />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="all">All Logs (Purge Entire History)</SelectItem>
								<SelectItem value="30d">Older than 30 Days</SelectItem>
								<SelectItem value="7d">Older than 7 Days</SelectItem>
								<SelectItem value="1d">Older than 1 Day (Keep only last 24h)</SelectItem>
							</SelectContent>
						</Select>
					</div>
					<AlertDialogFooter>
						<AlertDialogCancel disabled={isClearingLogs}>Cancel</AlertDialogCancel>
						<AlertDialogAction
							onClick={(e) => {
								e.preventDefault();
								void handleClearLogs();
							}}
							disabled={isClearingLogs}
							className="bg-destructive hover:bg-destructive/90 text-destructive-foreground font-medium"
						>
							{isClearingLogs ? (
								<>
									<Loader2 className="mr-2 h-4 w-4 animate-spin" />
									Clearing...
								</>
							) : (
								"Clear Prompt Logs"
							)}
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>

			{/* Clear Search Logs Dialog */}
			<AlertDialog open={clearSearchLogsDialogOpen} onOpenChange={setClearSearchLogsDialogOpen}>
				<AlertDialogContent className="bg-card border-border text-foreground">
					<AlertDialogHeader>
						<AlertDialogTitle className="flex items-center gap-2 text-destructive">
							<Trash2 className="h-5 w-5" /> Clear Search Logs
						</AlertDialogTitle>
						<AlertDialogDescription>
							Permanently remove recorded search engine queries and visited links from the database. This action cannot be undone.
						</AlertDialogDescription>
					</AlertDialogHeader>
					<div className="py-2 space-y-2">
						<Label className="text-xs font-medium">Retention / Time Window</Label>
						<Select value={clearSearchLogsRetention} onValueChange={(val: "all" | "1d" | "7d" | "30d") => setClearSearchLogsRetention(val)}>
							<SelectTrigger className="bg-background border-border text-xs">
								<SelectValue />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="all">All Logs (Purge Entire History)</SelectItem>
								<SelectItem value="30d">Older than 30 Days</SelectItem>
								<SelectItem value="7d">Older than 7 Days</SelectItem>
								<SelectItem value="1d">Older than 1 Day (Keep only last 24h)</SelectItem>
							</SelectContent>
						</Select>
					</div>
					<AlertDialogFooter>
						<AlertDialogCancel disabled={isClearingSearchLogs}>Cancel</AlertDialogCancel>
						<AlertDialogAction
							onClick={(e) => {
								e.preventDefault();
								void handleClearSearchLogs();
							}}
							disabled={isClearingSearchLogs}
							className="bg-destructive hover:bg-destructive/90 text-destructive-foreground font-medium"
						>
							{isClearingSearchLogs ? (
								<>
									<Loader2 className="mr-2 h-4 w-4 animate-spin" />
									Clearing...
								</>
							) : (
								"Clear Search Logs"
							)}
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>

			{/* Delete Selected Logs Dialog */}
			<AlertDialog
				open={deleteSelectedTarget !== null}
				onOpenChange={(open) => {
					if (!open && !isDeletingSelectedLogs && !isDeletingSelectedSearchLogs) setDeleteSelectedTarget(null);
				}}
			>
				<AlertDialogContent className="bg-card border-border text-foreground">
					<AlertDialogHeader>
						<AlertDialogTitle className="flex items-center gap-2 text-destructive">
							<Trash2 className="h-5 w-5" /> Delete selected {deleteSelectedTarget === "search-logs" ? "search" : "prompt"} logs
						</AlertDialogTitle>
						<AlertDialogDescription>
							{(deleteSelectedTarget === "search-logs" ? selectedSearchLogIds.size : selectedLogIds.size)} selected log
							{(deleteSelectedTarget === "search-logs" ? selectedSearchLogIds.size : selectedLogIds.size) === 1 ? "" : "s"} will be permanently
							removed from the database. This action cannot be undone.
						</AlertDialogDescription>
					</AlertDialogHeader>
					<AlertDialogFooter>
						<AlertDialogCancel disabled={isDeletingSelectedLogs || isDeletingSelectedSearchLogs}>Cancel</AlertDialogCancel>
						<AlertDialogAction
							onClick={(e) => {
								e.preventDefault();
								void handleDeleteSelected();
							}}
							disabled={isDeletingSelectedLogs || isDeletingSelectedSearchLogs}
							className="bg-destructive hover:bg-destructive/90 text-destructive-foreground font-medium"
							data-testid="browser-ai-delete-selected-confirm"
						>
							{isDeletingSelectedLogs || isDeletingSelectedSearchLogs ? (
								<>
									<Loader2 className="mr-2 h-4 w-4 animate-spin" />
									Deleting...
								</>
							) : (
								"Delete"
							)}
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>

			
			{/* Extension Connection History & Lifecycle Logs Popup Modal */}
			<AgentExtensionHistoryModal
				agent={historyAgentModal}
				open={!!historyAgentModal}
				onOpenChange={(open) => !open && setHistoryAgentModal(null)}
			/>

			{/* Generic Confirmation Dialog for safe interactive actions */}
			<AlertDialog
				open={genericConfirmDialog.open}
				onOpenChange={(open) => {
					if (!open) setGenericConfirmDialog((prev) => ({ ...prev, open: false }));
				}}
			>
				<AlertDialogContent className="bg-card border-border text-foreground">
					<AlertDialogHeader>
						<AlertDialogTitle>{genericConfirmDialog.title}</AlertDialogTitle>
						<AlertDialogDescription>{genericConfirmDialog.description}</AlertDialogDescription>
					</AlertDialogHeader>
					<AlertDialogFooter>
						<AlertDialogCancel onClick={() => setGenericConfirmDialog((prev) => ({ ...prev, open: false }))}>
							Cancel
						</AlertDialogCancel>
						<AlertDialogAction
							onClick={async (e) => {
								e.preventDefault();
								await genericConfirmDialog.onConfirm();
								setGenericConfirmDialog((prev) => ({ ...prev, open: false }));
							}}
							className={genericConfirmDialog.isDestructive ? "bg-destructive hover:bg-destructive/90 text-destructive-foreground font-medium" : ""}
						>
							{genericConfirmDialog.actionLabel}
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>
		</div>
	);
}
