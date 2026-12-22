import FullPageLoader from "@/components/fullPageLoader";
import { QueryErrorBanner } from "@/components/queryErrorBanner";
import { Badge } from "@/components/ui/badge";
import {
	getErrorMessage,
	setSelectedPlugin,
	useAppDispatch,
	useCreatePluginMutation,
	useDeletePluginMutation,
	useGetPluginsQuery,
} from "@/lib/store";
import { RbacOperation, RbacResource, useRbac } from "@enterprise/lib";
import { cn } from "@/lib/utils";
import {
	useDeleteConnectorMutation,
	useGetConnectorsQuery,
	useUpdateConnectorMutation,
} from "@enterprise/lib/store/apis/connectorsApi";
import { Cable, Eye, Trash2 } from "lucide-react";
import { useTheme } from "next-themes";
import { useQueryState } from "nuqs";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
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
import { AddConnectorDropdown } from "./addConnectorDropdown";
import BigQueryView from "./plugins/bigqueryView";
import DatadogView from "./plugins/datadogView";
import KafkaView from "./plugins/kafkaView";
import NewrelicView from "./plugins/newRelicView";
import OtelView from "./plugins/otelView";
import PrometheusView from "./plugins/prometheusView";
import PubSubView from "./plugins/pubsubView";

type SupportedPlatform = {
	id: string;
	name: string;
	icon: React.ReactNode;
	kind: "plugin" | "connector";
	pluginName?: string;
	tag?: string;
	disabled?: boolean;
};

const ENTERPRISE_CONNECTOR_IDS = new Set(["datadog", "bigquery", "kafka", "pubsub", "newrelic"]);

const supportedPlatformsList = (_resolvedTheme: string): SupportedPlatform[] => [
	{
		id: "otel",
		name: "Open Telemetry",
		kind: "plugin",
		pluginName: "otel",
		icon: (
			<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width={21} height={21}>
				<path
					fill="#f5a800"
					d="M67.648 69.797c-5.246 5.25-5.246 13.758 0 19.008 5.25 5.246 13.758 5.246 19.004 0 5.25-5.25 5.25-13.758 0-19.008-5.246-5.246-13.754-5.246-19.004 0Zm14.207 14.219a6.649 6.649 0 0 1-9.41 0 6.65 6.65 0 0 1 0-9.407 6.649 6.649 0 0 1 9.41 0c2.598 2.586 2.598 6.809 0 9.407ZM86.43 3.672l-8.235 8.234a4.17 4.17 0 0 0 0 5.875l32.149 32.149a4.17 4.17 0 0 0 5.875 0l8.234-8.235c1.61-1.61 1.61-4.261 0-5.87L92.29 3.671a4.159 4.159 0 0 0-5.86 0ZM28.738 108.895a3.763 3.763 0 0 0 0-5.31l-4.183-4.187a3.768 3.768 0 0 0-5.313 0l-8.644 8.649-.016.012-2.371-2.375c-1.313-1.313-3.45-1.313-4.75 0-1.313 1.312-1.313 3.449 0 4.75l14.246 14.242a3.353 3.353 0 0 0 4.746 0c1.3-1.313 1.313-3.45 0-4.746l-2.375-2.375.016-.012Zm0 0"
				/>
				<path
					fill="#425cc7"
					d="M72.297 27.313 54.004 45.605c-1.625 1.625-1.625 4.301 0 5.926L65.3 62.824c7.984-5.746 19.18-5.035 26.363 2.153l9.148-9.149c1.622-1.625 1.622-4.297 0-5.922L78.22 27.313a4.185 4.185 0 0 0-5.922 0ZM60.55 67.585l-6.672-6.672c-1.563-1.562-4.125-1.562-5.684 0l-23.53 23.54a4.036 4.036 0 0 0 0 5.687l13.331 13.332a4.036 4.036 0 0 0 5.688 0l15.132-15.157c-3.199-6.609-2.625-14.593 1.735-20.73Zm0 0"
				/>
			</svg>
		),
	},
	{
		id: "prometheus",
		name: "Prometheus",
		kind: "plugin",
		pluginName: "telemetry",
		icon: <img alt="Prometheus" src="/images/prometheus-logo.svg" width={21} height={21} className="-ml-0.5" />,
	},
	{
		id: "datadog",
		name: "Datadog",
		kind: "connector",
		icon: <img alt="Datadog" src="/images/datadog-logo.webp" width={32} height={32} className="-ml-0.5" />,
	},
	{
		id: "bigquery",
		name: "BigQuery",
		kind: "connector",
		icon: <img alt="BigQuery" src="/images/bigquery-logo.svg" width={21} height={21} className="-ml-0.5" />,
	},
	{
		id: "kafka",
		name: "Kafka",
		kind: "connector",
		icon: <img alt="Kafka" src="/images/kafka-logo.svg" width={21} height={21} className="-ml-0.5" />,
	},
	{
		id: "pubsub",
		name: "Pub/Sub",
		kind: "connector",
		icon: <img alt="Pub/Sub" src="/images/pubsub-logo.svg" width={21} height={21} className="-ml-0.5" />,
	},
	{
		id: "newrelic",
		name: "New Relic",
		kind: "connector",
		icon: (
			<svg viewBox="0 0 832.8 959.8" xmlns="http://www.w3.org/2000/svg" width="19" height="19">
				<path d="M672.6 332.3l160.2-92.4v480L416.4 959.8V775.2l256.2-147.6z" fill="#00ac69" />
				<path d="M416.4 184.6L160.2 332.3 0 239.9 416.4 0l416.4 239.9-160.2 92.4z" fill="#1ce783" />
				<path d="M256.2 572.3L0 424.6V239.9l416.4 240v479.9l-160.2-92.2z" fill="#1d252c" />
			</svg>
		),
	},
];

export default function ObservabilityView() {
	const dispatch = useAppDispatch();
	const {
		data: plugins,
		isLoading: isLoadingPlugins,
		isError: isPluginsError,
		error: pluginsError,
		refetch: refetchPlugins,
	} = useGetPluginsQuery();
	const {
		data: connectors,
		isLoading: isLoadingConnectors,
		isError: isConnectorsError,
		error: connectorsError,
		refetch: refetchConnectors,
	} = useGetConnectorsQuery();
	const [createPlugin] = useCreatePluginMutation();
	const [deletePlugin, { isLoading: isDeletingPlugin }] = useDeletePluginMutation();
	const [updateConnector] = useUpdateConnectorMutation();
	const [deleteConnector, { isLoading: isDeletingConnector }] = useDeleteConnectorMutation();
	const [selectedPluginId, setSelectedPluginId] = useQueryState("plugin");
	const { resolvedTheme } = useTheme();
	const hasCreateAccess = useRbac(RbacResource.Observability, RbacOperation.Create);
	const hasUpdateAccess = useRbac(RbacResource.Observability, RbacOperation.Update);
	const hasDeleteAccess = useRbac(RbacResource.Observability, RbacOperation.Delete);

	const [addingId, setAddingId] = useState<string | null>(null);
	const [removeDialogOpen, setRemoveDialogOpen] = useState(false);

	const supportedPlatforms = useMemo(() => supportedPlatformsList(resolvedTheme || "light"), [resolvedTheme]);

	const getPluginNameForTab = (tabId: string) => (tabId === "prometheus" ? "telemetry" : tabId);

	const addedIds = useMemo(() => {
		const ids = new Set<string>();
		for (const connector of connectors ?? []) {
			if (ENTERPRISE_CONNECTOR_IDS.has(connector.name)) {
				ids.add(connector.name);
			}
		}
		for (const plugin of plugins ?? []) {
			if (plugin.name === "otel") ids.add("otel");
			if (plugin.name === "telemetry") ids.add("prometheus");
		}
		return ids;
	}, [connectors, plugins]);

	const addedPlatforms = useMemo(
		() => supportedPlatforms.filter((platform) => addedIds.has(platform.id)),
		[supportedPlatforms, addedIds],
	);

	const existingInSidebar = useMemo(() => new Set(addedPlatforms.map((p) => p.id)), [addedPlatforms]);

	useEffect(() => {
		if (isLoadingPlugins || isLoadingConnectors) return;
		if (addedPlatforms.length === 0) {
			if (selectedPluginId) setSelectedPluginId(null);
			return;
		}
		if (!selectedPluginId || !addedIds.has(selectedPluginId)) {
			setSelectedPluginId(addedPlatforms[0].id);
			return;
		}
		const pluginName = getPluginNameForTab(selectedPluginId);
		const plugin = plugins?.find((p) => p.name === pluginName) ?? {
			name: selectedPluginId,
			enabled: false,
			config: {},
			isCustom: false,
			path: "",
		};
		dispatch(setSelectedPlugin(plugin));
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [plugins, connectors, selectedPluginId, addedIds, addedPlatforms, isLoadingPlugins, isLoadingConnectors]);

	const handleAddConnector = async (id: string) => {
		const platform = supportedPlatforms.find((p) => p.id === id);
		if (!platform) return;
		setAddingId(id);
		try {
			if (platform.kind === "connector") {
				await updateConnector({ name: id, enabled: false, config: {} }).unwrap();
			} else {
				const pluginName = platform.pluginName ?? id;
				await createPlugin({
					name: pluginName,
					path: "",
					enabled: false,
					config: pluginName === "otel" ? { profiles: [] } : { metrics_enabled: false },
				}).unwrap();
			}
			setSelectedPluginId(id);
			toast.success(`${platform.name} added`);
		} catch (err: any) {
			if (err?.status === 409) {
				setSelectedPluginId(id);
				return;
			}
			toast.error("Failed to add connector", { description: getErrorMessage(err) });
		} finally {
			setAddingId(null);
		}
	};

	const handleDelete = async () => {
		if (!selectedPluginId) return;
		const platform = supportedPlatforms.find((p) => p.id === selectedPluginId);
		if (!platform) return;
		try {
			if (platform.kind === "connector") {
				await deleteConnector(selectedPluginId).unwrap();
			} else {
				await deletePlugin(platform.pluginName ?? selectedPluginId).unwrap();
			}
			toast.success(`${platform.name} removed`);
			const remaining = addedPlatforms.filter((p) => p.id !== selectedPluginId);
			setSelectedPluginId(remaining[0]?.id ?? null);
			setRemoveDialogOpen(false);
		} catch (err) {
			toast.error("Failed to remove connector", { description: getErrorMessage(err) });
		}
	};

	const selectedPlatformName =
		supportedPlatforms.find((p) => p.id === selectedPluginId)?.name ?? selectedPluginId ?? "connector";

	const isDeleting = isDeletingConnector || isDeletingPlugin;
	const isLoading = isLoadingPlugins || isLoadingConnectors;
	const loadFailed = isPluginsError && isConnectorsError;
	const partialError =
		isPluginsError && !isConnectorsError
			? pluginsError
			: isConnectorsError && !isPluginsError
				? connectorsError
				: null;

	if (isLoading) {
		return <FullPageLoader />;
	}

	if (loadFailed) {
		return (
			<div className="flex min-h-[50vh] w-full flex-col items-center justify-center gap-3 text-center">
				<p className="text-destructive text-sm font-semibold">Failed to load connectors</p>
				<p className="text-muted-foreground max-w-md text-xs">
					{getErrorMessage(pluginsError || connectorsError)}
				</p>
				<Button
					type="button"
					variant="outline"
					size="sm"
					onClick={() => {
						void refetchPlugins();
						void refetchConnectors();
					}}
				>
					Retry
				</Button>
			</div>
		);
	}

	const addDropdown = (
		<AddConnectorDropdown
			disabled={!!addingId || !hasCreateAccess}
			existingInSidebar={existingInSidebar}
			knownConnectors={supportedPlatforms
				.filter((p) => (p.kind === "plugin" ? !isPluginsError : !isConnectorsError))
				.map(({ id, name, icon }) => ({ id, name, icon }))}
			onSelectConnector={handleAddConnector}
			variant={addedPlatforms.length === 0 ? "empty" : "default"}
		/>
	);

	if (addedPlatforms.length === 0) {
		return (
			<div className="flex min-h-[60vh] w-full flex-col items-center justify-center gap-4 py-16 text-center">
				{partialError ? (
					<QueryErrorBanner
						testId="connectors-partial-error"
						message={getErrorMessage(partialError) || "Some connectors failed to load."}
					/>
				) : null}
				<div className="text-muted-foreground">
					<Cable className="h-[5.5rem] w-[5.5rem]" strokeWidth={1} />
				</div>
				<div className="flex flex-col gap-1">
					<h1 className="text-muted-foreground text-xl font-medium">Add a connector to export traces</h1>
					<div className="text-muted-foreground mx-auto mt-2 max-w-[560px] text-sm font-normal">
						Connect Datadog, BigQuery, Kafka, Pub/Sub, New Relic, OpenTelemetry, or Prometheus — then enable and save.
					</div>
					<div className="mx-auto mt-6 flex flex-row flex-wrap items-center justify-center gap-2">{addDropdown}</div>
				</div>
			</div>
		);
	}

	return (
		<div className="flex h-full flex-row gap-4">
			<div className="flex flex-col">
				<div className="flex w-[270px] flex-col gap-2 pb-10">
					<div className="rounded-md bg-zinc-100/10 p-4 dark:bg-zinc-800/20">
						<div className="flex flex-col gap-1">
							<div className="text-muted-foreground mb-2 text-xs font-medium">Connectors</div>
							{addedPlatforms.map((tab) => (
								<button
									type="button"
									key={tab.id}
									disabled={!!tab.disabled}
									data-testid={`observability-provider-btn-${tab.id}`}
									aria-disabled={tab.disabled ? true : undefined}
									aria-current={selectedPluginId === tab.id ? "page" : undefined}
									className={cn(
										"mb-1 flex max-h-[32px] w-full items-center gap-2 rounded-sm border px-3 py-1.5 text-sm",
										tab.disabled ? "opacity-50" : "",
										selectedPluginId === tab.id
											? "bg-secondary opacity-100 hover:opacity-100"
											: tab.disabled
												? "border-none"
												: "hover:bg-secondary cursor-pointer border-transparent opacity-100 hover:border",
									)}
									onClick={() => {
										if (tab.disabled) return;
										setSelectedPluginId(tab.id);
									}}
								>
									<div className="w-[24px]">{tab.icon}</div> {tab.name}
									{tab.tag && (
										<Badge variant="secondary" className="text-muted-foreground ml-auto text-[10px] font-medium">
											{tab.tag.toUpperCase()}
										</Badge>
									)}
								</button>
							))}
							<div className="mt-2">{addDropdown}</div>
							{selectedPluginId && addedIds.has(selectedPluginId) ? (
								<Button
									type="button"
									variant="outline"
									size="sm"
									className="mt-2 w-full justify-start gap-2 border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive"
									disabled={isDeleting || !hasDeleteAccess}
									onClick={() => setRemoveDialogOpen(true)}
									data-testid="observability-remove-connector-btn"
								>
									<Trash2 className="h-3.5 w-3.5" />
									<span className="text-xs">Remove {selectedPlatformName}</span>
								</Button>
							) : null}
						</div>
					</div>
				</div>
			</div>
			<div className="w-full pt-4">
				{partialError ? (
					<div className="mb-3 flex items-center justify-between gap-2">
						<QueryErrorBanner
							testId="connectors-partial-error"
							message={getErrorMessage(partialError) || "Some connectors failed to load."}
						/>
						<Button
							type="button"
							variant="outline"
							size="sm"
							onClick={() => {
								if (isPluginsError) void refetchPlugins();
								if (isConnectorsError) void refetchConnectors();
							}}
						>
							Retry
						</Button>
					</div>
				) : null}
				{!hasUpdateAccess && (
					<div className="flex items-center gap-2 rounded-md bg-amber-500/10 border border-amber-500/30 px-3 py-2 text-xs text-amber-600 dark:text-amber-400 font-medium mb-3" data-testid="observability-view-only-banner">
						<Eye className="h-4 w-4 shrink-0" />
						<span>View-only access: connectors cannot be added, modified, or removed.</span>
					</div>
				)}
				{selectedPluginId === "prometheus" && <PrometheusView onDelete={() => setRemoveDialogOpen(true)} isDeleting={isDeleting} />}
				{selectedPluginId === "otel" && <OtelView onDelete={() => setRemoveDialogOpen(true)} isDeleting={isDeleting} />}
				{selectedPluginId === "kafka" && <KafkaView onDelete={() => setRemoveDialogOpen(true)} isDeleting={isDeleting} />}
				{selectedPluginId === "datadog" && <DatadogView onDelete={() => setRemoveDialogOpen(true)} isDeleting={isDeleting} />}
				{selectedPluginId === "bigquery" && <BigQueryView onDelete={() => setRemoveDialogOpen(true)} isDeleting={isDeleting} />}
				{selectedPluginId === "pubsub" && <PubSubView onDelete={() => setRemoveDialogOpen(true)} isDeleting={isDeleting} />}
				{selectedPluginId === "newrelic" && <NewrelicView onDelete={() => setRemoveDialogOpen(true)} isDeleting={isDeleting} />}
			</div>

			<AlertDialog open={removeDialogOpen} onOpenChange={setRemoveDialogOpen}>
				<AlertDialogContent>
					<AlertDialogHeader>
						<AlertDialogTitle>Remove {selectedPlatformName}?</AlertDialogTitle>
						<AlertDialogDescription>
							This removes the connector from your workspace. You can add it again later from Add New Connector.
						</AlertDialogDescription>
					</AlertDialogHeader>
					<AlertDialogFooter>
						<AlertDialogCancel disabled={isDeleting}>Cancel</AlertDialogCancel>
						<AlertDialogAction
							onClick={(e) => {
								e.preventDefault();
								void handleDelete();
							}}
							disabled={isDeleting}
							className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
							data-testid="observability-remove-connector-confirm"
						>
							{isDeleting ? "Removing…" : "Remove"}
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>
		</div>
	);
}
