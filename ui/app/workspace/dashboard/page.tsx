import { LogsFilterSidebar } from "@/components/filters/logsFilterSidebar";
import { QueryErrorBanner } from "@/components/queryErrorBanner";
import { DateTimePickerWithRange } from "@/components/ui/datePickerWithRange";
import { ScrollArea } from "@/components/ui/scrollArea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
	type DashboardChartKey,
	resolveChartType,
	useDashboardChartPreferences,
} from "@/lib/hooks/useDashboardChartPreferences";
import { resolveDashboardPollingState, useDashboardPollingPreference } from "@/lib/hooks/useDashboardPollingPreference";
import { useTimezonePreference } from "@/lib/hooks/useTimezonePreference";
import { parseAsSafeArrayOf } from "@/lib/queryParamsParser";
import { baseApi, getErrorMessage, useAppDispatch, useGetMCPAvailableFilterDataQuery, useIsAuthEnabledQuery } from "@/lib/store";
import { RbacOperation, RbacResource, useRbac } from "@enterprise/lib";
import type { LogFilters, MCPToolLogFilters } from "@/lib/types/logs";
import { dateUtils } from "@/lib/types/logs";
import { cn } from "@/lib/utils";
import { getRangeForPeriod, getUnixRangeForPeriod, TIME_PERIODS } from "@/lib/utils/timeRange";
import { useLocation } from "@tanstack/react-router";
import { parseAsBoolean, parseAsInteger, parseAsString, useQueryStates } from "nuqs";
import { useCallback, useMemo, useRef, useState } from "react";
import { Radio, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { type ChartType } from "./components/charts/chartTypeToggle";
import { ModelFilterSelect } from "./components/charts/modelFilterSelect";
import { ExportPopover } from "./components/exportPopover";
import { LogsAutoDeleteControl } from "@/components/logsAutoDeleteControl";
import { type DimensionRankingsTabViewHandle, DimensionRankingsTabView } from "./components/tabViews/dimensionRankingsTabView";
import { type MCPTabViewHandle, MCPTabView } from "./components/tabViews/mcpTabView";
import { type ModelRankingsTabViewHandle, ModelRankingsTabView } from "./components/tabViews/modelRankingsTabView";
import { type OverviewTabViewHandle, OverviewTabView } from "./components/tabViews/overviewTabView";
import { type ProviderUsageTabViewHandle, ProviderUsageTabView } from "./components/tabViews/providerUsageTabView";
import type { DashboardData } from "./utils/exportUtils";

export default function DashboardPage() {
	const { data: authStatus } = useIsAuthEnabledQuery();
	const isAdmin = authStatus?.role === "admin" || authStatus?.role === "sub_admin";
	const hasDownloadAccess = useRbac(RbacResource.Dashboard, RbacOperation.Download) || isAdmin;

	// MCP filter data
	const { data: mcpFilterData, isError: mcpFilterFailed, error: mcpFilterError } = useGetMCPAvailableFilterDataQuery();

	const defaultTimeRange = useMemo(() => dateUtils.getDefaultTimeRange(), []);

	const [timezone, setTimezone] = useTimezonePreference();

	const { search } = useLocation();
	const hasExplicitTimeRange = (search as Record<string, unknown>)?.start_time && (search as Record<string, unknown>)?.end_time;

	const [urlState, setUrlState] = useQueryStates(
		{
			period: parseAsString.withDefault(hasExplicitTimeRange ? "" : "1h").withOptions({ clearOnDefault: false }),
			start_time: parseAsInteger.withDefault(defaultTimeRange.startTime),
			end_time: parseAsInteger.withDefault(defaultTimeRange.endTime),
			tab: parseAsString.withDefault("overview"),
			polling: parseAsBoolean.withOptions({ clearOnDefault: false }),
			virtual_key_ids: parseAsSafeArrayOf.withDefault([]),
			providers: parseAsSafeArrayOf.withDefault([]),
			models: parseAsSafeArrayOf.withDefault([]),
			selected_key_ids: parseAsSafeArrayOf.withDefault([]),
			objects: parseAsSafeArrayOf.withDefault([]),
			status: parseAsSafeArrayOf.withDefault([]),
			routing_rule_ids: parseAsSafeArrayOf.withDefault([]),
			routing_engine_used: parseAsSafeArrayOf.withDefault([]),
			stop_reasons: parseAsSafeArrayOf.withDefault([]),
			missing_cost_only: parseAsBoolean.withDefault(false),
			metadata_filters: parseAsString.withDefault(""),
			volume_chart: parseAsString,
			token_chart: parseAsString,
			cost_chart: parseAsString,
			model_chart: parseAsString,
			latency_chart: parseAsString,
			cost_model: parseAsString.withDefault("all"),
			usage_model: parseAsString.withDefault("all"),
			provider_cost_chart: parseAsString,
			provider_token_chart: parseAsString,
			provider_latency_chart: parseAsString,
			provider_cost_provider: parseAsString.withDefault("all"),
			provider_token_provider: parseAsString.withDefault("all"),
			provider_latency_provider: parseAsString.withDefault("all"),
			mcp_volume_chart: parseAsString,
			mcp_cost_chart: parseAsString,
			mcp_tool_names: parseAsString.withDefault(""),
			mcp_server_labels: parseAsString.withDefault(""),
			parent_request_id: parseAsString.withDefault(""),
			user_ids: parseAsSafeArrayOf.withDefault([]),
			team_ids: parseAsSafeArrayOf.withDefault([]),
			customer_ids: parseAsSafeArrayOf.withDefault([]),
			business_unit_ids: parseAsSafeArrayOf.withDefault([]),
			aliases: parseAsSafeArrayOf.withDefault([]),
			cache_hit_types: parseAsSafeArrayOf.withDefault([]),
			content_search: parseAsString.withDefault(""),
		},
		{
			history: "push",
			shallow: false,
		},
	);

	// Parse string-backed MCP filter values from URL state
	const selectedMcpToolNames = useMemo(() => (urlState.mcp_tool_names ? [urlState.mcp_tool_names] : []), [urlState.mcp_tool_names]);
	const selectedMcpServerLabels = useMemo(
		() => (urlState.mcp_server_labels ? [urlState.mcp_server_labels] : []),
		[urlState.mcp_server_labels],
	);

	const metadataFilters = useMemo(() => {
		if (!urlState.metadata_filters) return undefined;
		try {
			return JSON.parse(urlState.metadata_filters) as Record<string, string>;
		} catch {
			return undefined;
		}
	}, [urlState.metadata_filters]);

	const filters: LogFilters = useMemo(
		() => ({
			...(urlState.period
				? { period: urlState.period }
				: {
						start_time: dateUtils.toISOString(urlState.start_time),
						end_time: dateUtils.toISOString(urlState.end_time),
					}),
			...(urlState.providers.length > 0 && { providers: urlState.providers }),
			...(urlState.models.length > 0 && { models: urlState.models }),
			...(urlState.selected_key_ids.length > 0 && { selected_key_ids: urlState.selected_key_ids }),
			...(urlState.virtual_key_ids.length > 0 && {
				virtual_key_ids: urlState.virtual_key_ids,
			}),
			...(urlState.objects.length > 0 && { objects: urlState.objects }),
			...(urlState.status.length > 0 && { status: urlState.status }),
			...(urlState.routing_rule_ids.length > 0 && {
				routing_rule_ids: urlState.routing_rule_ids,
			}),
			...(urlState.routing_engine_used.length > 0 && {
				routing_engine_used: urlState.routing_engine_used,
			}),
			...(urlState.stop_reasons.length > 0 && { stop_reasons: urlState.stop_reasons }),
			...(urlState.missing_cost_only && { missing_cost_only: true }),
			...(metadataFilters &&
				Object.keys(metadataFilters).length > 0 && {
					metadata_filters: metadataFilters,
				}),
			...(urlState.parent_request_id && { parent_request_id: urlState.parent_request_id }),
			...(urlState.user_ids.length > 0 && { user_ids: urlState.user_ids }),
			...(urlState.team_ids.length > 0 && { team_ids: urlState.team_ids }),
			...(urlState.customer_ids.length > 0 && { customer_ids: urlState.customer_ids }),
			...(urlState.business_unit_ids.length > 0 && { business_unit_ids: urlState.business_unit_ids }),
			...(urlState.aliases.length > 0 && { aliases: urlState.aliases }),
			...(urlState.cache_hit_types.length > 0 && { cache_hit_types: urlState.cache_hit_types }),
			...(urlState.content_search && { content_search: urlState.content_search }),
		}),
		[
			urlState.cache_hit_types,
			urlState.content_search,
			urlState.period,
			urlState.start_time,
			urlState.end_time,
			urlState.parent_request_id,
			urlState.providers,
			urlState.models,
			urlState.selected_key_ids,
			urlState.virtual_key_ids,
			urlState.objects,
			urlState.status,
			urlState.routing_rule_ids,
			urlState.routing_engine_used,
			urlState.stop_reasons,
			urlState.missing_cost_only,
			metadataFilters,
			urlState.user_ids,
			urlState.team_ids,
			urlState.customer_ids,
			urlState.business_unit_ids,
			urlState.aliases,
		],
	);

	const mcpFilters: MCPToolLogFilters = useMemo(() => {
		// Shared sidebar can include LLM-only statuses; MCP metrics only understand success/error.
		const mcpStatus = urlState.status.filter((s) => s === "success" || s === "error");
		return {
			...(urlState.period
				? { period: urlState.period }
				: {
						start_time: dateUtils.toISOString(urlState.start_time),
						end_time: dateUtils.toISOString(urlState.end_time),
					}),
			...(selectedMcpToolNames.length > 0 && {
				tool_names: selectedMcpToolNames,
			}),
			...(selectedMcpServerLabels.length > 0 && {
				server_labels: selectedMcpServerLabels,
			}),
			...(mcpStatus.length > 0 && { status: mcpStatus }),
			...(urlState.virtual_key_ids.length > 0 && {
				virtual_key_ids: urlState.virtual_key_ids,
			}),
			...(urlState.user_ids.length > 0 && { user_ids: urlState.user_ids }),
			...(urlState.team_ids.length > 0 && { team_ids: urlState.team_ids }),
			...(urlState.customer_ids.length > 0 && { customer_ids: urlState.customer_ids }),
			...(urlState.business_unit_ids.length > 0 && { business_unit_ids: urlState.business_unit_ids }),
		};
	}, [
		urlState.period,
		urlState.start_time,
		urlState.end_time,
		selectedMcpToolNames,
		selectedMcpServerLabels,
		urlState.status,
		urlState.virtual_key_ids,
		urlState.user_ids,
		urlState.team_ids,
		urlState.customer_ids,
		urlState.business_unit_ids,
	]);

	// Tab view refs for export data aggregation
	const overviewRef = useRef<OverviewTabViewHandle>(null);
	const providerRef = useRef<ProviderUsageTabViewHandle>(null);
	const mcpRef = useRef<MCPTabViewHandle>(null);
	const modelRankingsRef = useRef<ModelRankingsTabViewHandle>(null);
	const teamRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const customerRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const buRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const userRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const virtualKeyRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);

	const allRefs = [
		overviewRef,
		providerRef,
		mcpRef,
		modelRankingsRef,
		teamRankingsRef,
		customerRankingsRef,
		buRankingsRef,
		userRankingsRef,
		virtualKeyRankingsRef,
	];

	const pdfOverviewRef = useRef<OverviewTabViewHandle>(null);
	const pdfProviderRef = useRef<ProviderUsageTabViewHandle>(null);
	const pdfMcpRef = useRef<MCPTabViewHandle>(null);
	const pdfModelRankingsRef = useRef<ModelRankingsTabViewHandle>(null);
	const pdfTeamRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const pdfCustomerRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const pdfBuRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const pdfUserRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);
	const pdfVirtualKeyRankingsRef = useRef<DimensionRankingsTabViewHandle>(null);

	const pdfRefs = [
		pdfOverviewRef,
		pdfProviderRef,
		pdfMcpRef,
		pdfModelRankingsRef,
		pdfTeamRankingsRef,
		pdfCustomerRankingsRef,
		pdfBuRankingsRef,
		pdfUserRankingsRef,
		pdfVirtualKeyRankingsRef,
	];

	const handlePreloadData = useCallback(async (): Promise<DashboardData> => {
		const needOffscreen = allRefs.some((r) => !r.current);
		if (needOffscreen) {
			setPdfMode(true);
			await new Promise<void>((resolve) => {
				requestAnimationFrame(() => {
					requestAnimationFrame(() => resolve());
				});
			});
		}
		try {
			const refsToLoad = needOffscreen ? pdfRefs : allRefs;
			const loaded = await Promise.all(refsToLoad.map((r) => r.current?.loadData()));
			const merged: Partial<DashboardData> = {};
			for (const part of loaded) {
				if (part) Object.assign(merged, part);
			}
			return {
				histogramData: null,
				tokenData: null,
				costData: null,
				modelData: null,
				latencyData: null,
				providerCostData: null,
				providerTokenData: null,
				providerLatencyData: null,
				rankingsData: null,
				teamRankingsData: null,
				customerRankingsData: null,
				buRankingsData: null,
				userRankingsData: null,
				virtualKeyRankingsData: null,
				mcpHistogramData: null,
				mcpCostData: null,
				mcpTopToolsData: null,
				...merged,
			};
		} finally {
			if (needOffscreen) {
				setPdfMode(false);
			}
		}
	}, []);

	// Tab change handler
	const handleTabChange = useCallback(
		(tab: string) => {
			setUrlState({ tab });
		},
		[setUrlState],
	);

	// Chart type toggles (persisted in localStorage + URL query params)
	const [chartPrefs, setChartPreference] = useDashboardChartPreferences();
	const volumeChartType = resolveChartType(urlState.volume_chart, chartPrefs.volume_chart);
	const tokenChartType = resolveChartType(urlState.token_chart, chartPrefs.token_chart);
	const costChartType = resolveChartType(urlState.cost_chart, chartPrefs.cost_chart);
	const modelChartType = resolveChartType(urlState.model_chart, chartPrefs.model_chart);
	const latencyChartType = resolveChartType(urlState.latency_chart, chartPrefs.latency_chart);
	const providerCostChartType = resolveChartType(urlState.provider_cost_chart, chartPrefs.provider_cost_chart);
	const providerTokenChartType = resolveChartType(urlState.provider_token_chart, chartPrefs.provider_token_chart);
	const providerLatencyChartType = resolveChartType(urlState.provider_latency_chart, chartPrefs.provider_latency_chart);
	const mcpVolumeChartType = resolveChartType(urlState.mcp_volume_chart, chartPrefs.mcp_volume_chart);
	const mcpCostChartType = resolveChartType(urlState.mcp_cost_chart, chartPrefs.mcp_cost_chart);

	const handleChartTypeToggle = useCallback(
		(key: DashboardChartKey, type: ChartType) => {
			setChartPreference(key, type);
			setUrlState({ [key]: type });
		},
		[setChartPreference, setUrlState],
	);
	const handleVolumeChartToggle = useCallback((type: ChartType) => handleChartTypeToggle("volume_chart", type), [handleChartTypeToggle]);
	const handleTokenChartToggle = useCallback((type: ChartType) => handleChartTypeToggle("token_chart", type), [handleChartTypeToggle]);
	const handleCostChartToggle = useCallback((type: ChartType) => handleChartTypeToggle("cost_chart", type), [handleChartTypeToggle]);
	const handleModelChartToggle = useCallback((type: ChartType) => handleChartTypeToggle("model_chart", type), [handleChartTypeToggle]);
	const handleLatencyChartToggle = useCallback((type: ChartType) => handleChartTypeToggle("latency_chart", type), [handleChartTypeToggle]);
	const handleProviderCostChartToggle = useCallback(
		(type: ChartType) => handleChartTypeToggle("provider_cost_chart", type),
		[handleChartTypeToggle],
	);
	const handleProviderTokenChartToggle = useCallback(
		(type: ChartType) => handleChartTypeToggle("provider_token_chart", type),
		[handleChartTypeToggle],
	);
	const handleProviderLatencyChartToggle = useCallback(
		(type: ChartType) => handleChartTypeToggle("provider_latency_chart", type),
		[handleChartTypeToggle],
	);
	const handleMcpVolumeChartToggle = useCallback(
		(type: ChartType) => handleChartTypeToggle("mcp_volume_chart", type),
		[handleChartTypeToggle],
	);
	const handleMcpCostChartToggle = useCallback(
		(type: ChartType) => handleChartTypeToggle("mcp_cost_chart", type),
		[handleChartTypeToggle],
	);

	// Model / provider filter changes
	const handleCostModelChange = useCallback((model: string) => setUrlState({ cost_model: model }), [setUrlState]);
	const handleUsageModelChange = useCallback((model: string) => setUrlState({ usage_model: model }), [setUrlState]);
	const handleProviderCostProviderChange = useCallback(
		(provider: string) => setUrlState({ provider_cost_provider: provider }),
		[setUrlState],
	);
	const handleProviderTokenProviderChange = useCallback(
		(provider: string) => setUrlState({ provider_token_provider: provider }),
		[setUrlState],
	);
	const handleProviderLatencyProviderChange = useCallback(
		(provider: string) => setUrlState({ provider_latency_provider: provider }),
		[setUrlState],
	);

	// Adapter: converts a full LogFilters object to dashboard URL state
	const setFilters = useCallback(
		(newFilters: LogFilters) => {
			const newStartTime = newFilters.start_time ? dateUtils.toUnixTimestamp(new Date(newFilters.start_time)) : undefined;
			const newEndTime = newFilters.end_time ? dateUtils.toUnixTimestamp(new Date(newFilters.end_time)) : undefined;
			const timeChanged = newStartTime !== urlState.start_time || newEndTime !== urlState.end_time;
			setUrlState({
				...(timeChanged && { period: "", polling: false }),
				start_time: newStartTime,
				end_time: newEndTime,
				providers: newFilters.providers || [],
				models: newFilters.models || [],
				selected_key_ids: newFilters.selected_key_ids || [],
				virtual_key_ids: newFilters.virtual_key_ids || [],
				objects: newFilters.objects || [],
				status: newFilters.status || [],
				routing_rule_ids: newFilters.routing_rule_ids || [],
				routing_engine_used: newFilters.routing_engine_used || [],
				stop_reasons: newFilters.stop_reasons || [],
				missing_cost_only: newFilters.missing_cost_only ?? false,
				metadata_filters:
					newFilters.metadata_filters && Object.keys(newFilters.metadata_filters).length > 0
						? JSON.stringify(newFilters.metadata_filters)
						: "",
				parent_request_id: newFilters.parent_request_id || "",
				user_ids: newFilters.user_ids || [],
				team_ids: newFilters.team_ids || [],
				customer_ids: newFilters.customer_ids || [],
				business_unit_ids: newFilters.business_unit_ids || [],
				aliases: newFilters.aliases || [],
				cache_hit_types: newFilters.cache_hit_types || [],
				content_search: newFilters.content_search || "",
			});
		},
		[setUrlState, urlState.start_time, urlState.end_time],
	);

	// Date range for picker
	const dateRange = useMemo(
		() => ({
			from: dateUtils.fromUnixTimestamp(urlState.start_time),
			to: dateUtils.fromUnixTimestamp(urlState.end_time),
		}),
		[urlState.start_time, urlState.end_time],
	);

	const handlePeriodChange = useCallback(
		(period: string | undefined) => {
			if (!period) return;
			const { from, to } = getRangeForPeriod(period);
			setUrlState({
				period,
				start_time: Math.floor(from.getTime() / 1000),
				end_time: Math.floor(to.getTime() / 1000),
			});
		},
		[setUrlState],
	);

	const handleDateRangeChange = useCallback(
		(range: { from?: Date; to?: Date }) => {
			if (!range.from || !range.to) return;
			// Absolute range is a closed window — Live would only re-query the same stale interval.
			setUrlState({
				period: "",
				polling: false,
				start_time: dateUtils.toUnixTimestamp(range.from),
				end_time: dateUtils.toUnixTimestamp(range.to),
			});
		},
		[setUrlState],
	);

	// PDF export mode — renders sections in an off-screen container so visible tabs are never mutated
	const [pdfMode, setPdfMode] = useState(false);
	const [pdfCaptureWidth, setPdfCaptureWidth] = useState(1280);
	const tabsContainerRef = useRef<HTMLDivElement>(null);
	const pdfCaptureRef = useRef<HTMLDivElement>(null);

	const handlePdfExport = useCallback(async (): Promise<HTMLElement[]> => {
		const measuredWidth = tabsContainerRef.current?.clientWidth ?? 0;
		setPdfCaptureWidth(Math.max(measuredWidth, 1280));
		setPdfMode(true);

		// Wait for off-screen tab views to mount and bind their refs
		await new Promise<void>((resolve) => {
			requestAnimationFrame(() => {
				requestAnimationFrame(() => resolve());
			});
		});

		// Preload all 9 off-screen sections so unvisited tabs are not captured as loading skeletons
		await Promise.all(pdfRefs.map((r) => r.current?.loadData()));

		// Allow React + Recharts SVG animations/layouts to settle before html2canvas capture
		await new Promise<void>((resolve) => setTimeout(resolve, 500));
		await new Promise<void>((resolve) => {
			requestAnimationFrame(() => {
				requestAnimationFrame(() => resolve());
			});
		});

		const sections = pdfCaptureRef.current?.querySelectorAll<HTMLElement>("[data-pdf-index]");
		return sections ? Array.from(sections) : [];
	}, []);

	const handlePdfExportDone = useCallback(() => {
		setPdfMode(false);
	}, []);

	const dispatch = useAppDispatch();
	const [isRefreshing, setIsRefreshing] = useState(false);

	const [pollingPreference, setPollingPreference, isPollingHydrated] = useDashboardPollingPreference();

	const activeTab = urlState.tab || "overview";
	const { polling, pollingInterval } = resolveDashboardPollingState(urlState.polling, pollingPreference, isPollingHydrated);

	// Live sliding time range when a relative period is active
	const liveUnixRange = useMemo(() => {
		if (!urlState.period) return null;
		return getUnixRangeForPeriod(urlState.period);
	}, [urlState.period]);

	const effectiveStartTime = liveUnixRange ? liveUnixRange.start : urlState.start_time;
	const effectiveEndTime = liveUnixRange ? liveUnixRange.end : urlState.end_time;

	const handleRefresh = useCallback(async () => {
		setIsRefreshing(true);
		try {
			if (urlState.period) {
				const range = getUnixRangeForPeriod(urlState.period);
				setUrlState({
					start_time: range.start,
					end_time: range.end,
				});
			}
			dispatch(baseApi.util.invalidateTags(["Logs", "MCPLogs", "VirtualKeys", "Sessions", "Budgets", "Teams", "Customers"]));
			const tabMap: Record<string, React.RefObject<any>> = {
				overview: overviewRef,
				"provider-usage": providerRef,
				rankings: modelRankingsRef,
				mcp: mcpRef,
				"team-rankings": teamRankingsRef,
				"customer-rankings": customerRankingsRef,
				"bu-rankings": buRankingsRef,
				"user-rankings": userRankingsRef,
				"virtual-key-rankings": virtualKeyRankingsRef,
			};
			const activeRef = tabMap[activeTab];
			if (activeRef?.current?.loadData) {
				await activeRef.current.loadData();
			}
		} finally {
			setTimeout(() => setIsRefreshing(false), 500);
		}
	}, [urlState.period, setUrlState, dispatch, activeTab]);

	const handlePollToggle = useCallback(
		(enabled: boolean) => {
			setPollingPreference(enabled);
			if (enabled) {
				if (!urlState.period) {
					const { from, to } = getRangeForPeriod("1h");
					setUrlState({
						polling: true,
						period: "1h",
						start_time: Math.floor(from.getTime() / 1000),
						end_time: Math.floor(to.getTime() / 1000),
					});
					return;
				}
				setUrlState({ polling: true });
				return;
			}
			setUrlState({ polling: false });
		},
		[setPollingPreference, setUrlState, urlState.period],
	);

	return (
		<div id="dashboard-root" className="no-padding-parent no-border-parent bg-background flex h-full min-h-0 w-full gap-3">
			{/* Sidebar Filters */}
			<LogsFilterSidebar filters={filters} onFiltersChange={setFilters} />

			{/* Main Content */}
			<ScrollArea className="bg-card flex min-w-0 flex-1 flex-col gap-4 rounded-l-md" viewportClassName="no-table">
				{/* Header */}
				<div className="flex items-center justify-between p-4">
					<div className="flex items-center gap-2">
						<h1 className="text-lg font-semibold">Dashboard</h1>
					</div>
					<div className="flex items-center gap-2">
						<LogsAutoDeleteControl
							testIdPrefix="dashboard"
							onRetentionChange={() => {
								void handleRefresh();
							}}
						/>
						{/* Refresh button with spinner */}
						<Button
							variant="outline"
							size="sm"
							className="gap-1.5"
							onClick={handleRefresh}
							disabled={isRefreshing}
							data-testid="dashboard-refresh-btn"
							title="Refresh dashboard metrics"
						>
							<RefreshCw className={cn("h-4 w-4", isRefreshing && "animate-spin")} />
							Refresh
						</Button>

						{/* Live polling toggle */}
						<Button
							variant={polling ? "default" : "outline"}
							size="sm"
							className="gap-1.5"
							onClick={() => handlePollToggle(!polling)}
							data-testid="dashboard-live-toggle"
							title={polling ? "Live updates on (every 5s) — click to pause" : "Live updates off — click to enable"}
						>
							{polling ? (
								<Radio className="h-4 w-4 animate-pulse" />
							) : (
								<Radio className="h-4 w-4" />
							)}
							Live
						</Button>
						<ExportPopover
							onLoadData={handlePreloadData}
							onPdfExport={handlePdfExport}
							onPdfExportDone={handlePdfExportDone}
							disabled={!hasDownloadAccess}
						/>
						{activeTab === "mcp" && mcpFilterFailed ? (
							<QueryErrorBanner
								testId="dashboard-mcp-filter-query-error"
								message={getErrorMessage(mcpFilterError) || "Failed to load MCP filters."}
								className="max-w-xs"
							/>
						) : null}
						{activeTab === "mcp" && mcpFilterData && (
							<div className="flex items-center gap-1">
								{(mcpFilterData.tool_names?.length ?? 0) > 0 && (
									<ModelFilterSelect
										models={mcpFilterData.tool_names ?? []}
										selectedModel={selectedMcpToolNames.length === 1 ? selectedMcpToolNames[0] : "all"}
										onModelChange={(value) => {
											if (value === "all") {
												setUrlState({ mcp_tool_names: "" });
											} else {
												setUrlState({ mcp_tool_names: value });
											}
										}}
										placeholder="All Tools"
										data-testid="dashboard-mcp-tool-filter"
									/>
								)}
								{(mcpFilterData.server_labels?.length ?? 0) > 0 && (
									<ModelFilterSelect
										models={mcpFilterData.server_labels ?? []}
										selectedModel={selectedMcpServerLabels.length === 1 ? selectedMcpServerLabels[0] : "all"}
										onModelChange={(value) => {
											if (value === "all") {
												setUrlState({ mcp_server_labels: "" });
											} else {
												setUrlState({ mcp_server_labels: value });
											}
										}}
										placeholder="All Servers"
										data-testid="dashboard-mcp-server-filter"
									/>
								)}
							</div>
						)}
						<DateTimePickerWithRange
							dateTime={dateRange}
							onDateTimeUpdate={handleDateRangeChange}
							preDefinedPeriods={TIME_PERIODS}
							predefinedPeriod={urlState.period || undefined}
							onPredefinedPeriodChange={handlePeriodChange}
							triggerTestId="dashboard-filter-daterange"
							popupAlignment="end"
							showTimezone
							timezone={timezone}
							onTimezoneChange={setTimezone}
						/>
					</div>
				</div>

				<div ref={tabsContainerRef} className="p-4">
					{/* Tabs */}
					<Tabs value={activeTab} onValueChange={handleTabChange}>
						<div className="mb-2 max-w-full overflow-x-auto">
							<TabsList className="w-max min-w-max">
								<TabsTrigger className="shrink-0" value="overview" data-testid="dashboard-tab-overview">
									Overview
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="provider-usage" data-testid="dashboard-tab-provider-usage">
									Provider Usage
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="rankings" data-testid="dashboard-tab-rankings">
									Model Rankings
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="mcp" data-testid="dashboard-tab-mcp">
									MCP usage
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="team-rankings" data-testid="dashboard-tab-team-rankings">
									Team Rankings
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="user-rankings" data-testid="dashboard-tab-user-rankings">
									User Rankings
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="virtual-key-rankings" data-testid="dashboard-tab-virtual-key-rankings">
									Virtual Key Rankings
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="customer-rankings" data-testid="dashboard-tab-customer-rankings">
									Customer Rankings
								</TabsTrigger>
								<TabsTrigger className="shrink-0" value="bu-rankings" data-testid="dashboard-tab-bu-rankings">
									BU Rankings
								</TabsTrigger>
							</TabsList>
						</div>

						{/* Overview Tab */}
						<TabsContent value="overview">
							<div id="dashboard-section-overview">
								<OverviewTabView
									ref={overviewRef}
									filters={filters}
									active={activeTab === "overview"}
									startTime={effectiveStartTime}
									endTime={effectiveEndTime}
									volumeChartType={volumeChartType}
									tokenChartType={tokenChartType}
									costChartType={costChartType}
									modelChartType={modelChartType}
									latencyChartType={latencyChartType}
									costModel={urlState.cost_model}
									usageModel={urlState.usage_model}
									pollingInterval={pollingInterval}
									onVolumeChartToggle={handleVolumeChartToggle}
									onTokenChartToggle={handleTokenChartToggle}
									onCostChartToggle={handleCostChartToggle}
									onModelChartToggle={handleModelChartToggle}
									onLatencyChartToggle={handleLatencyChartToggle}
									onCostModelChange={handleCostModelChange}
									onUsageModelChange={handleUsageModelChange}
								/>
							</div>
						</TabsContent>

						{/* Provider Usage Tab */}
						<TabsContent value="provider-usage">
							<div id="dashboard-section-provider-usage">
								<ProviderUsageTabView
									ref={providerRef}
									filters={filters}
									active={activeTab === "provider-usage"}
									startTime={effectiveStartTime}
									endTime={effectiveEndTime}
									providerCostChartType={providerCostChartType}
									providerTokenChartType={providerTokenChartType}
									providerLatencyChartType={providerLatencyChartType}
									providerCostProvider={urlState.provider_cost_provider}
									providerTokenProvider={urlState.provider_token_provider}
									providerLatencyProvider={urlState.provider_latency_provider}
									pollingInterval={pollingInterval}
									onProviderCostChartToggle={handleProviderCostChartToggle}
									onProviderTokenChartToggle={handleProviderTokenChartToggle}
									onProviderLatencyChartToggle={handleProviderLatencyChartToggle}
									onProviderCostProviderChange={handleProviderCostProviderChange}
									onProviderTokenProviderChange={handleProviderTokenProviderChange}
									onProviderLatencyProviderChange={handleProviderLatencyProviderChange}
								/>
							</div>
						</TabsContent>

						{/* Model Rankings Tab */}
						<TabsContent value="rankings">
							<div id="dashboard-section-rankings">
								<ModelRankingsTabView
									ref={modelRankingsRef}
									filters={filters}
									active={activeTab === "rankings"}
									startTime={effectiveStartTime}
									endTime={effectiveEndTime}
									pollingInterval={pollingInterval}
								/>
							</div>
						</TabsContent>

						{/* MCP Tab */}
						<TabsContent value="mcp">
							<div id="dashboard-section-mcp">
								<MCPTabView
									ref={mcpRef}
									filters={mcpFilters}
									active={activeTab === "mcp"}
									startTime={effectiveStartTime}
									endTime={effectiveEndTime}
									mcpVolumeChartType={mcpVolumeChartType}
									mcpCostChartType={mcpCostChartType}
									pollingInterval={pollingInterval}
									onMcpVolumeChartToggle={handleMcpVolumeChartToggle}
									onMcpCostChartToggle={handleMcpCostChartToggle}
								/>
							</div>
						</TabsContent>

						{/* Team Rankings Tab */}
						<TabsContent value="team-rankings">
							<div id="dashboard-section-team-rankings">
								<DimensionRankingsTabView
									ref={teamRankingsRef}
									filters={filters}
									active={activeTab === "team-rankings"}
									dimension="team"
									dimensionLabel="Team"
									testIdPrefix="dashboard-team-rankings"
									dataKey="teamRankingsData"
									pollingInterval={pollingInterval}
								/>
							</div>
						</TabsContent>

						{/* Customer Rankings Tab */}
						<TabsContent value="customer-rankings">
							<div id="dashboard-section-customer-rankings">
								<DimensionRankingsTabView
									ref={customerRankingsRef}
									filters={filters}
									active={activeTab === "customer-rankings"}
									dimension="customer"
									dimensionLabel="Customer"
									testIdPrefix="dashboard-customer-rankings"
									dataKey="customerRankingsData"
									pollingInterval={pollingInterval}
								/>
							</div>
						</TabsContent>

						{/* Business Unit Rankings Tab */}
						<TabsContent value="bu-rankings">
							<div id="dashboard-section-bu-rankings">
								<DimensionRankingsTabView
									ref={buRankingsRef}
									filters={filters}
									active={activeTab === "bu-rankings"}
									dimension="business_unit"
									dimensionLabel="Business Unit"
									testIdPrefix="dashboard-bu-rankings"
									dataKey="buRankingsData"
									pollingInterval={pollingInterval}
								/>
							</div>
						</TabsContent>

						{/* User Rankings Tab */}
						<TabsContent value="user-rankings">
							<div id="dashboard-section-user-rankings">
								<DimensionRankingsTabView
									ref={userRankingsRef}
									filters={filters}
									active={activeTab === "user-rankings"}
									dimension="user"
									dimensionLabel="User"
									testIdPrefix="dashboard-user-rankings"
									dataKey="userRankingsData"
									pollingInterval={pollingInterval}
								/>
							</div>
						</TabsContent>

						{/* Virtual Key Rankings Tab */}
						<TabsContent value="virtual-key-rankings">
							<div id="dashboard-section-virtual-key-rankings">
								<DimensionRankingsTabView
									ref={virtualKeyRankingsRef}
									filters={filters}
									active={activeTab === "virtual-key-rankings"}
									dimension="virtual_key"
									dimensionLabel="Virtual Key"
									testIdPrefix="dashboard-virtual-key-rankings"
									dataKey="virtualKeyRankingsData"
									pollingInterval={pollingInterval}
								/>
							</div>
						</TabsContent>
					</Tabs>
				</div>
			</ScrollArea>

			{pdfMode && (
				<div
					ref={pdfCaptureRef}
					aria-hidden="true"
					data-testid="dashboard-pdf-capture-container"
					className="bg-card pointer-events-none fixed top-0 -left-[100000px] -z-10 flex flex-col gap-6 p-4 [&_.overflow-x-auto]:overflow-visible [&_[data-slot=table-container]]:overflow-visible [&_table]:w-full [&_td]:whitespace-normal [&_td]:break-words [&_th]:whitespace-normal"
					style={{ width: `${pdfCaptureWidth}px` }}
				>
					<div data-pdf-index="0">
						<OverviewTabView
							ref={pdfOverviewRef}
							filters={filters}
							active
							startTime={effectiveStartTime}
							endTime={effectiveEndTime}
							volumeChartType={volumeChartType}
							tokenChartType={tokenChartType}
							costChartType={costChartType}
							modelChartType={modelChartType}
							latencyChartType={latencyChartType}
							costModel={urlState.cost_model}
							usageModel={urlState.usage_model}
							pollingInterval={0}
							onVolumeChartToggle={handleVolumeChartToggle}
							onTokenChartToggle={handleTokenChartToggle}
							onCostChartToggle={handleCostChartToggle}
							onModelChartToggle={handleModelChartToggle}
							onLatencyChartToggle={handleLatencyChartToggle}
							onCostModelChange={handleCostModelChange}
							onUsageModelChange={handleUsageModelChange}
						/>
					</div>
					<div data-pdf-index="1">
						<ProviderUsageTabView
							ref={pdfProviderRef}
							filters={filters}
							active
							startTime={effectiveStartTime}
							endTime={effectiveEndTime}
							providerCostChartType={providerCostChartType}
							providerTokenChartType={providerTokenChartType}
							providerLatencyChartType={providerLatencyChartType}
							providerCostProvider={urlState.provider_cost_provider}
							providerTokenProvider={urlState.provider_token_provider}
							providerLatencyProvider={urlState.provider_latency_provider}
							pollingInterval={0}
							onProviderCostChartToggle={handleProviderCostChartToggle}
							onProviderTokenChartToggle={handleProviderTokenChartToggle}
							onProviderLatencyChartToggle={handleProviderLatencyChartToggle}
							onProviderCostProviderChange={handleProviderCostProviderChange}
							onProviderTokenProviderChange={handleProviderTokenProviderChange}
							onProviderLatencyProviderChange={handleProviderLatencyProviderChange}
						/>
					</div>
					<div data-pdf-index="2">
						<ModelRankingsTabView
							ref={pdfModelRankingsRef}
							filters={filters}
							active
							startTime={effectiveStartTime}
							endTime={effectiveEndTime}
							pollingInterval={0}
						/>
					</div>
					<div data-pdf-index="3">
						<MCPTabView
							ref={pdfMcpRef}
							filters={mcpFilters}
							active
							startTime={effectiveStartTime}
							endTime={effectiveEndTime}
							mcpVolumeChartType={mcpVolumeChartType}
							mcpCostChartType={mcpCostChartType}
							pollingInterval={0}
							onMcpVolumeChartToggle={handleMcpVolumeChartToggle}
							onMcpCostChartToggle={handleMcpCostChartToggle}
						/>
					</div>
					<div data-pdf-index="4">
						<DimensionRankingsTabView
							ref={pdfTeamRankingsRef}
							filters={filters}
							active
							dimension="team"
							dimensionLabel="Team"
							testIdPrefix="dashboard-pdf-team-rankings"
							dataKey="teamRankingsData"
							pollingInterval={0}
						/>
					</div>
					<div data-pdf-index="5">
						<DimensionRankingsTabView
							ref={pdfCustomerRankingsRef}
							filters={filters}
							active
							dimension="customer"
							dimensionLabel="Customer"
							testIdPrefix="dashboard-pdf-customer-rankings"
							dataKey="customerRankingsData"
							pollingInterval={0}
						/>
					</div>
					<div data-pdf-index="6">
						<DimensionRankingsTabView
							ref={pdfBuRankingsRef}
							filters={filters}
							active
							dimension="business_unit"
							dimensionLabel="Business Unit"
							testIdPrefix="dashboard-pdf-bu-rankings"
							dataKey="buRankingsData"
							pollingInterval={0}
						/>
					</div>
					<div data-pdf-index="7">
						<DimensionRankingsTabView
							ref={pdfUserRankingsRef}
							filters={filters}
							active
							dimension="user"
							dimensionLabel="User"
							testIdPrefix="dashboard-pdf-user-rankings"
							dataKey="userRankingsData"
							pollingInterval={0}
						/>
					</div>
					<div data-pdf-index="8">
						<DimensionRankingsTabView
							ref={pdfVirtualKeyRankingsRef}
							filters={filters}
							active
							dimension="virtual_key"
							dimensionLabel="Virtual Key"
							testIdPrefix="dashboard-pdf-virtual-key-rankings"
							dataKey="virtualKeyRankingsData"
							pollingInterval={0}
						/>
					</div>
				</div>
			)}
		</div>
	);
}
