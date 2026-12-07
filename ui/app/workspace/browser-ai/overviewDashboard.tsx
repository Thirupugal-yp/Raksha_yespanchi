"use client";

import { useMemo, type ReactNode } from "react";
import {
	Area,
	AreaChart,
	Bar,
	BarChart,
	CartesianGrid,
	ResponsiveContainer,
	Tooltip,
	XAxis,
	YAxis,
} from "recharts";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import type {
	BrowserAIOverviewDashboard,
	BrowserAIUserRank,
} from "@/lib/store/apis/browserAiApi";
import { formatCompactNumber } from "@/lib/utils/numbers";
import { cn } from "@/lib/utils";

export type OverviewWindow = "24h" | "7d" | "30d" | "all";

/** Restrained chart palette — matches Gateway UI tokens, not rainbow dashboard kits. */
const CHART = {
	total: "hsl(var(--foreground))",
	blocked: "hsl(0 72% 51%)",
	redacted: "hsl(32 95% 44%)",
	allowed: "hsl(152 60% 36%)",
	muted: "hsl(var(--muted-foreground))",
	fill: "hsl(var(--primary))",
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
	if (prev <= 0) return { text: "+100%", tone: "text-foreground" };
	const d = Math.round(((curr - prev) / prev) * 100);
	if (d === 0) return { text: "0%", tone: "text-muted-foreground" };
	const sign = d > 0 ? "+" : "";
	return {
		text: `${sign}${d}%`,
		tone: "text-foreground",
	};
}

function ChartEmpty({ label = "No data" }: { label?: string }) {
	return (
		<div className="text-muted-foreground flex h-full min-h-[120px] items-center justify-center text-xs">{label}</div>
	);
}

function StatCard({
	title,
	value,
	hint,
	valueClassName,
	accent,
}: {
	title: string;
	value: ReactNode;
	hint?: string;
	valueClassName?: string;
	/** Optional semantic accent — only used for Blocked. */
	accent?: "blocked";
}) {
	return (
		<Card
			className={cn(
				"shadow-none py-3",
				accent === "blocked" && "border-destructive/40 bg-destructive/5",
			)}
		>
			<CardContent className="px-4 py-0">
				<div
					className={cn(
						"truncate text-xs",
						accent === "blocked" ? "text-destructive" : "text-muted-foreground",
					)}
				>
					{title}
				</div>
				<div className={cn("mt-1 truncate font-mono text-xl font-medium sm:text-2xl", valueClassName)}>{value}</div>
				{hint ? <div className="text-muted-foreground mt-0.5 truncate text-[11px]">{hint}</div> : null}
			</CardContent>
		</Card>
	);
}

function Section({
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
			<CardHeader className="flex flex-row items-center justify-between gap-2 space-y-0 px-4 py-3">
				<CardTitle className="text-sm font-medium">{title}</CardTitle>
				{right ? <div className="text-muted-foreground shrink-0 text-xs">{right}</div> : null}
			</CardHeader>
			<CardContent className="px-4 pb-4 pt-0">{children}</CardContent>
		</Card>
	);
}

function RankRow({
	rank,
	title,
	subtitle,
	value,
	meta,
	valueClassName,
}: {
	rank: number;
	title: string;
	subtitle?: string;
	value: ReactNode;
	meta?: string;
	valueClassName?: string;
}) {
	return (
		<div className="border-border/60 flex items-center gap-3 border-b py-2 last:border-0">
			<span className="text-muted-foreground w-4 shrink-0 font-mono text-[11px] tabular-nums">{rank}</span>
			<div className="min-w-0 flex-1">
				<div className="truncate text-sm font-medium" title={title}>
					{title}
				</div>
				{subtitle ? (
					<div className="text-muted-foreground truncate font-mono text-[11px]" title={subtitle}>
						{subtitle}
					</div>
				) : null}
			</div>
			<div className="shrink-0 text-right">
				<div className={cn("font-mono text-sm font-medium tabular-nums", valueClassName)}>{value}</div>
				{meta ? <div className="text-muted-foreground text-[11px] tabular-nums">{meta}</div> : null}
			</div>
		</div>
	);
}

function UserRankRows({ users, mode }: { users: BrowserAIUserRank[]; mode: "usage" | "risk" }) {
	if (users.length === 0) {
		return <ChartEmpty label={mode === "usage" ? "No users yet" : "No elevated risk"} />;
	}
	return (
		<div>
			{users.map((user, i) => {
				const name = (user.username || user.label || "Unknown").trim();
				const email = (user.email || "").trim();
				const showEmail = email && email.toLowerCase() !== name.toLowerCase();
				const avgRisk = user.avg_risk ?? 0;
				return (
					<RankRow
						key={`${user.agent_id || user.label}-${mode}-${i}`}
						rank={i + 1}
						title={name}
						subtitle={showEmail ? email : undefined}
						value={mode === "usage" ? user.prompts : `${avgRisk}%`}
						meta={`${formatCompactNumber(user.tokens)} tok${(user.high_risk ?? 0) > 0 ? ` · ${user.high_risk} HR` : ""}`}
						valueClassName={mode === "risk" && avgRisk >= 70 ? "text-destructive" : undefined}
					/>
				);
			})}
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

	const actionData = useMemo(
		() => (data?.actions || []).map((a) => ({ name: titleCase(a.name), count: a.count })),
		[data?.actions],
	);

	const categoryData = useMemo(
		() =>
			(data?.categories || [])
				.slice(0, 8)
				.map((c) => ({ name: titleCase(c.name), count: c.count })),
		[data?.categories],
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

	const insights = useMemo(() => {
		const total = data?.total ?? 0;
		const blocked = data?.blocked ?? 0;
		const warned = data?.warned ?? 0;
		const redacted = data?.redacted ?? 0;
		const allowed = data?.allowed ?? Math.max(0, total - blocked - redacted - warned);
		const peak = [...(data?.hourly || [])].sort((a, b) => b.count - a.count)[0];
		const users = data?.unique_users ?? 0;
		const browser = data?.monitors?.find((m) => m.name === "Browser");
		const app = data?.monitors?.find((m) => m.name === "App");
		return {
			blockRate: pct(blocked, total),
			allowRate: pct(allowed, total),
			redactRate: pct(redacted, total),
			peakHour: peak && peak.count > 0 ? `${String(peak.hour).padStart(2, "0")}:00` : "—",
			promptsPerUser: users > 0 ? (total / users).toFixed(1) : "0",
			browserShare: pct(browser?.prompts ?? 0, total),
			appShare: pct(app?.prompts ?? 0, total),
			promptsDelta: deltaPct(total, data?.prev_total ?? 0),
			blockedDelta: deltaPct(blocked, data?.prev_blocked ?? 0),
			riskDelta: deltaPct(data?.high_risk ?? 0, data?.prev_high_risk ?? 0),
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
	const topUsers = (data?.top_users || []).slice(0, 5);
	const topRisk = (data?.top_leakers || []).slice(0, 5);
	const browserMonitor = data?.monitors?.find((m) => m.name === "Browser");
	const appMonitor = data?.monitors?.find((m) => m.name === "App");

	if (loading && !data) {
		return (
			<div className="space-y-4">
				<div className="flex justify-between gap-3">
					<Skeleton className="h-8 w-48" />
					<Skeleton className="h-8 w-56" />
				</div>
				<div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
					{Array.from({ length: 6 }).map((_, i) => (
						<Skeleton key={i} className="h-[72px] w-full" />
					))}
				</div>
				<Skeleton className="h-[240px] w-full" />
			</div>
		);
	}

	const total = data?.total ?? 0;
	const blocked = data?.blocked ?? 0;
	const redacted = data?.redacted ?? 0;
	const highRisk = data?.high_risk ?? 0;
	const tooltipStyle = {
		background: "hsl(var(--card))",
		border: "1px solid hsl(var(--border))",
		borderRadius: 6,
		fontSize: 12,
		color: "hsl(var(--foreground))",
	};

	return (
		<div className="space-y-4">
			{/* Header — same language as Prompt Logs / Targets */}
			<div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
				<div className="min-w-0">
					<h2 className="text-lg font-semibold tracking-tight">Overview</h2>
					<p className="text-muted-foreground text-sm">
						Intercepted prompts, enforcement, and risk for the selected window.
					</p>
				</div>
				<div className="flex shrink-0 items-center gap-2">
					<Select value={window} onValueChange={(v) => onWindowChange(v as OverviewWindow)}>
						<SelectTrigger className="border-border bg-background h-8 w-[7.5rem] text-xs">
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
						<SelectTrigger className="border-border bg-background h-8 w-[9rem] text-xs">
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

			{/* Primary metrics — Logs-style cards */}
			<div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
				<StatCard title="Prompts" value={total} hint={`${insights.allowRate} allowed`} />
				<StatCard
					title="Blocked"
					value={blocked}
					hint={insights.blockRate}
					valueClassName="text-destructive"
					accent="blocked"
				/>
				<StatCard title="Redacted" value={redacted} hint={`${insights.redactRate} of traffic`} />
				<StatCard title="High risk" value={highRisk} hint={`avg ${data?.avg_risk ?? 0}%`} />
				<StatCard
					title="Tokens"
					value={formatCompactNumber(data?.total_tokens ?? 0)}
					hint={formatCost(data?.total_cost ?? 0)}
				/>
				<StatCard
					title="Users"
					value={data?.unique_users ?? 0}
					hint={`${insights.promptsPerUser} prompts / user`}
				/>
			</div>

			{/* Secondary ops strip */}
			<div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
				<StatCard title="Posture" value={insights.posture} hint="0–100 fleet health" />
				<StatCard title="Needs review" value={insights.needsReview} hint="high-risk but allowed" />
				<StatCard title="Sensitive / PII" value={insights.sensitive} hint="confidential / unscanned / PII" />
				<StatCard title="File uploads" value={insights.files} hint={`${insights.filesBlocked} blocked`} />
				<StatCard
					title="Agents online"
					value={data?.agents_online ?? 0}
					hint={`${data?.agents_offline ?? 0} offline · ${insights.extConnected} ext`}
				/>
				<StatCard
					title={data?.has_prior_period ? "Vs prior period" : "Attention"}
					value={
						data?.has_prior_period ? (
							<span className="text-base">
								{insights.promptsDelta.text} prompts
							</span>
						) : (
							insights.lastActivity
						)
					}
					hint={
						data?.has_prior_period
							? `Blocked ${insights.blockedDelta.text} · Risk ${insights.riskDelta.text}`
							: "Last activity"
					}
				/>
			</div>

			{/* Primary chart */}
			<Section
				title="Volume over time"
				right={`${data?.leak_events ?? 0} enforcement signals · peak ${insights.peakHour}`}
			>
				<div className="h-[220px]">
					{volumeData.length === 0 ? (
						<ChartEmpty />
					) : (
						<ResponsiveContainer width="100%" height="100%">
							<AreaChart data={volumeData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
								<defs>
									<linearGradient id="ovTotalFill" x1="0" y1="0" x2="0" y2="1">
										<stop offset="0%" stopColor={CHART.fill} stopOpacity={0.18} />
										<stop offset="100%" stopColor={CHART.fill} stopOpacity={0.02} />
									</linearGradient>
								</defs>
								<CartesianGrid strokeDasharray="3 3" vertical={false} className="stroke-border" />
								<XAxis dataKey="label" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} minTickGap={28} />
								<YAxis
									tick={{ fontSize: 11 }}
									tickLine={false}
									axisLine={false}
									width={36}
									tickFormatter={(v) => formatCompactNumber(Number(v))}
									allowDecimals={false}
								/>
								<Tooltip contentStyle={tooltipStyle} />
								<Area
									type="monotone"
									dataKey="total"
									name="Total"
									stroke={CHART.fill}
									fill="url(#ovTotalFill)"
									strokeWidth={1.75}
								/>
								<Area
									type="monotone"
									dataKey="blocked"
									name="Blocked"
									stroke={CHART.blocked}
									fill="transparent"
									strokeWidth={1.25}
								/>
								<Area
									type="monotone"
									dataKey="redacted"
									name="Redacted"
									stroke={CHART.redacted}
									fill="transparent"
									strokeWidth={1.25}
								/>
							</AreaChart>
						</ResponsiveContainer>
					)}
				</div>
			</Section>

			{/* Monitor + channels + domains */}
			<div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
				<Section title="Monitors" right={`Browser ${insights.browserShare} · App ${insights.appShare}`}>
					<div className="space-y-3">
						{[browserMonitor, appMonitor].filter(Boolean).map((m) =>
							m ? (
								<div key={m.name} className="border-border rounded-md border px-3 py-2.5">
									<div className="flex items-center justify-between gap-2">
										<span className="text-sm font-medium">{m.name}</span>
										<span className="text-muted-foreground font-mono text-xs tabular-nums">
											{pct(m.prompts, total)} traffic
										</span>
									</div>
									<div className="mt-1 flex items-end justify-between gap-2">
										<div className="font-mono text-xl font-medium tabular-nums">{m.prompts}</div>
										<div className="text-muted-foreground text-right text-[11px] leading-tight">
											<div>avg risk {m.avg_risk}%</div>
											<div>{formatCompactNumber(m.tokens)} tok</div>
										</div>
									</div>
									<div className="text-muted-foreground mt-2 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px]">
										<span>{m.blocked} blocked</span>
										<span>{m.redacted} redacted</span>
										<span>{m.high_risk} high-risk</span>
									</div>
								</div>
							) : null,
						)}
						{!browserMonitor && !appMonitor ? <ChartEmpty label="No monitor traffic" /> : null}
					</div>
				</Section>

				<Section title="Channels">
					<div className="h-[180px]">
						{channelData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={channelData} layout="vertical" margin={{ top: 4, right: 12, left: 0, bottom: 0 }}>
									<XAxis type="number" hide />
									<YAxis
										type="category"
										dataKey="name"
										width={84}
										tick={{ fontSize: 11 }}
										tickLine={false}
										axisLine={false}
									/>
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Events" fill={CHART.fill} radius={[0, 2, 2, 0]} barSize={10} />
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Section>

				<Section title="Top domains">
					<div className="h-[180px]">
						{domainData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={domainData} layout="vertical" margin={{ top: 4, right: 12, left: 0, bottom: 0 }}>
									<XAxis type="number" hide />
									<YAxis
										type="category"
										dataKey="name"
										width={108}
										tick={{ fontSize: 11 }}
										tickLine={false}
										axisLine={false}
									/>
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" fill={CHART.fill} radius={[0, 2, 2, 0]} barSize={10} />
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Section>
			</div>

			{/* Risk / hours / actions / platforms */}
			<div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
				<Section title="Risk bands">
					<div className="h-[160px]">
						{riskBandData.every((b) => !b.count) ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={riskBandData} margin={{ top: 4, right: 4, left: -8, bottom: 0 }}>
									<CartesianGrid strokeDasharray="3 3" vertical={false} className="stroke-border" />
									<XAxis dataKey="name" tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
									<YAxis tick={{ fontSize: 11 }} tickLine={false} axisLine={false} width={28} allowDecimals={false} />
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" fill={CHART.fill} radius={[2, 2, 0, 0]} />
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Section>

				<Section title="Hourly pattern" right={`peak ${insights.peakHour}`}>
					<div className="h-[160px]">
						{hourlyData.every((h) => !h.count) ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={hourlyData} margin={{ top: 4, right: 0, left: -12, bottom: 0 }}>
									<XAxis dataKey="label" tick={{ fontSize: 9 }} tickLine={false} axisLine={false} interval={5} />
									<YAxis hide />
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" fill={CHART.fill} radius={[1, 1, 0, 0]} />
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Section>

				<Section title="Actions">
					<div className="space-y-2 pt-1">
						{actionData.length === 0 ? (
							<ChartEmpty />
						) : (
							actionData.map((a) => {
								const share = pct(a.count, total);
								const tone = /block/i.test(a.name)
									? "text-destructive"
									: /redact|warn/i.test(a.name)
										? "text-foreground"
										: "text-foreground";
								return (
									<div key={a.name} className="flex items-center justify-between gap-3 text-sm">
										<span className="text-muted-foreground truncate">{a.name}</span>
										<span className={cn("font-mono tabular-nums", tone)}>
											{a.count} <span className="text-muted-foreground">({share})</span>
										</span>
									</div>
								);
							})
						)}
					</div>
				</Section>

				<Section title="Categories">
					<div className="space-y-2 pt-1">
						{categoryData.length === 0 ? (
							<ChartEmpty />
						) : (
							categoryData.map((c) => {
								const share = pct(c.count, total);
								const tone = /confidential|unscanned|verification|leak|secret|pii|policy/i.test(c.name)
									? "text-destructive"
									: "text-foreground";
								return (
									<div key={c.name} className="flex items-center justify-between gap-3 text-sm">
										<span className="text-muted-foreground truncate">{c.name}</span>
										<span className={cn("font-mono tabular-nums", tone)}>
											{c.count} <span className="text-muted-foreground">({share})</span>
										</span>
									</div>
								);
							})
						)}
					</div>
				</Section>

				<Section title="Platforms">
					<div className="h-[160px]">
						{platformData.length === 0 ? (
							<ChartEmpty />
						) : (
							<ResponsiveContainer width="100%" height="100%">
								<BarChart data={platformData} layout="vertical" margin={{ top: 4, right: 12, left: 0, bottom: 0 }}>
									<XAxis type="number" hide />
									<YAxis
										type="category"
										dataKey="name"
										width={72}
										tick={{ fontSize: 11 }}
										tickLine={false}
										axisLine={false}
									/>
									<Tooltip contentStyle={tooltipStyle} />
									<Bar dataKey="count" name="Prompts" fill={CHART.fill} radius={[0, 2, 2, 0]} barSize={10} />
								</BarChart>
							</ResponsiveContainer>
						)}
					</div>
				</Section>
			</div>

			{/* Rankings */}
			<div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
				<Section title="Top policy hits">
					{topRules.length === 0 ? (
						<ChartEmpty label="No rules fired" />
					) : (
						topRules.map((r, i) => (
							<RankRow key={`${r.name}-${i}`} rank={i + 1} title={r.name} value={r.count} />
						))
					)}
				</Section>
				<Section title="Heaviest users">
					<UserRankRows users={topUsers} mode="usage" />
				</Section>
				<Section title="Highest risk users">
					<UserRankRows users={topRisk} mode="risk" />
				</Section>
			</div>
		</div>
	);
}
