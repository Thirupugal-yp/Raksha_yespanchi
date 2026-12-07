import { Button } from "@/components/ui/button";
import { getErrorMessage, setSelectedPlugin, useAppDispatch, useAppSelector, useGetBuiltinPluginsQuery, useGetLoadedPluginsQuery, useGetPluginsQuery } from "@/lib/store";
import { Plugin } from "@/lib/types/plugins";
import { cn } from "@/lib/utils";
import { RbacOperation, RbacResource, useRbac } from "@enterprise/lib";
import { ListOrdered, PlusIcon, Puzzle } from "lucide-react";
import { useQueryState } from "nuqs";
import { useEffect, useMemo, useState } from "react";
import AddNewPluginSheet from "./sheets/addNewPluginSheet";
import PluginSequenceSheet from "./sheets/pluginSequenceSheet";
import { PluginsEmptyState } from "./views/pluginsEmptyState";
import PluginsView from "./views/pluginsView";

/** These start inside the gateway process. The page shows them, and they stay on. */
const ALWAYS_ON_PLUGINS = new Set([
	"governance",
	"logging",
	"prompts",
	"guardrails",
	"connectors",
	"compat",
	"model-catalog-resolver",
]);

function mergePluginCatalog(stored: Plugin[] | undefined, builtins: string[] | undefined, loaded: string[] | undefined): Plugin[] {
	const loadedSet = new Set(loaded ?? []);
	const storedByName = new Map((stored ?? []).map((plugin) => [plugin.name, plugin]));
	const order: string[] = [];
	const seen = new Set<string>();
	const addName = (name: string) => {
		if (!name || seen.has(name)) return;
		seen.add(name);
		order.push(name);
	};
	for (const name of builtins ?? []) addName(name);
	for (const name of loaded ?? []) addName(name);
	for (const plugin of stored ?? []) addName(plugin.name);

	return order.map((name) => {
		const storedPlugin = storedByName.get(name);
		const running = loadedSet.has(name);
		if (!storedPlugin) {
			return {
				name,
				enabled: running,
				config: {},
				isCustom: false,
				status: { name, status: running ? "active" : "disabled", logs: [], types: [] },
			};
		}
		// List indicator follows the Enabled toggle: grey only when disabled in config.
		// Enabled-but-not-yet-loaded stays "active" (not grey); hard runtime failures stay "error".
		const runtime = !storedPlugin.enabled
			? "disabled"
			: running || storedPlugin.status?.status === "active"
				? "active"
				: storedPlugin.status?.status === "error"
					? "error"
					: "active";
		return {
			...storedPlugin,
			status: {
				name,
				status: runtime,
				logs: storedPlugin.status?.logs ?? [],
				types: storedPlugin.status?.types ?? [],
			},
		};
	});
}

export default function PluginsPage() {
	const dispatch = useAppDispatch();
	const hasCreatePluginAccess = useRbac(RbacResource.Plugins, RbacOperation.Create);
	const hasUpdatePluginAccess = useRbac(RbacResource.Plugins, RbacOperation.Update);
	const { data: plugins, isLoading, isError, error, refetch } = useGetPluginsQuery();
	const { data: builtinNames, isLoading: builtinsLoading, isError: builtinsError, refetch: refetchBuiltins } = useGetBuiltinPluginsQuery();
	const { data: loadedNames, refetch: refetchLoaded } = useGetLoadedPluginsQuery();
	const selectedPlugin = useAppSelector((state) => state.plugin.selectedPlugin);
	const [selectedPluginId, setSelectedPluginId] = useQueryState("plugin");
	const visiblePlugins = useMemo(() => mergePluginCatalog(plugins, builtinNames, loadedNames), [plugins, builtinNames, loadedNames]);
	const customPlugins = useMemo(() => visiblePlugins.filter((plugin) => plugin.isCustom), [visiblePlugins]);
	const [isSheetOpen, setIsSheetOpen] = useState(false);
	const [isSequenceSheetOpen, setIsSequenceSheetOpen] = useState(false);

	const handleAddNew = () => {
		setIsSheetOpen(true);
	};

	const handleCloseSheet = () => {
		setIsSheetOpen(false);
	};

	useEffect(() => {
		if (!selectedPluginId) return;
		const plugin = visiblePlugins.find((plugin) => plugin.name === selectedPluginId);
		if (plugin) {
			dispatch(setSelectedPlugin(plugin));
		}
	}, [selectedPluginId, visiblePlugins]);

	useEffect(() => {
		if (selectedPluginId) return;
		if (!selectedPlugin) {
			setSelectedPluginId(visiblePlugins[0]?.name ?? "");
			return;
		}
		setSelectedPluginId(selectedPlugin?.name ?? "");
	}, [visiblePlugins]);

	const catalogLoading = isLoading || builtinsLoading;
	const catalogError = (isError || builtinsError) && visiblePlugins.length === 0;

	if (catalogError && !catalogLoading) {
		return (
			<div className="flex min-h-[50vh] w-full max-w-full min-w-0 flex-col items-center justify-center gap-3 text-center">
				<p className="text-destructive text-sm font-medium">Failed to load plugins</p>
				{error ? <p className="text-muted-foreground max-w-md text-xs">{getErrorMessage(error)}</p> : null}
				<Button
					type="button"
					variant="outline"
					size="sm"
					onClick={() => {
						refetch();
						refetchBuiltins();
						refetchLoaded();
					}}
					data-testid="plugins-retry-btn"
				>
					Retry
				</Button>
			</div>
		);
	}

	if (visiblePlugins.length === 0 && !catalogLoading) {
		return (
			<div className="w-full max-w-full min-w-0">
				<PluginsEmptyState onCreateClick={handleAddNew} canCreate={hasCreatePluginAccess} />
				<AddNewPluginSheet
					open={isSheetOpen}
					onClose={handleCloseSheet}
					onCreate={(pluginName) => {
						setSelectedPluginId(pluginName);
					}}
				/>
			</div>
		);
	}

	return (
		<div className="w-full max-w-full min-w-0">
			<div className="flex flex-row gap-4">
				<div className="flex min-w-[250px] flex-col gap-2 pb-10">
					<div className="rounded-md bg-zinc-50/50 p-4 dark:bg-zinc-800/20">
						<div className="mb-4">
							<div className="text-muted-foreground mb-2 text-xs font-medium">Plugins</div>
							{visiblePlugins.map((plugin) => (
								<button
									type="button"
									key={plugin.name}
									data-testid="plugin-list-item"
									aria-current={selectedPlugin?.name === plugin.name ? "page" : undefined}
									className={cn(
										"mb-1 flex max-h-[32px] w-full items-center gap-2 rounded-sm border px-3 py-1.5 text-sm",
										selectedPlugin?.name === plugin.name
											? "bg-secondary opacity-100 hover:opacity-100"
											: "hover:bg-secondary cursor-pointer border-transparent opacity-100 hover:border",
									)}
									onClick={() => {
										setSelectedPluginId(plugin.name);
									}}
								>
									<div className="flex min-w-0 flex-row items-center gap-2">
										<Puzzle className="text-muted-foreground size-3.5 shrink-0" />
										<span className="truncate">{plugin.name}</span>
										<span className="text-muted-foreground text-[10px]">{plugin.isCustom ? "custom" : "built-in"}</span>
									</div>
									<div
										className={cn(
											"ml-auto h-2 w-2 rounded-full",
											plugin.status?.status === "active"
												? "animate-pulse bg-green-800 dark:bg-green-200"
												: plugin.status?.status === "disabled"
													? "bg-zinc-400 dark:bg-zinc-600"
													: "animate-pulse bg-red-800 dark:bg-red-400",
										)}
									/>
								</button>
							))}
							<div className="my-4 flex flex-col gap-2">
								<Button
									data-testid="plugins-create-button"
									variant="outline"
									size="sm"
									className="w-full justify-start"
									disabled={!hasCreatePluginAccess}
									onClick={(e) => {
										e.preventDefault();
										e.stopPropagation();
										handleAddNew();
									}}
								>
									<PlusIcon className="h-4 w-4" />
									<div className="text-xs">Install New Plugin</div>
								</Button>
								{customPlugins && customPlugins.length > 0 && (
									<Button
										variant="outline"
										size="sm"
										className="w-full justify-start"
										disabled={!hasUpdatePluginAccess}
										onClick={() => setIsSequenceSheetOpen(true)}
										data-testid="plugins-sequence-button"
									>
										<ListOrdered className="h-4 w-4" />
										<div className="text-xs">Edit Plugin Sequence</div>
									</Button>
								)}
							</div>
						</div>
					</div>
				</div>
				<PluginsView
					runtimeLocked={!selectedPlugin?.isCustom && ALWAYS_ON_PLUGINS.has(selectedPlugin?.name ?? "")}
					onDelete={() => {
						setSelectedPluginId(visiblePlugins.find((plugin) => plugin.isCustom)?.name ?? visiblePlugins[0]?.name ?? "");
					}}
					onCreate={(pluginName) => {
						setSelectedPluginId(pluginName ?? "");
					}}
				/>
			</div>
			<AddNewPluginSheet
				open={isSheetOpen}
				onClose={handleCloseSheet}
				onCreate={(pluginName) => {
					setSelectedPluginId(pluginName);
				}}
			/>
			<PluginSequenceSheet open={isSequenceSheetOpen} onClose={() => setIsSequenceSheetOpen(false)} plugins={plugins ?? []} />
		</div>
	);
}