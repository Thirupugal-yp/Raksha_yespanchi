"use client";

import { useMemo, type ReactNode } from "react";
import {
	AlertCircle,
	AlertTriangle,
	BrainCircuit,
	Globe,
	Radio,
	ShieldAlert,
	Users,
	Zap,
} from "lucide-react";
import {
	Area,
	AreaChart,
	Bar,
	BarChart,
	CartesianGrid,
	Cell,
	Pie,
	PieChart,
	ResponsiveContainer,
	Tooltip,
	XAxis,
	YAxis,
} from "recharts";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import type {
	BrowserAIMonitorStat,
	BrowserAIOverviewDashboard,
	BrowserAIUserRank,
} from "@/lib/store/apis/browserAiApi";
import { formatCompactNumber } from "@/lib/utils/numbers";
import { cn } from "@/lib/utils";

export type OverviewWindow = "24h" | "7d" | "30d" | "all";

const CHART = {
	allowed: "#10b981",
	blocked: "#ef4444",
	redacted: "#f59e0b",
	total: "#38bdf8",
	muted: "#64748b",
	palette: ["#38bdf8", "#10b981", "#f59e0b", "#ef4444", "#a78bfa", "#22d3ee", "#fb7185", "#84cc16"],
};

const RISK_BAND_COLORS: Record<string, string> = {
	Low: "#10b981",
	Medium: "#f59e0b",
	High: "#f97316",
	Critical: "#ef4444",
};

function formatCost(cost: number): string {
	if (!cost) return "$0";
	if (cost < 0.0001) return `$${cost.toFixed(6)}`;
	if (cost < 0.01) return `$${cost.toFixed(4)}`;
	return `$${cost.toFixed(2)}`;
}

function formatBucketLabel(iso: string, bucketSecs: number): string {
	const d = new Date(iso);
	if (Number.isNaN(d.getTime())) return "";
	if (bucketSecs >= 86400) {
		return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
	}
	return d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false });
}

function titleCase(value: string): string {
	const s = (value || "").trim();
	if (!s) return "Unknown";
	return s
		.split(/[_\s-]+/)
		.map((p) => p.charAt(0).toUpperCase() + p.slice(1).toLowerCase())
		.join(" ");
}

function pct(n: number, d: number): string {
	if (!d) return "0%";
	return `${Math.round((n / d) * 100)}%`;
}

function deltaPct(curr: number, prev: number): { text: string; tone: string } {
	if (prev <= 0 && curr <= 0) return { text: "—", tone: "text-muted-foreground" };
	if (prev <= 0) return { text: "+100%", tone: "text-amber-400" };
	const d = Math.round(((curr - prev) / prev) * 100);
	if (d === 0) return { text: "0%", tone: "text-muted-foreground" };
	const sign = d > 0 ? "+" : "";
	return {
		text: `${sign}${d}%`,
		tone: d > 0 ? "text-amber-400" : "text-emerald-400",
	};
}

function postureTone(score: number): string {
	if (score >= 80) return "text-emerald-400";
	if (score >= 60) return "text-amber-400";
	return "text-red-400";
}

function riskTone(avgRisk: number): string {
	if (avgRisk >= 90) return "text-red-400";
	if (avgRisk >= 70) return "text-orange-400";
	if (avgRisk >= 40) return "text-amber-400";
	return "text-emerald-400";
}

function ChartEmpty({ label = "No data" }: { label?: string }) {
	return <div className="flex h-full min-h-[100px] items-center justify-center text-xs text-muted-foreground">{label}</div>;
}

function MiniCard({
	label,
	value,
	hint,
	valueClassName,
	icon,
}: {
	label: string;
	value: string | number;
	hint?: string;
	valueClassName?: string;
	icon?: ReactNode;
}) {
	return (
		<div className="rounded-md border border-border bg-card px-2.5 py-2 min-w-0">
			<div className="flex items-center gap-1 text-[10px] uppercase tracking-wide text-muted-foreground truncate">
				{icon}
				<span className="truncate">{label}</span>
			</div>
			<div className={cn("mt-0.5 text-xl font-semibold tabular-nums leading-tight", valueClassName)}>{value}</div>
			{hint ? <div className="mt-0.5 text-[10px] text-muted-foreground truncate">{hint}</div> : null}
		</div>
	);
}

function Panel({
	title,
	right,
	children,
	className,
}: {
	title: string;
	right?: ReactNode;
	children: ReactNode;
	className?: string;
}) {
	return (
		<Card className={cn("bg-card border-border shadow-none", className)}>
			<CardHeader className="py-2 px-3 flex flex-row items-center justify-between gap-2 space-y-0">
				<CardTitle className="text-xs font-medium text-foreground">{title}</CardTitle>
				{right}
			</CardHeader>
			<CardContent className="px-3 pb-3 pt-0">{children}</CardContent>
		</Card>
	);
}

function UserRow({ user, mode, rank }: { user: BrowserAIUserRank; mode: "usage" | "risk"; rank: number }) {
	const name = (user.username || user.label || "Unknown").trim();
	const email = (user.email || "").trim();
	const showEmail = email && email.toLowerCase() !== name.toLowerCase();
	const avgRisk = user.avg_risk ?? 0;
	return (
		<div className="flex items-center gap-2 py-1.5 border-b border-border/50 last:border-0 min-w-0">
			<span className="w-4 shrink-0 text-[10px] text-muted-foreground tabular-nums">{rank}</span>
			<div className="min-w-0 flex-1">
				<div className="truncate text-xs font-medium text-foreground" title={name}>
					{name}
				</div>
				{showEmail ? (
					<div className="truncate text-[10px] font-mono text-sky-400/90" title={email}>
						{email}
					</div>
				) : null}
			</div>
			<div className="shrink-0 text-right">
				{mode === "usage" ? (
					<div className="text-xs font-semibold tabular-nums">{user.prompts}</div>
				) : (
					<div className={cn("text-xs font-semibold tabular-nums", riskTone(avgRisk))}>{avgRisk}%</div>
				)}
				<div className="text-[9px] text-muted-foreground tabular-nums">
					{formatCompactNumber(user.tokens)} tok
					{(user.high_risk ?? 0) > 0 ? ` · ${user.high_risk} HR` : ""}
				</div>
			</div>
		</div>
	);
}

interface OverviewDashboardProps {
	data?: BrowserAIOverviewDashboard;
	loading?: boolean;
	window: OverviewWindow;
	platform: string;
	platformOptions: Array<{ value: string; label: string }>;
	onWindowChange: (value: OverviewWindow) => void;
	onPlatformChange: (value: string) => void;
}

export function OverviewDashboard({
	data,
	loading,
	window,
	platform,
	platformOptions,
	onWindowChange,
	onPlatformChange,
}: OverviewDashboardProps) {
	const volumeData = useMemo(() => {
		const buckets = data?.volume || [];
		const secs = data?.bucket_secs || 86400;
		return buckets.map((b) => ({
			...b,
			label: formatBucketLabel(b.timestamp, secs),
		}));
	}, [data?.volume, data?.bucket_secs]);

	const hourlyData = useMemo(
		() =>
			(data?.hourly || []).map((h) => ({
				...h,
				label: `${String(h.hour).padStart(2, "0")}`,
			})),
		[data?.hourly],
	);

	const platformData = useMemo(
		() => (data?.platforms || []).slice(0, 6).map((p) => ({ name: titleCase(p.name), count: p.count })),
		[data?.platforms],
	);

	const categoryData = useMemo(
		() => (data?.categories || []).slice(0, 6).map((c) => ({ name: titleCase(c.name), count: c.count })),
		[data?.categories],
	);

	const actionData = useMemo(
		() => (data?.actions || []).map((a) => ({ name: titleCase(a.name), count: a.count })),
		[data?.actions],
	);

	const riskBandData = useMemo(
		() => (data?.risk_bands || []).map((b) => ({ name: b.name, count: b.count })),
		[data?.risk_bands],
	);

	const channelData = useMemo(
		() => (data?.channels || []).map((c) => ({ name: c.name, count: c.count })),
		[data?.channels],
	);

	const domainData = useMemo(
		() => (data?.domains || []).slice(0, 6).map((d) => ({ name: d.name, count: d.count })),
		[data?.domains],
	);

	const monitors = useMemo(() => {
		const list = [...(data?.monitors || [])];
		const order = { Browser: 0, App: 1 } as Record<string, number>;
		list.sort((a, b) => (order[a.name] ?? 9) - (order[b.name] ?? 9));
		return list;
	}, [data?.monitors]);

	const insights = useMemo(() => {
		const total = data?.total ?? 0;
		const blocked = data?.blocked ?? 0;
		const warned = data?.warned ?? 0;
		const redacted = data?.redacted ?? 0;
		const allowed = data?.allowed ?? Math.max(0, total - blocked - redacted - warned);
		const peak = [...(data?.hourly || [])].sort((a, b) => b.count - a.count)[0];
		const topPlatform = data?.platforms?.[0];
		const topCategory = (data?.categories || []).find((c) => !/^safe$/i.test(c.name)) || data?.categories?.[0];
		const users = data?.unique_users ?? 0;
		const tokens = data?.total_tokens ?? 0;
		const high = data?.risk_bands?.find((b) => b.name === "High")?.count ?? 0;
		const critical = data?.risk_bands?.find((b) => b.name === "Critical")?.count ?? 0;
		const browser = data?.monitors?.find((m) => m.name === "Browser");
		const app = data?.monitors?.find((m) => m.name === "App");
		const topChannel = data?.channels?.[0];
		const topDomain = data?.domains?.[0];
		const topRule = data?.top_rules?.[0];
		const promptsDelta = deltaPct(total, data?.prev_total ?? 0);
		const blockedDelta = deltaPct(blocked, data?.prev_blocked ?? 0);
		const riskDelta = deltaPct(data?.high_risk ?? 0, data?.prev_high_risk ?? 0);
		return {
			blockRate: pct(blocked, total),
			allowRate: pct(allowed, total),
			redactRate: pct(redacted, total),
			warnRate: pct(warned, total),
			enforcementRate: pct(blocked + redacted + warned, total),
			peakHour: peak && peak.count > 0 ? `${String(peak.hour).padStart(2, "0")}:00` : "—",
			peakCount: peak?.count ?? 0,
			topPlatform: topPlatform ? titleCase(topPlatform.name) : "—",
			topPlatformCount: topPlatform?.count ?? 0,
			topCategory: topCategory ? titleCase(topCategory.name) : "—",
			avgTokensPerUser: users > 0 ? formatCompactNumber(Math.round(tokens / users)) : "0",
			promptsPerUser: users > 0 ? (total / users).toFixed(1) : "0",
			elevated: high + critical,
			browserShare: pct(browser?.prompts ?? 0, total),
			appShare: pct(app?.prompts ?? 0, total),
			topChannel: topChannel?.name || "—",
			topDomain: topDomain?.name || "—",
			topRule: topRule?.name || "—",
			promptsDelta,
			blockedDelta,
			riskDelta,
			posture: data?.posture_score ?? 0,
			needsReview: data?.needs_review ?? 0,
			sensitive: data?.sensitive_events ?? 0,
			files: data?.file_uploads ?? 0,
			filesBlocked: data?.file_blocked ?? 0,
			extConnected: data?.extensions_connected ?? 0,
			lastActivity: data?.last_activity_at
				? new Date(data.last_activity_at).toLocaleString(undefined, {
						month: "short",
						day: "numeric",
						hour: "2-digit",
						minute: "2-digit",
					})
				: "—",
		};
	}, [data]);

	const topRules = (data?.top_rules || []).slice(0, 5);

	function MonitorCard({ m }: { m: BrowserAIMonitorStat }) {
		const isApp = m.name === "App";
		return (
			<div className={cn("rounded-md border px-2.5 py-2 min-w-0", isApp ? "border-violet-500/30 bg-violet-500/5" : "border-sky-500/30 bg-sky-500/5")}>
				<div className="flex items-center justify-between gap-2">
					<span className={cn("text-[10px] uppercase tracking-wide font-medium", isApp ? "text-violet-300" : "text-sky-300")}>
						{m.name} monitor
					</span>
					<span className="text-[10px] text-muted-foreground tabular-nums">
						{pct(m.prompts, data?.total ?? 0)} of traffic
					</span>
				</div>
				<div className="mt-1 flex items-end justify-between gap-2">
					<div className={cn("text-xl font-semibold tabular-nums", isApp ? "text-violet-300" : "text-sky-300")}>{m.prompts}</div>
					<div className="text-right text-[10px] text-muted-foreground leading-tight">
						<div className={riskTone(m.avg_risk)}>avg risk {m.avg_risk}%</div>
						<div>{formatCompactNumber(m.tokens)} tok</div>
					</div>
				</div>
				<div className="mt-1.5 flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] text-muted-foreground">
					<span className="text-red-400">{m.blocked} blocked</span>
					<span className="text-amber-400">{m.redacted} redacted</span>
					<span className="text-orange-400">{m.high_risk} high-risk</span>
				</div>
			</div>
		);
	}

	const topUsers = (data?.top_users || []).slice(0, 5);
	const topRisk = (data?.top_leakers || []).slice(0, 5);

	if (loading && !data) {
		return (
			<div className="space-y-3">
				<Skeleton className="h-9 w-full" />
				<div className="grid grid-cols-4 lg:grid-cols-8 gap-2">
					{Array.from({ length: 8 }).map((_, i) => (
						<Skeleton key={i} className="h-16 w-full" />
					))}
				</div>
				<Skeleton className="h-[280px] w-full" />
			</div>
		);
	}

	const total = data?.total ?? 0;
	const blocked = data?.blocked ?? 0;
	const warned = data?.warned ?? 0;
	const redacted = data?.redacted ?? 0;
	const highRisk = data?.high_risk ?? 0;
	const avgRisk = data?.avg_risk ?? 0;
	const tooltipStyle = {
		background: "hsl(var(--card))",
		border: "1px solid hsl(var(--border))",
		borderRadius: 6,
		fontSize: 11,
	};

	return (
		<div className="space-y-3">
			{/* Toolbar + insight chips — one compact row */}
			<div className="flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between">
				<div className="flex flex-wrap items-center gap-1.5">
					<span className="text-xs font-medium text-foreground mr-1">Overview report</span>
					<Badge variant="outline" className="text-[10px] font-normal h-5">
						Block {insights.blockRate}
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5">
						Allow {insights.allowRate}
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5 text-amber-400 border-amber-500/30">
						Enforce {insights.enforcementRate}
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5">
						Peak {insights.peakHour}
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5">
						Top {insights.topPlatform}
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5">
						{insights.avgTokensPerUser} tok/user
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5 text-orange-400 border-orange-500/30">
						{insights.elevated} elevated risk
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5 text-sky-300 border-sky-500/30">
						Browser {insights.browserShare}
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5 text-violet-300 border-violet-500/30">
						App {insights.appShare}
					</Badge>
					<Badge variant="outline" className="text-[10px] font-normal h-5">
						{insights.topChannel}
					</Badge>
				</div>
				<div className="flex items-center gap-2 shrink-0">
					<Select value={window} onValueChange={(v) => onWindowChange(v as OverviewWindow)}>
						<SelectTrigger className="h-7 w-[6.75rem] text-xs border-border bg-card">
							<SelectValue />
						</SelectTrigger>
						<SelectContent>
							<SelectItem value="24h">Last 24h</SelectItem>
							<SelectItem value="7d">Last 7 days</SelectItem>
							<SelectItem value="30d">Last 30 days</SelectItem>
							<SelectItem value="all">All time</SelectItem>
						</SelectContent>
					</Select>
					<Select value={platform} onValueChange={onPlatformChange}>
						<SelectTrigger className="h-7 w-[8.5rem] text-xs border-border bg-card">
							<SelectValue placeholder="Platform" />
						</SelectTrigger>
						<SelectContent>
							<SelectItem value="all">All platforms</SelectItem>
							{platformOptions.map((opt) => (
								<SelectItem key={opt.value} value={opt.value}>
									{opt.label}
								</SelectItem>
							))}
						</SelectContent>
					</Select>
				</div>
			</div>

			{/* Executive strip — what clients always ask first */}
			<div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2">
				<div className="rounded-md border border-border bg-card px-2.5 py-2">
					<div className="text-[10px] uppercase tracking-wide text-muted-foreground">Posture score</div>
					<div className={cn("text-2xl font-semibold tabular-nums", postureTone(insights.posture))}>{insights.posture}</div>
					<div className="text-[10px] text-muted-foreground">0–100 fleet health</div>
				</div>
				<div className="rounded-md border border-orange-500/30 bg-orange-500/5 px-2.5 py-2">
					<div className="text-[10px] uppercase tracking-wide text-orange-300">Needs review</div>
					<div className="text-2xl font-semibold tabular-nums text-orange-400">{insights.needsReview}</div>
					<div className="text-[10px] text-muted-foreground">high-risk but Allowed</div>
				</div>
				<div className="rounded-md border border-border bg-card px-2.5 py-2">
					<div className="text-[10px] uppercase tracking-wide text-muted-foreground">Sensitive / PII</div>
					<div className="text-2xl font-semibold tabular-nums text-amber-400">{insights.sensitive}</div>
					<div className="text-[10px] text-muted-foreground">secret / leak categories</div>
				</div>
				<div className="rounded-md border border-border bg-card px-2.5 py-2">
					<div className="text-[10px] uppercase tracking-wide text-muted-foreground">File uploads</div>
					<div className="text-2xl font-semibold tabular-nums">{insights.files}</div>
					<div className="text-[10px] text-muted-foreground">{insights.filesBlocked} blocked</div>
				</div>
				<div className="rounded-md border border-border bg-card px-2.5 py-2">
					<div className="text-[10px] uppercase tracking-wide text-muted-foreground">Vs prior period</div>
					<div className="mt-0.5 space-y-0.5 text-[11px]">
						{data?.has_prior_period ? (
							<>
								<div className="flex justify-between gap-2"><span>Prompts</span><span className={cn("tabular-nums font-medium", insights.promptsDelta.tone)}>{insights.promptsDelta.text}</span></div>
								<div className="flex justify-between gap-2"><span>Blocked</span><span className={cn("tabular-nums font-medium", insights.blockedDelta.tone)}>{insights.blockedDelta.text}</span></div>
								<div className="flex justify-between gap-2"><span>High risk</span><span className={cn("tabular-nums font-medium", insights.riskDelta.tone)}>{insights.riskDelta.text}</span></div>
							</>
						) : (
							<div className="text-muted-foreground pt-1">Pick 24h / 7d / 30d for trend</div>
						)}
					</div>
				</div>
				<div className="rounded-md border border-border bg-card px-2.5 py-2">
					<div className="text-[10px] uppercase tracking-wide text-muted-foreground">Attention</div>
					<div className="mt-0.5 space-y-0.5 text-[11px] text-muted-foreground">
						<div className="flex justify-between gap-2"><span>Ext connected</span><span className="tabular-nums text-foreground">{insights.extConnected}</span></div>
						<div className="flex justify-between gap-2"><span>Offline</span><span className="tabular-nums text-foreground">{data?.agents_offline ?? 0}</span></div>
						<div className="flex justify-between gap-2 truncate"><span>Last seen</span><span className="tabular-nums text-foreground truncate">{insights.lastActivity}</span></div>
					</div>
				</div>
			</div>

			{/* Dense KPI strip */}
			<div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2">
				<MiniCard icon={<Globe className="h-3 w-3" />} label="Prompts" value={total} hint="intercepted" />
				<MiniCard
					icon={<AlertCircle className="h-3 w-3 text-amber-400" />}
					label="Redacted"
					value={redacted}
					hint={`${insights.redactRate} · ${warned} warned`}
					valueClassName="text-amber-400"
				/>
				<MiniCard
					icon={<BrainCircuit className="h-3 w-3 text-amber-400" />}
					label="High risk"
					value={highRisk}
					hint={`avg ${avgRisk}%`}
					valueClassName="text-amber-400"
				/>
				<MiniCard
					icon={<AlertTriangle className="h-3 w-3 text-red-400" />}
					label="Blocked"
					value={blocked}
					hint={insights.blockRate}
					valueClassName="text-red-400"
				/>
				<MiniCard
					icon={<Zap className="h-3 w-3 text-sky-400" />}
					label="Tokens"
					value={formatCompactNumber(data?.total_tokens ?? 0)}
					hint={formatCost(data?.total_cost ?? 0)}
					valueClassName="text-sky-400"
				/>
				<MiniCard
					icon={<Users className="h-3 w-3 text-emerald-400" />}
					label="Users"
					value={data?.unique_users ?? 0}
					hint={`${insights.promptsPerUser}/user`}
					valueClassName="text-emerald-400"
				/>
				<MiniCard
					icon={<Radio className="h-3 w-3 text-emerald-400" />}
					label="Online"
					value={data?.agents_online ?? 0}
					hint={`${data?.agents_offline ?? 0} off · ${data?.agents_paused ?? 0} pause`}
					valueClassName="text-emerald-400"
				/>
				<MiniCard
					icon={<ShieldAlert className="h-3 w-3 text-orange-400" />}
					label="Tamper"
					value={data?.agents_tampered ?? 0}
					hint={`${data?.uninstall_attempts ?? 0} uninstall · ${data?.agents_uninstalled ?? 0} gone`}
					valueClassName="text-orange-400"
				/>
			</div>

			{/* Browser vs App + channels + domains */}
			<div className="grid grid-cols-1 lg:grid-cols-12 gap-2">
				<div className="lg:col-span-4 grid grid-cols-2 gap-2">
					{monitors.map((m) => (
						<MonitorCard key={m.name} m={m} />
					))}
				</div>
				<Panel className="lg:col-span-4" title="Channels" right={<span className="text-[10px] text-muted-foreground">how content entered</span>}>
					<div className="h-[88px]">
						{channelData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={channelData} layout="vertical" margin={{ top: 0, right: 8, left: 0, bottom: 0 }}>
									<XAxis type="number" hide />
									<YAxis type="category" dataKey="name" width={78} tick={{ fontSize: 10 }} tickLine={false} axisLine={false} />
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Events" radius={[0, 2, 2, 0]} barSize={8}>
										{channelData.map((_, i) => (
											<Cell key={i} fill={CHART.palette[i % CHART.palette.length]} />
										))}
									</Bar>
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>
				<Panel className="lg:col-span-4" title="Top domains / sites" right={<span className="text-[10px] text-muted-foreground truncate max-w-[8rem]">{insights.topDomain}</span>}>
					<div className="h-[88px]">
						{domainData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={domainData} layout="vertical" margin={{ top: 0, right: 8, left: 0, bottom: 0 }}>
									<XAxis type="number" hide />
									<YAxis type="category" dataKey="name" width={96} tick={{ fontSize: 9 }} tickLine={false} axisLine={false} />
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" fill={CHART.total} radius={[0, 2, 2, 0]} barSize={8} />
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>
			</div>

			{/* Charts row — short heights */}
			<div className="grid grid-cols-1 lg:grid-cols-12 gap-2">
				<Panel
					className="lg:col-span-5"
					title="Volume over time"
					right={
						<span className="text-[10px] text-muted-foreground tabular-nums">{data?.leak_events ?? 0} leak signals</span>
					}
				>
					<div className="h-[140px]">
						{volumeData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<AreaChart data={volumeData} margin={{ top: 4, right: 4, left: -8, bottom: 0 }}>
									<defs>
										<linearGradient id="ovTotal" x1="0" y1="0" x2="0" y2="1">
											<stop offset="0%" stopColor={CHART.total} stopOpacity={0.3} />
											<stop offset="100%" stopColor={CHART.total} stopOpacity={0.02} />
										</linearGradient>
									</defs>
									<CartesianGrid strokeDasharray="3 3" vertical={false} className="stroke-border" />
									<XAxis dataKey="label" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} minTickGap={24} />
									<YAxis
										tick={{ fontSize: 10 }}
										tickLine={false}
										axisLine={false}
										width={32}
										tickFormatter={(v) => formatCompactNumber(Number(v))}
										allowDecimals={false}
									/>
									<Tooltip contentStyle={tooltipStyle} />
									<Area type="monotone" dataKey="total" name="Total" stroke={CHART.total} fill="url(#ovTotal)" strokeWidth={1.5} />
									<Area type="monotone" dataKey="blocked" name="Blocked" stroke={CHART.blocked} fill="transparent" strokeWidth={1.2} />
									<Area type="monotone" dataKey="redacted" name="Redacted" stroke={CHART.redacted} fill="transparent" strokeWidth={1.2} />
								</AreaChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>

				<Panel className="lg:col-span-3" title="Risk bands" right={<span className="text-[10px] text-muted-foreground">incl. Allowed</span>}>
					<div className="h-[140px]">
						{riskBandData.every((b) => !b.count) ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={riskBandData} margin={{ top: 4, right: 4, left: -8, bottom: 0 }}>
									<CartesianGrid strokeDasharray="3 3" vertical={false} className="stroke-border" />
									<XAxis dataKey="name" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} />
									<YAxis tick={{ fontSize: 10 }} tickLine={false} axisLine={false} width={28} allowDecimals={false} />
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" radius={[2, 2, 0, 0]}>
										{riskBandData.map((b) => (
											<Cell key={b.name} fill={RISK_BAND_COLORS[b.name] || CHART.muted} />
										))}
									</Bar>
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>

				<Panel className="lg:col-span-2" title="Hours" right={<span className="text-[10px] text-muted-foreground">peak {insights.peakHour}</span>}>
					<div className="h-[140px]">
						{hourlyData.every((h) => !h.count) ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={hourlyData} margin={{ top: 4, right: 0, left: -12, bottom: 0 }}>
									<XAxis dataKey="label" tick={{ fontSize: 8 }} tickLine={false} axisLine={false} interval={5} />
									<YAxis hide />
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" fill={CHART.total} radius={[1, 1, 0, 0]} />
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>

				<Panel className="lg:col-span-2" title="Actions">
					<div className="h-[140px]">
						{actionData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<PieChart>
									<Pie data={actionData} dataKey="count" nameKey="name" innerRadius={28} outerRadius={48} paddingAngle={2}>
										{actionData.map((a, i) => {
											const key = a.name.toLowerCase();
											const fill = key.includes("block")
												? CHART.blocked
												: key.includes("redact") || key.includes("warn")
													? CHART.redacted
													: key.includes("allow")
														? CHART.allowed
														: CHART.palette[i % CHART.palette.length];
											return <Cell key={a.name} fill={fill} />;
										})}
									</Pie>
									<Tooltip contentStyle={tooltipStyle} />
								</PieChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>
			</div>

			{/* Bottom: platforms / policy hits / users */}
			<div className="grid grid-cols-1 lg:grid-cols-12 gap-2">
				<Panel className="lg:col-span-2" title="Platforms" right={<span className="text-[10px] text-muted-foreground">{insights.topPlatform}</span>}>
					<div className="h-[150px]">
						{platformData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={platformData} layout="vertical" margin={{ top: 0, right: 8, left: 0, bottom: 0 }}>
									<XAxis type="number" hide />
									<YAxis type="category" dataKey="name" width={64} tick={{ fontSize: 9 }} tickLine={false} axisLine={false} />
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" radius={[0, 2, 2, 0]} barSize={8}>
										{platformData.map((_, i) => (
											<Cell key={i} fill={CHART.palette[i % CHART.palette.length]} />
										))}
									</Bar>
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>

				<Panel className="lg:col-span-2" title="Top policy hits" right={<span className="text-[10px] text-muted-foreground truncate max-w-[6rem]">{insights.topRule}</span>}>
					<div className="h-[150px] overflow-hidden">
						{topRules.length === 0 ? (
							<ChartEmpty label="No rules fired" />
						) : (
							topRules.map((r, i) => (
								<div key={`${r.name}-${i}`} className="flex items-center gap-2 py-1 border-b border-border/40 last:border-0 min-w-0">
									<span className="w-3 shrink-0 text-[10px] text-muted-foreground">{i + 1}</span>
									<span className="min-w-0 flex-1 truncate text-[11px] text-foreground" title={r.name}>{r.name}</span>
									<span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">{r.count}</span>
								</div>
							))
						)}
					</div>
				</Panel>

				<Panel className="lg:col-span-2" title="Categories" right={<span className="text-[10px] text-muted-foreground truncate max-w-[6rem]">{insights.topCategory}</span>}>
					<div className="h-[150px]">
						{categoryData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<PieChart>
									<Pie data={categoryData} dataKey="count" nameKey="name" innerRadius={24} outerRadius={42} paddingAngle={2}>
										{categoryData.map((_, i) => (
											<Cell key={i} fill={CHART.palette[i % CHART.palette.length]} />
										))}
									</Pie>
									<Tooltip contentStyle={tooltipStyle} />
								</PieChart>
							</ResponsiveContainer>
						)}
					</div>
				</Panel>

				<Panel className="lg:col-span-3" title="Heaviest users" right={<span className="text-[10px] text-muted-foreground">top 5</span>}>
					<div className="h-[150px] overflow-hidden">
						{topUsers.length === 0 ? (
							<ChartEmpty label="No users yet" />
						) : (
							topUsers.map((u, i) => <UserRow key={`${u.agent_id || u.label}-u-${i}`} user={u} mode="usage" rank={i + 1} />)
						)}
					</div>
				</Panel>

				<Panel className="lg:col-span-3" title="Highest risk users" right={<span className="text-[10px] text-muted-foreground">by risk score</span>}>
					<div className="h-[150px] overflow-hidden">
						{topRisk.length === 0 ? (
							<ChartEmpty label="No elevated risk" />
						) : (
							topRisk.map((u, i) => <UserRow key={`${u.agent_id || u.label}-r-${i}`} user={u} mode="risk" rank={i + 1} />)
						)}
					</div>
				</Panel>
			</div>
		</div>
	);
}
