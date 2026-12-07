"use client";

import React, { useMemo } from "react";
import {
	AppWindow,
	Ban,
	MonitorSmartphone,
	Power,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import type { BrowserTargetWebsite } from "@/lib/store/apis/browserAiApi";
import { normalizeTargetDomain } from "./relatedHosts";

export type TargetDesktopAppDef = {
	id: string;
	name: string;
	domain: string;
	/** Alternate hosts that map to the same desktop app. */
	aliases?: string[];
	platform: string;
	description: string;
};

/** Hardcoded desktop AI / IDE apps shown under Target Websites. */
export const TARGET_DESKTOP_APPS: TargetDesktopAppDef[] = [
	{
		id: "chatgpt-desktop",
		name: "ChatGPT Desktop",
		domain: "chatgpt.com",
		aliases: ["chat.openai.com", "openai.com"],
		platform: "chatgpt",
		description: "OpenAI ChatGPT desktop application",
	},
	{
		id: "claude-desktop",
		name: "Claude Desktop",
		domain: "claude.ai",
		aliases: ["www.claude.ai", "anthropic.com"],
		platform: "claude",
		description: "Anthropic Claude desktop application",
	},
	{
		id: "copilot-desktop",
		name: "Copilot Desktop",
		domain: "copilot.microsoft.com",
		aliases: ["copilot.cloud.microsoft", "copilot.com"],
		platform: "copilot",
		description: "Microsoft Copilot desktop application",
	},
	{
		id: "gemini-ask",
		name: "Gemini Ask",
		domain: "gemini.google.com",
		aliases: ["bard.google.com"],
		platform: "gemini",
		description: "Google Gemini Ask desktop application",
	},
	{
		id: "perplexity-desktop",
		name: "Perplexity Desktop",
		domain: "perplexity.ai",
		aliases: ["www.perplexity.ai"],
		platform: "perplexity",
		description: "Perplexity desktop application",
	},
	{
		id: "antigravity",
		name: "Antigravity",
		domain: "cloudcode-pa.googleapis.com",
		aliases: ["daily-cloudcode-pa.googleapis.com"],
		platform: "antigravity",
		description: "Google Antigravity IDE (safe monitor — no TLS break)",
	},
	{
		id: "vscode",
		name: "VS Code",
		domain: "vscode.dev",
		aliases: ["code.visualstudio.com"],
		platform: "vscode",
		description: "Visual Studio Code (safe monitor — no TLS break)",
	},
	{
		id: "cursor",
		name: "Cursor",
		domain: "cursor.com",
		aliases: ["cursor.sh", "cursorapi.com", "anysphere.co", "anysphere.com"],
		platform: "cursor",
		description: "Cursor AI IDE (safe monitor — no TLS break)",
	},
];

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

export type TargetDesktopAppsProps = {
	scopedTargets: BrowserTargetWebsite[];
	scopeLocked: boolean;
	scopeHint?: string;
	onToggleApp: (
		app: TargetDesktopAppDef,
		updates: { apps_monitor_enabled?: boolean; block_site?: boolean },
	) => Promise<void>;
};

export function TargetDesktopApps({
	scopedTargets,
	scopeLocked,
	scopeHint,
	onToggleApp,
}: TargetDesktopAppsProps) {
	const cards = useMemo(() => {
		return TARGET_DESKTOP_APPS.map((app) => {
			const tgt = findTargetForDesktopApp(app, scopedTargets);
			return {
				app,
				tgt,
				enabled: !!tgt?.apps_monitor_enabled,
				blocked: !!tgt?.block_site,
			};
		});
	}, [scopedTargets]);

	const enabledCount = cards.filter((c) => c.enabled).length;

	return (
		<Card className="bg-card border-border w-full min-w-0">
			<CardHeader className="px-4">
				<div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-3">
					<div className="min-w-0">
						<CardTitle className="text-lg flex items-center gap-2">
							<MonitorSmartphone className="h-5 w-5 text-muted-foreground" />
							Target Apps ({TARGET_DESKTOP_APPS.length})
						</CardTitle>
						<CardDescription>
							Enable Guard monitoring on desktop AI apps, or turn on <strong>Block</strong> to lock the app.
							Chat apps use full proxy DLP; IDE apps (Cursor / Antigravity / VS Code) stay error-free.
							{enabledCount > 0 ? (
								<span className="text-muted-foreground"> — {enabledCount} enabled</span>
							) : null}
						</CardDescription>
					</div>
					{scopeHint ? (
						<Badge variant="outline" className="text-[10px] font-medium text-muted-foreground shrink-0">
							{scopeHint}
						</Badge>
					) : null}
				</div>
			</CardHeader>
			<CardContent className="px-4 pb-4">
				{scopeLocked ? (
					<div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-3 text-xs text-amber-700 dark:text-amber-300">
						Select a user, team, or other entity on the left sidebar first — then enable or block apps for that scope only.
					</div>
				) : (
					<div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3">
						{cards.map(({ app, enabled, blocked }) => (
							<div
								key={app.id}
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
													{enabled ? "Monitoring desktop app" : "Desktop monitoring off"}
												</p>
											</div>
										</div>
										<Switch
											checked={enabled}
											disabled={scopeLocked}
											onAsyncCheckedChange={(val) => onToggleApp(app, { apps_monitor_enabled: val })}
										/>
									</div>
									<div className="flex items-center justify-between gap-2">
										<div className="flex items-center gap-1.5 min-w-0">
											<Ban className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
											<div className="min-w-0">
												<p className="text-xs font-medium">Block</p>
												<p className={`text-[10px] truncate ${blocked ? "text-red-400" : "text-muted-foreground"}`}>
													{blocked ? "App locked" : "Allow app"}
												</p>
											</div>
										</div>
										<Switch
											checked={blocked}
											disabled={scopeLocked}
											onAsyncCheckedChange={(val) => onToggleApp(app, { block_site: val })}
										/>
									</div>
								</div>
							</div>
						))}
					</div>
				)}
			</CardContent>
		</Card>
	);
}
