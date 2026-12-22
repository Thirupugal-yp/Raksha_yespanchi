import FullPageLoader from "@/components/fullPageLoader";
import { ProviderNames } from "@/lib/constants/logs";
import {
	getErrorMessage,
	useGetModelsQuery,
	useGetProvidersQuery,
	useLazyGetLogsModelHistogramQuery,
	useLazyGetLogsStatsQuery,
	useLazyGetProviderKeysQuery,
} from "@/lib/store";
import { KnownProvider, ModelProviderKey } from "@/lib/types/config";
import { LogStats } from "@/lib/types/logs";
import { useEffect, useMemo, useState } from "react";
import { ModelCatalogEmptyState } from "./modelCatalogEmptyState";
import ModelCatalogTable, { ModelCatalogRow } from "./modelCatalogTable";

interface OverviewTabProps {
	hasAccess: boolean;
}

function buildAliasDisplayMap(keys: ModelProviderKey[]) {
	const displayByValue = new Map<string, string[]>();

	for (const key of keys) {
		for (const [aliasName, rawConfig] of Object.entries(key.aliases ?? {})) {
			const config = rawConfig as unknown;
			const modelValues =
				typeof config === "string"
					? [config]
					: typeof config === "object" && config !== null
						? [(config as { model_id?: string }).model_id, (config as { model_name?: string }).model_name].filter(
								(value): value is string => Boolean(value),
							)
						: [];

			for (const modelValue of modelValues) {
				const aliases = displayByValue.get(modelValue) ?? [];
				if (!aliases.includes(aliasName)) {
					displayByValue.set(modelValue, [...aliases, aliasName]);
				}
			}
		}
	}

	return displayByValue;
}

function getDisplayModels(models: string[], displayByValue: Map<string, string[]>) {
	return models.flatMap((model) => displayByValue.get(model) ?? [model]);
}

export default function OverviewTab({ hasAccess }: OverviewTabProps) {
	const [providerFilter, setProviderFilter] = useState("");
	const [statsMap, setStatsMap] = useState<Map<string, LogStats>>(new Map());
	const [modelsUsedMap, setModelsUsedMap] = useState<Map<string, string[]>>(new Map());
	const [isLoadingModels, setIsLoadingModels] = useState(true);
	const [statsPartialFailure, setStatsPartialFailure] = useState(false);
	const [modelsPartialFailure, setModelsPartialFailure] = useState(false);

	const {
		data: providers,
		isLoading: isLoadingProviders,
		error: providersError,
		refetch: refetchProviders,
	} = useGetProvidersQuery(undefined, { skip: !hasAccess });
	const { data: modelsData, isError: modelsFailed, error: modelsError } = useGetModelsQuery(
		{ provider: providerFilter || undefined, unfiltered: true, limit: 1000 },
		{ skip: !hasAccess },
	);

	const [triggerGlobalStats, { data: globalStats, isError: globalStatsError }] = useLazyGetLogsStatsQuery();
	const [triggerStats] = useLazyGetLogsStatsQuery();
	const [triggerModelHistogram] = useLazyGetLogsModelHistogramQuery();
	const [triggerProviderKeys] = useLazyGetProviderKeysQuery();

	useEffect(() => {
		if (!hasAccess) return;
		const now = new Date().toISOString();
		const dayAgo = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString();
		triggerGlobalStats({ filters: { start_time: dayAgo, end_time: now } });
	}, [hasAccess, triggerGlobalStats]);

	useEffect(() => {
		if (!providers || providers.length === 0) return;
		let cancelled = false;
		const now = new Date().toISOString();
		const dayAgo = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString();
		setStatsPartialFailure(false);

		Promise.all(
			providers.map((p) =>
				triggerStats({ filters: { providers: [p.name], start_time: dayAgo, end_time: now } })
					.unwrap()
					.then((stats) => ({ name: p.name, stats, ok: true as const }))
					.catch(() => ({
						name: p.name,
						stats: {
							total_requests: 0,
							success_rate: 0,
							user_facing_success_rate: 0,
							average_latency: 0,
							user_facing_total_requests: 0,
							total_tokens: 0,
							total_cost: 0,
						} satisfies LogStats,
						ok: false as const,
					})),
			),
		).then((results) => {
			if (cancelled) return;
			setStatsMap(new Map(results.map((r) => [r.name, r.stats])));
			setStatsPartialFailure(results.some((r) => !r.ok));
		});
		return () => {
			cancelled = true;
		};
	}, [providers, triggerStats]);

	useEffect(() => {
		if (!providers || providers.length === 0) return;
		let cancelled = false;
		setIsLoadingModels(true);
		setModelsPartialFailure(false);
		const now = new Date().toISOString();
		const monthAgo = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString();

		Promise.all(
			providers.map(async (p): Promise<{ name: string; models: string[]; ok: boolean }> => {
				let histOk = true;
				const [models, keys] = await Promise.all([
					triggerModelHistogram({ filters: { providers: [p.name], start_time: monthAgo, end_time: now } })
						.unwrap()
						.then((data) => data.models ?? [])
						.catch(() => {
							histOk = false;
							return [] as string[];
						}),
					triggerProviderKeys(p.name)
						.unwrap()
						.catch(() => [] as ModelProviderKey[]),
				]);

				return { name: p.name, models: getDisplayModels(models, buildAliasDisplayMap(keys)), ok: histOk };
			}),
		).then((results) => {
			if (!cancelled) {
				setModelsUsedMap(new Map(results.map((r) => [r.name, r.models])));
				setModelsPartialFailure(results.some((r) => !r.ok));
				setIsLoadingModels(false);
			}
		});
		return () => {
			cancelled = true;
		};
	}, [providers, triggerModelHistogram, triggerProviderKeys]);

	const rows: ModelCatalogRow[] = useMemo(() => {
		if (!providers) return [];
		return providers.map((p) => {
			const isCustom = !ProviderNames.includes(p.name as KnownProvider);
			const modelsUsed = modelsUsedMap.get(p.name) ?? [];
			const providerStats = statsMap.get(p.name);
			const totalTraffic24h = providerStats?.total_requests ?? 0;
			const totalCost24h = providerStats?.total_cost ?? 0;
			return {
				providerName: p.name,
				isCustom,
				baseProviderType: p.custom_provider_config?.base_provider_type,
				modelsUsed,
				totalTraffic24h,
				totalCost24h,
			};
		});
	}, [providers, statsMap, modelsUsedMap]);

	// Clear the provider filter if the selected provider is no longer in the
	// list (e.g. deleted in another tab / via gossip) — otherwise the table
	// silently shows zero rows with no way back except clicking the dropdown.
	useEffect(() => {
		if (!providerFilter || !providers) return;
		if (!providers.some((p) => p.name === providerFilter)) {
			setProviderFilter("");
		}
	}, [providers, providerFilter]);

	const filteredRows = useMemo(() => {
		if (!providerFilter) return rows;
		return rows.filter((r) => r.providerName === providerFilter);
	}, [rows, providerFilter]);

	const summaryRequests24h = useMemo(() => {
		if (!providerFilter) return globalStats?.total_requests ?? 0;
		return filteredRows.reduce((sum, r) => sum + r.totalTraffic24h, 0);
	}, [providerFilter, globalStats?.total_requests, filteredRows]);

	const summaryCost24h = useMemo(() => {
		if (!providerFilter) return globalStats?.total_cost ?? 0;
		return filteredRows.reduce((sum, r) => sum + r.totalCost24h, 0);
	}, [providerFilter, globalStats?.total_cost, filteredRows]);

	if (isLoadingProviders) {
		return <FullPageLoader />;
	}

	if (providersError) {
		return (
			<div className="flex h-full flex-col items-center justify-center gap-4 text-center">
				<p className="text-muted-foreground text-sm">Failed to load providers</p>
				<button type="button" data-testid="model-catalog-retry-btn" onClick={refetchProviders} className="text-sm underline">
					Retry
				</button>
			</div>
		);
	}

	if (!providers || providers.length === 0) {
		return <ModelCatalogEmptyState />;
	}

	return (
		<>
			{(statsPartialFailure || modelsPartialFailure || globalStatsError || modelsFailed) && (
				<div
					className="border-amber-500/40 bg-amber-500/10 text-amber-900 dark:text-amber-100 mb-4 rounded-md border px-3 py-2 text-xs"
					data-testid="model-catalog-overview-partial-warning"
				>
					{modelsFailed
						? `Failed to load model catalog: ${getErrorMessage(modelsError)}. Totals may be incomplete.`
						: "Some usage stats could not be loaded and may show as zero. Refresh the page or check Logs permissions."}
				</div>
			)}
			<ModelCatalogTable
				rows={filteredRows}
				providers={(providers ?? []).map((p) => p.name)}
				providerFilter={providerFilter}
				onProviderFilterChange={setProviderFilter}
				totalProviders={filteredRows.length}
				totalModels={modelsFailed ? 0 : (modelsData?.total ?? 0)}
				totalRequests24h={summaryRequests24h}
				totalCost24h={summaryCost24h}
				isLoadingModels={isLoadingModels}
			/>
		</>
	);
}