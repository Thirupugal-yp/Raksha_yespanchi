"use client";

import React, { useMemo, useState } from "react";
import {
	AppWindow,
	Ban,
	MonitorSmartphone,
	Pencil,
	Plus,
	Power,
	Trash2,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import {
	type BrowserTargetApp,
	type BrowserTargetWebsite,
	useCreateBrowserAiTargetAppMutation,
	useDeleteBrowserAiTargetAppMutation,
	useGetBrowserAiTargetAppsQuery,
	useUpdateBrowserAiTargetAppMutation,
} from "@/lib/store/apis/browserAiApi";
import { getErrorMessage } from "@/lib/store";
import { useToast } from "@/hooks/use-toast";
import { normalizeTargetDomain } from "./relatedHosts";
import { rowsVisibleInScope, scopePayloadFromSelection, type BrowserAiScopeSelection } from "./browserAiScope";

export type TargetDesktopAppDef = {
	id: string;
	/** Stable catalog key when loaded from DB. */
	app_key?: string;
	name: string;
	domain: string;
	/** Alternate hosts that map to the same desktop app. */
	aliases?: string[];
	windows_exes?: string[];
	mac_bundle_ids?: string[];
	platform: string;
	description: string;
	builtin?: boolean;
	scope_type?: string;
	scope_id?: string;
	scope_label?: string;
	/** DB row id when loaded from API. */
	db_id?: string;
};

/** Fallback catalog when the API/DB seed is unavailable (matches server builtin seed). */
export const TARGET_DESKTOP_APPS: TargetDesktopAppDef[] = [
	{
		id: "chatgpt-desktop",
		app_key: "chatgpt-desktop",
		name: "ChatGPT Desktop",
		domain: "chatgpt.com",
		aliases: ["chat.openai.com", "openai.com"],
		platform: "chatgpt",
		description: "OpenAI ChatGPT desktop application",
		builtin: true,
	},
	{
		id: "claude-desktop",
		app_key: "claude-desktop",
		name: "Claude Desktop",
		domain: "claude.ai",
		aliases: ["www.claude.ai", "anthropic.com"],
		platform: "claude",
		description: "Anthropic Claude desktop application",
		builtin: true,
	},
	{
		id: "copilot-desktop",
		app_key: "copilot-desktop",
		name: "Copilot Desktop",
		domain: "copilot.microsoft.com",
		aliases: ["copilot.cloud.microsoft", "copilot.com"],
		platform: "copilot",
		description: "Microsoft Copilot desktop application",
		builtin: true,
	},
	{
		id: "gemini-ask",
		app_key: "gemini-ask",
		name: "Gemini App",
		domain: "gemini.google.com",
		aliases: ["bard.google.com"],
		platform: "gemini",
		description: "Google Gemini desktop application",
		builtin: true,
	},
	{
		id: "gemini-ask-chrome",
		app_key: "gemini-ask-chrome",
		name: "Gemini Ask",
		domain: "gemini.google.com",
		aliases: ["bard.google.com"],
		platform: "gemini",
		description: "Ask Gemini side panel in Chrome",
		builtin: true,
	},
];

function appFromDbRow(row: BrowserTargetApp): TargetDesktopAppDef {
	return {
		id: row.app_key || row.id,
		app_key: row.app_key,
		db_id: row.id,
		name: row.name,
		domain: row.domain,
		aliases: row.aliases || [],
		windows_exes: row.windows_exes || [],
		mac_bundle_ids: row.mac_bundle_ids || [],
		platform: row.platform,
		description: row.description || "",
		builtin: !!row.builtin,
		scope_type: row.scope_type,
		scope_id: row.scope_id,
		scope_label: row.scope_label,
	};
}

function appHostSet(app: TargetDesktopAppDef): Set<string> {
	const hosts = [app.domain, ...(app.aliases || [])].map((h) => normalizeTargetDomain(h));
	return new Set(hosts.filter(Boolean));
}

/** Prefer exact primary domain; otherwise first matching alias row in scope. */
export function findTargetForDesktopApp(
	app: TargetDesktopAppDef,
	targets: BrowserTargetWebsite[],
): BrowserTargetWebsite | undefined {
	const hosts = appHostSet(app);
	const primary = normalizeTargetDomain(app.domain);
	const exact = targets.find((t) => normalizeTargetDomain(t.domain) === primary && !t.parent_id);
	if (exact) return exact;
	return targets.find((t) => hosts.has(normalizeTargetDomain(t.domain)) && !t.parent_id);
}

/** Gemini Ask (Chrome side panel) uses its own flags; every other card is a desktop app. */
export const GEMINI_ASK_APP_KEY = "gemini-ask-chrome";
export function isAskPanelApp(app: { app_key?: string; id?: string }): boolean {
	return (app.app_key || app.id) === GEMINI_ASK_APP_KEY;
}
export type DesktopAppFlagUpdates = {
	apps_monitor_enabled?: boolean;
	block_app?: boolean;
	ask_monitor_enabled?: boolean;
	block_ask?: boolean;
};

export type TargetDesktopAppsProps = {
	scopedTargets: BrowserTargetWebsite[];
	scopeLocked: boolean;
	scopeHint?: string;
	governanceScope: BrowserAiScopeSelection;
	onToggleApp: (
		app: TargetDesktopAppDef,
		updates: DesktopAppFlagUpdates,
	) => Promise<void>;
};

type AppFormState = {
	name: string;
	domain: string;
	aliases: string;
	windows_exes: string;
	mac_bundle_ids: string;
	platform: string;
	description: string;
	app_key: string;
};

const emptyForm = (): AppFormState => ({
	name: "",
	domain: "",
	aliases: "",
	windows_exes: "",
	mac_bundle_ids: "",
	platform: "",
	description: "",
	app_key: "",
});

export function TargetDesktopApps({
	scopedTargets,
	scopeLocked,
	scopeHint,
	governanceScope,
	onToggleApp,
}: TargetDesktopAppsProps) {
	const { toast } = useToast();
	const { data, isLoading } = useGetBrowserAiTargetAppsQuery();
	const [createApp, { isLoading: creating }] = useCreateBrowserAiTargetAppMutation();
	const [updateApp, { isLoading: updating }] = useUpdateBrowserAiTargetAppMutation();
	const [deleteApp, { isLoading: deleting }] = useDeleteBrowserAiTargetAppMutation();

	const [dialogOpen, setDialogOpen] = useState(false);
	const [editing, setEditing] = useState<TargetDesktopAppDef | null>(null);
	const [form, setForm] = useState<AppFormState>(emptyForm());

	const catalogPending = isLoading && data === undefined;

	const catalogApps = useMemo(() => {
		// Avoid painting the hardcoded fallback first, then swapping to DB rows
		// (order/count change looks like a format flash on tab open).
		if (catalogPending) return [];
		const rows = data?.apps || [];
		const visible = rowsVisibleInScope(rows, governanceScope, (a) => a.app_key || a.id);
		if (visible.length > 0) {
			return visible.map(appFromDbRow);
		}
		// Fallback only after the query has settled with no visible rows.
		return TARGET_DESKTOP_APPS;
	}, [catalogPending, data?.apps, governanceScope]);

	const cards = useMemo(() => {
		return catalogApps.map((app) => {
			const tgt = findTargetForDesktopApp(app, scopedTargets);
			return {
				app,
				tgt,
				// Each surface has its own flags — website Block (block_site) is a separate setting.
				enabled: isAskPanelApp(app) ? !!tgt?.ask_monitor_enabled : !!tgt?.apps_monitor_enabled,
				blocked: isAskPanelApp(app) ? !!tgt?.block_ask : !!tgt?.block_app,
			};
		});
	}, [catalogApps, scopedTargets]);

	const enabledCount = cards.filter((c) => c.enabled).length;

	const openCreate = () => {
		setEditing(null);
		setForm(emptyForm());
		setDialogOpen(true);
	};

	const openEdit = (app: TargetDesktopAppDef) => {
		setEditing(app);
		setForm({
			name: app.name,
			domain: app.domain,
			aliases: (app.aliases || []).join(", "),
			windows_exes: (app.windows_exes || []).join(", "),
			mac_bundle_ids: (app.mac_bundle_ids || []).join(", "),
			platform: app.platform,
			description: app.description,
			app_key: app.app_key || app.id,
		});
		setDialogOpen(true);
	};

	const saveApp = async () => {
		const splitIds = (s: string) => s.split(/[,;\n]/).map((v) => v.trim()).filter(Boolean);
		const windows_exes = splitIds(form.windows_exes);
		const mac_bundle_ids = splitIds(form.mac_bundle_ids);
		const aliases = form.aliases
			.split(/[,;\n]/)
			.map((s) => s.trim())
			.filter(Boolean);
		const scopeFields = scopePayloadFromSelection(governanceScope);
		try {
			if (editing?.db_id) {
				await updateApp({
					id: editing.db_id,
					updates: {
						name: form.name.trim(),
						domain: form.domain.trim(),
						aliases,
						windows_exes,
						mac_bundle_ids,
						platform: form.platform.trim() || form.domain.trim(),
						description: form.description.trim(),
						app_key: form.app_key.trim() || undefined,
					},
				}).unwrap();
				toast({ title: "App updated" });
			} else {
				await createApp({
					name: form.name.trim(),
					domain: form.domain.trim(),
					aliases,
					windows_exes,
					mac_bundle_ids,
					platform: form.platform.trim() || form.domain.trim(),
					description: form.description.trim(),
					app_key: form.app_key.trim() || undefined,
					...scopeFields,
				}).unwrap();
				toast({ title: "App added to catalog" });
			}
			setDialogOpen(false);
		} catch (e: unknown) {
			toast({
				title: "Could not save app",
				description: getErrorMessage(e) || "Try again",
				variant: "destructive",
			});
		}
	};

	const removeApp = async (app: TargetDesktopAppDef) => {
		if (!app.db_id) {
			toast({
				title: "Catalog not loaded from DB yet",
				description: "Restart the gateway so builtin apps seed, then try again.",
				variant: "destructive",
			});
			return;
		}
		if (!window.confirm(`Remove "${app.name}" from the Target Apps catalog?`)) {
			return;
		}
		try {
			await deleteApp({ id: app.db_id }).unwrap();
			toast({ title: "App removed" });
		} catch (e: unknown) {
			toast({
				title: "Could not delete app",
				description: getErrorMessage(e) || "Try again",
				variant: "destructive",
			});
		}
	};

	return (
		<>
			<Card className="bg-card border-border w-full min-w-0">
				<CardHeader className="px-4">
					<div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-3">
						<div className="min-w-0">
							<CardTitle className="text-lg flex items-center gap-2">
								<MonitorSmartphone className="h-5 w-5 text-muted-foreground" />
								Target Apps {catalogPending ? "" : `(${catalogApps.length})`}
								{catalogPending ? (
									<span className="text-xs font-normal text-muted-foreground">loading…</span>
								) : null}
							</CardTitle>
							<CardDescription>
								Enable Guard monitoring on desktop AI apps, or turn on <strong>Block</strong> to lock the app.
								Catalog rows are stored in the database (create / edit / delete). Enable/Block still syncs to Target
								Websites so the Guard agent keeps working.
								{enabledCount > 0 ? (
									<span className="text-muted-foreground"> — {enabledCount} enabled</span>
								) : null}
							</CardDescription>
						</div>
						<div className="flex items-center gap-2 shrink-0">
							{scopeHint ? (
								<Badge variant="outline" className="text-[10px] font-medium text-muted-foreground">
									{scopeHint}
								</Badge>
							) : null}
							<Button size="sm" variant="outline" onClick={openCreate} disabled={scopeLocked}>
								<Plus className="h-3.5 w-3.5 mr-1" />
								Add app
							</Button>
						</div>
					</div>
				</CardHeader>
				<CardContent className="px-4 pb-4">
					{scopeLocked ? (
						<div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-3 text-xs text-amber-700 dark:text-amber-300">
							Select a user, team, or other entity on the left sidebar first — then enable or block apps for that scope
							only.
						</div>
					) : catalogPending ? (
						<div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3">
							{Array.from({ length: 8 }).map((_, i) => (
								<div
									key={`target-app-skeleton-${i}`}
									className="rounded-lg border border-border bg-muted/20 p-3.5 space-y-3 animate-pulse"
								>
									<div className="flex items-start gap-2.5">
										<div className="mt-0.5 h-9 w-9 shrink-0 rounded-md border border-border bg-muted" />
										<div className="min-w-0 flex-1 space-y-2">
											<div className="h-4 w-2/3 rounded bg-muted" />
											<div className="h-3 w-full rounded bg-muted/80" />
											<div className="h-3 w-1/2 rounded bg-muted/70" />
										</div>
									</div>
									<div className="space-y-2 border-t border-border/60 pt-2">
										<div className="h-8 rounded bg-muted/60" />
										<div className="h-8 rounded bg-muted/60" />
									</div>
								</div>
							))}
						</div>
					) : (
						<div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3">
							{cards.map(({ app, enabled, blocked }) => (
								<div
									key={app.db_id || app.id}
									className={`rounded-lg border p-3.5 space-y-3 transition-colors ${
										blocked
											? "border-red-800/60 bg-red-950/20"
											: enabled
												? "border-emerald-800/50 bg-emerald-950/15"
												: "border-border bg-muted/20"
									}`}
								>
									<div className="flex items-start gap-2.5 min-w-0">
										<div
											className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-md border ${
												blocked
													? "border-red-800/50 bg-red-950/40 text-red-400"
													: enabled
														? "border-emerald-800/40 bg-emerald-950/40 text-emerald-400"
														: "border-border bg-background text-muted-foreground"
											}`}
										>
											<AppWindow className="h-4 w-4" />
										</div>
										<div className="min-w-0 flex-1">
											<div className="flex items-center gap-1.5 flex-wrap">
												<p className="text-sm font-semibold truncate">{app.name}</p>
												{blocked ? (
													<Badge className="bg-red-950/80 text-red-400 border-red-800 text-[10px]">BLOCKED</Badge>
												) : enabled ? (
													<Badge className="bg-emerald-950/80 text-emerald-400 border-emerald-800 text-[10px]">
														ACTIVE
													</Badge>
												) : (
													<Badge variant="outline" className="text-[10px] text-muted-foreground">
														OFF
													</Badge>
												)}
												{app.builtin ? (
													<Badge variant="outline" className="text-[10px] text-muted-foreground">
														built-in
													</Badge>
												) : null}
											</div>
											<p className="text-[11px] text-muted-foreground mt-0.5 line-clamp-2">{app.description}</p>
											<p className="text-[10px] font-mono text-muted-foreground/80 mt-1 truncate" title={app.domain}>
												{app.domain}
											</p>
										</div>
									</div>

									<div className="space-y-2 pt-1 border-t border-border/60">
										<div className="flex items-center justify-between gap-2">
											<div className="flex items-center gap-1.5 min-w-0">
												<Power className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
												<div className="min-w-0">
													<p className="text-xs font-medium">Enable</p>
													<p className="text-[10px] text-muted-foreground truncate">
														{isAskPanelApp(app)
															? enabled ? "Monitoring Chrome Ask panel" : "Ask panel monitoring off"
															: enabled ? "Monitoring desktop app" : "Desktop monitoring off"}
													</p>
												</div>
											</div>
											<Switch
												checked={enabled}
												disabled={scopeLocked}
												onAsyncCheckedChange={(val) => onToggleApp(app, isAskPanelApp(app) ? { ask_monitor_enabled: val } : { apps_monitor_enabled: val })}
											/>
										</div>
										<div className="flex items-center justify-between gap-2">
											<div className="flex items-center gap-1.5 min-w-0">
												<Ban className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
												<div className="min-w-0">
													<p className="text-xs font-medium">Block</p>
													<p className={`text-[10px] truncate ${blocked ? "text-red-400" : "text-muted-foreground"}`}>
														{blocked ? (isAskPanelApp(app) ? "Ask panel locked" : "App locked") : isAskPanelApp(app) ? "Allow Ask panel" : "Allow app"}
													</p>
												</div>
											</div>
											<Switch
												checked={blocked}
												disabled={scopeLocked}
												onAsyncCheckedChange={(val) => onToggleApp(app, isAskPanelApp(app) ? { block_ask: val } : { block_app: val })}
											/>
										</div>
										<div className="flex items-center justify-end gap-1 pt-1">
											<Button
												size="icon"
												variant="ghost"
												className="h-7 w-7"
												onClick={() => openEdit(app)}
												disabled={!app.db_id}
												title="Edit catalog entry"
											>
												<Pencil className="h-3.5 w-3.5" />
											</Button>
											<Button
												size="icon"
												variant="ghost"
												className="h-7 w-7 text-red-400 hover:text-red-300"
												onClick={() => void removeApp(app)}
												disabled={!app.db_id || deleting}
												title="Delete from catalog"
											>
												<Trash2 className="h-3.5 w-3.5" />
											</Button>
										</div>
									</div>
								</div>
							))}
						</div>
					)}
				</CardContent>
			</Card>

			<Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
				<DialogContent className="bg-card border-border text-foreground max-w-lg">
					<DialogHeader>
						<DialogTitle>{editing ? "Edit Target App" : "Add Target App"}</DialogTitle>
						<DialogDescription>
							Catalog entries are stored in the database. Enable/Block still uses Target Website rows for the Guard
							agent.
						</DialogDescription>
					</DialogHeader>
					<div className="space-y-3 py-2">
						<div className="space-y-1.5">
							<Label>Name</Label>
							<Input value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} />
						</div>
						<div className="space-y-1.5">
							<Label>Primary domain</Label>
							<Input value={form.domain} onChange={(e) => setForm((f) => ({ ...f, domain: e.target.value }))} />
						</div>
						<div className="space-y-1.5">
							<Label>Aliases (comma-separated)</Label>
							<Input value={form.aliases} onChange={(e) => setForm((f) => ({ ...f, aliases: e.target.value }))} />
						</div>
					<div className="space-y-2">
						<Label>Windows EXE names</Label>
						<Input placeholder="example.exe, example-helper.exe" value={form.windows_exes} onChange={(e) => setForm((f) => ({ ...f, windows_exes: e.target.value }))} />
					</div>
					<div className="space-y-2">
						<Label>Mac bundle IDs</Label>
						<Input placeholder="com.example.desktop" value={form.mac_bundle_ids} onChange={(e) => setForm((f) => ({ ...f, mac_bundle_ids: e.target.value }))} />
					</div>
						<div className="grid grid-cols-2 gap-3">
							<div className="space-y-1.5">
								<Label>Platform</Label>
								<Input
									value={form.platform}
									onChange={(e) => setForm((f) => ({ ...f, platform: e.target.value }))}
								/>
							</div>
							<div className="space-y-1.5">
								<Label>App key</Label>
								<Input
									value={form.app_key}
									onChange={(e) => setForm((f) => ({ ...f, app_key: e.target.value }))}
									placeholder="auto from name"
								/>
							</div>
						</div>
						<div className="space-y-1.5">
							<Label>Description</Label>
							<Textarea
								value={form.description}
								onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))}
								rows={3}
							/>
						</div>
					</div>
					<DialogFooter>
						<Button variant="outline" onClick={() => setDialogOpen(false)}>
							Cancel
						</Button>
						<Button onClick={() => void saveApp()} disabled={creating || updating || !form.name.trim() || !form.domain.trim()}>
							{editing ? "Save" : "Create"}
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>
		</>
	);
}
