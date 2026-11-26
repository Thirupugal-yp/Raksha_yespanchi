import { useDebouncedValue } from "@/hooks/useDebounce";
import { getErrorMessage, useGetModelConfigsQuery, useGetProvidersQuery } from "@/lib/store";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import ModelLimitsTable from "./modelLimitsTable";

const POLLING_INTERVAL = 5000;
const PAGE_SIZE = 25;

export default function ModelLimitsView() {
	const hasGovernanceAccess = useRbacAny([RbacResource.BudgetsLimits, RbacResource.Governance], RbacOperation.View);

	const [search, setSearch] = useState("");
	const [scope, setScope] = useState("");
	const [provider, setProvider] = useState("");
	const [offset, setOffset] = useState(0);

	const debouncedSearch = useDebouncedValue(search, 300);

	// Reset to first page when any filter changes
	useEffect(() => {
		setOffset(0);
	}, [debouncedSearch, scope, provider]);

	const { data: providers, isError: providersFailed, error: providersError } = useGetProvidersQuery(undefined, {
		skip: !hasGovernanceAccess,
	});
	const [configsPollMs, setConfigsPollMs] = useState(POLLING_INTERVAL);

	const {
		data: modelConfigsData,
		error: modelConfigsError,
		isLoading: isModelConfigsLoading,
		isError: isModelConfigsError,
		isFetching: isModelConfigsFetching,
		refetch,
	} = useGetModelConfigsQuery(
		{
			limit: PAGE_SIZE,
			offset,
			search: debouncedSearch || undefined,
			scope: scope || undefined,
			provider: provider || undefined,
		},
		{
			skip: !hasGovernanceAccess,
			pollingInterval: configsPollMs,
		},
	);

	useEffect(() => {
		setConfigsPollMs(isModelConfigsError || providersFailed ? 0 : POLLING_INTERVAL);
	}, [isModelConfigsError, providersFailed]);

	const totalCount = modelConfigsData?.total_count ?? 0;

	// Snap offset back when total shrinks past current page (e.g. delete last item on last page)
	useEffect(() => {
		if (!modelConfigsData || offset < totalCount) return;
		setOffset(totalCount === 0 ? 0 : Math.floor((totalCount - 1) / PAGE_SIZE) * PAGE_SIZE);
	}, [totalCount, offset, modelConfigsData]);

	// Handle query errors (toast once per error identity)
	useEffect(() => {
		if (modelConfigsError) {
			toast.error(`Failed to load model configs: ${getErrorMessage(modelConfigsError)}`);
		}
	}, [modelConfigsError]);

	useEffect(() => {
		if (providersFailed) {
			toast.error(`Failed to load providers: ${getErrorMessage(providersError)}`);
		}
	}, [providersFailed, providersError]);

	const queryFailed = isModelConfigsError || providersFailed;
	const queryErrorMessage = modelConfigsError
		? getErrorMessage(modelConfigsError)
		: providersFailed
			? getErrorMessage(providersError)
			: undefined;

	return (
		<ModelLimitsTable
			modelConfigs={modelConfigsData?.model_configs || []}
			totalCount={modelConfigsData?.total_count || 0}
			providers={providers ?? []}
			search={search}
			debouncedSearch={debouncedSearch}
			onSearchChange={setSearch}
			scope={scope}
			onScopeChange={setScope}
			provider={provider}
			onProviderChange={setProvider}
			offset={offset}
			limit={PAGE_SIZE}
			onOffsetChange={setOffset}
			isLoading={isModelConfigsLoading || (!modelConfigsData && isModelConfigsFetching)}
			isError={queryFailed}
			errorMessage={queryErrorMessage}
			onRetry={() => refetch()}
		/>
	);
}