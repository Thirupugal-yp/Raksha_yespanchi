import { QueryErrorBanner } from "@/components/queryErrorBanner";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdownMenu";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { DataTablePagination } from "@/components/table/dataTablePagination";
import { PIN_SHADOW_RIGHT } from "@/components/table/columnPinning";
import { useDebouncedValue } from "@/hooks/useDebounce";
import { ProviderIconType, RenderProviderIcon } from "@/lib/constants/icons";
import { getProviderLabel } from "@/lib/constants/logs";
import {
	getErrorMessage,
	useDeletePricingOverrideMutation,
	useGetPricingOverridesQuery,
	useGetProvidersQuery,
	useGetVirtualKeysQuery,
} from "@/lib/store";
import { useGetAllKeysQuery } from "@/lib/store/apis/providersApi";
import { PricingOverride, PricingOverrideScopeKind } from "@/lib/types/governance";
import { RbacOperation, RbacResource, useRbac } from "@enterprise/lib";
import { Link, useLocation } from "@tanstack/react-router";
import { ChevronLeft, ChevronRight, Edit, MoreHorizontal, Plus, Search, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import PricingOverrideSheet from "./pricingOverrideSheet";
import { PricingOverridesEmptyState } from "./pricingOverridesEmptyState";

function PricingOverrideActionsMenu({
	row,
	onEdit,
	onDelete,
	canUpdate = true,
	canDelete = true,
}: {
	row: PricingOverride;
	onEdit: (row: PricingOverride) => void;
	onDelete: (row: PricingOverride) => void;
	canUpdate?: boolean;
	canDelete?: boolean;
}) {
	const [isOpen, setIsOpen] = useState(false);

	return (
		<DropdownMenu open={isOpen} onOpenChange={setIsOpen}>
			<DropdownMenuTrigger asChild onClick={(event) => event.stopPropagation()}>
				<Button
					variant="ghost"
					size="icon"
					className="h-8 w-8"
					aria-label={`Actions for pricing override ${row.name || row.id}`}
					data-testid={`pricing-override-actions-btn-${row.id}`}
				>
					<MoreHorizontal className="h-4 w-4" />
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align="end">
				<DropdownMenuItem
					data-testid={`pricing-override-edit-btn-${row.id}`}
					className="cursor-pointer"
					disabled={!canUpdate}
					onSelect={(e) => {
						e.preventDefault();
						onEdit(row);
						setIsOpen(false);
					}}
				>
					<Edit className="h-4 w-4" />
					Edit
				</DropdownMenuItem>
				<DropdownMenuItem
					data-testid={`pricing-override-delete-btn-${row.id}`}
					variant="destructive"
					className="cursor-pointer"
					disabled={!canDelete}
					onSelect={(e) => {
						e.preventDefault();
						onDelete(row);
						setIsOpen(false);
					}}
				>
					<Trash2 className="h-4 w-4" />
					Delete
				</DropdownMenuItem>
			</DropdownMenuContent>
		</DropdownMenu>
	);
}

type ScopeFilter = "all" | PricingOverrideScopeKind;

function parseScopeKind(value: string | null): ScopeFilter {
	if (
		value === "global" ||
		value === "provider" ||
		value === "provider_key" ||
		value === "virtual_key" ||
		value === "virtual_key_provider" ||
		value === "virtual_key_provider_key"
	) {
		return value;
	}
	return "all";
}

// Returns the top-level scope label: "Global" or the virtual key name.
function scopeLabel(override: PricingOverride, virtualKeyMap: Map<string, string>): string {
	const scopeKind = resolveScopeKind(override);
	if (override.virtual_key_id && scopeKind.startsWith("virtual_key")) {
		return virtualKeyMap.get(override.virtual_key_id) || "Virtual Key";
	}
	switch (scopeKind) {
		case "provider":
			return "Provider";
		case "provider_key":
			return "Provider Key";
		default:
			return "Global";
	}
}

// Returns the key label for the override, or "-" when no specific key is scoped.
function keyLabel(override: PricingOverride, keyLabelMap: Map<string, string>): string {
	if (!override.provider_key_id) {
		if (!override.provider_id) return "-";
		return "All Keys";
	}
	return keyLabelMap.get(override.provider_key_id) || override.provider_key_id;
}

// Returns the provider label for the override, or "-" if not applicable.
function providerLabel(override: PricingOverride, providerMap: Map<string, string>, keyProviderMap: Map<string, string>): string {
	const scopeKind = resolveScopeKind(override);
	switch (scopeKind) {
		case "provider":
		case "virtual_key_provider":
			return providerMap.get(override.provider_id || "") || override.provider_id || "-";
		case "provider_key":
		case "virtual_key_provider_key": {
			const keyID = override.provider_key_id || "";
			return providerMap.get(keyProviderMap.get(keyID) || "") || keyProviderMap.get(keyID) || "-";
		}
		default:
			return "-";
	}
}

function resolveScopeKind(override: PricingOverride): PricingOverrideScopeKind {
	if (
		override.scope_kind === "global" ||
		override.scope_kind === "provider" ||
		override.scope_kind === "provider_key" ||
		override.scope_kind === "virtual_key" ||
		override.scope_kind === "virtual_key_provider" ||
		override.scope_kind === "virtual_key_provider_key"
	) {
		return override.scope_kind;
	}
	if (override.virtual_key_id) {
		if (override.provider_key_id) return "virtual_key_provider_key";
		if (override.provider_id) return "virtual_key_provider";
		return "virtual_key";
	}
	if (override.provider_key_id) return "provider_key";
	if (override.provider_id) return "provider";
	return "global";
}

const PAGE_SIZE = 25;

export default function ScopedPricingOverridesView() {
	const location = useLocation();
	const searchParams = useMemo(() => new URLSearchParams(location.searchStr), [location.searchStr]);
	// The route layout grants view access via PricingOverrides, Settings or Governance, so
	// write access must honour PricingOverrides too (not only Settings).
	const overridesUpdate = useRbac(RbacResource.PricingOverrides, RbacOperation.Update);
	const overridesCreate = useRbac(RbacResource.PricingOverrides, RbacOperation.Create);
	const overridesDelete = useRbac(RbacResource.PricingOverrides, RbacOperation.Delete);
	const settingsUpdate = useRbac(RbacResource.Settings, RbacOperation.Update);
	const settingsCreate = useRbac(RbacResource.Settings, RbacOperation.Create);
	const settingsDelete = useRbac(RbacResource.Settings, RbacOperation.Delete);
	const canUpdate = overridesUpdate || settingsUpdate;
	const canCreate = overridesCreate || settingsCreate || canUpdate;
	const canDelete = overridesDelete || settingsDelete || canUpdate;

	const [scopeKind, setScopeKind] = useState<ScopeFilter>(() => parseScopeKind(searchParams.get("scope_kind")));
	const [virtualKeyID, setVirtualKeyID] = useState(() => (searchParams.get("virtual_key_id") || "").trim());
	const [providerID, setProviderID] = useState(() => (searchParams.get("provider_id") || "").trim());
	const [providerKeyID, setProviderKeyID] = useState(() => (searchParams.get("provider_key_id") || "").trim());

	const [search, setSearch] = useState("");
	const [offset, setOffset] = useState(0);
	const [pageSize, setPageSize] = useState(25);
	const debouncedSearch = useDebouncedValue(search, 300);

	useEffect(() => {
		setScopeKind(parseScopeKind(searchParams.get("scope_kind")));
		setVirtualKeyID((searchParams.get("virtual_key_id") || "").trim());
		setProviderID((searchParams.get("provider_id") || "").trim());
		setProviderKeyID((searchParams.get("provider_key_id") || "").trim());
	}, [searchParams]);

	// Reset to first page when filters or search change
	useEffect(() => {
		setOffset(0);
	}, [scopeKind, virtualKeyID, providerID, providerKeyID, debouncedSearch]);

	const queryArgs = useMemo(
		() => ({
			scopeKind: scopeKind === "all" ? undefined : scopeKind,
			virtualKeyID: virtualKeyID || undefined,
			providerID: providerID || undefined,
			providerKeyID: providerKeyID || undefined,
			limit: pageSize,
			offset,
			search: debouncedSearch || undefined,
		}),
		[scopeKind, virtualKeyID, providerID, providerKeyID, pageSize, offset, debouncedSearch],
	);

	const { data, isLoading, error, refetch, isError } = useGetPricingOverridesQuery(queryArgs);

	// Snap offset back when total shrinks past current page
	const totalCount = data?.total_count ?? 0;
	useEffect(() => {
		if (offset < totalCount) return;
		setOffset(totalCount === 0 ? 0 : Math.floor((totalCount - 1) / PAGE_SIZE) * PAGE_SIZE);
	}, [totalCount, offset]);
	const { data: providersData, isError: providersFailed, error: providersError } = useGetProvidersQuery();
	const { data: virtualKeysData, isError: virtualKeysFailed, error: virtualKeysError } = useGetVirtualKeysQuery();
	const { data: allKeysData = [], isError: allKeysFailed, error: allKeysError } = useGetAllKeysQuery();
	const auxLookupFailed = providersFailed || virtualKeysFailed || allKeysFailed;
	const auxLookupError = providersError || virtualKeysError || allKeysError;
	const [deleteOverride, { isLoading: isDeleting }] = useDeletePricingOverrideMutation();

	useEffect(() => {
		if (error) {
			toast.error("Failed to load pricing overrides", { description: getErrorMessage(error) });
		}
	}, [error]);

	const [isDrawerOpen, setIsDrawerOpen] = useState(false);
	const [editingOverride, setEditingOverride] = useState<PricingOverride | null>(null);
	const [deleteTarget, setDeleteTarget] = useState<PricingOverride | null>(null);

	const rows = data?.pricing_overrides ?? [];
	const providers = useMemo(() => providersData ?? [], [providersData]);
	const virtualKeys = useMemo(() => virtualKeysData?.virtual_keys ?? [], [virtualKeysData]);

	const providerMap = useMemo(() => new Map<string, string>(providers.map((provider) => [provider.name, provider.name])), [providers]);
	const providerKeyOptions = useMemo(
		() =>
			allKeysData.map((key) => ({
				id: key.key_id,
				label: key.name || key.key_id,
				providerName: key.provider,
			})),
		[allKeysData],
	);
	const providerKeyProviderMap = useMemo(
		() => new Map<string, string>(providerKeyOptions.map((key) => [key.id, key.providerName])),
		[providerKeyOptions],
	);
	const providerKeyLabelMap = useMemo(
		() => new Map<string, string>(providerKeyOptions.map((key) => [key.id, key.label])),
		[providerKeyOptions],
	);
	const virtualKeyMap = useMemo(() => new Map<string, string>(virtualKeys.map((vk) => [vk.id, vk.name])), [virtualKeys]);

	const createScopeLock = useMemo(() => {
		if (scopeKind === "all") return undefined;
		return {
			scopeKind,
			virtualKeyID: virtualKeyID || undefined,
			providerID: providerID || undefined,
			providerKeyID: providerKeyID || undefined,
			label: `${scopeKind}${virtualKeyID || providerID || providerKeyID ? " (filtered)" : ""}`,
		};
	}, [scopeKind, virtualKeyID, providerID, providerKeyID]);

	const openCreateDrawer = () => {
		setEditingOverride(null);
		setIsDrawerOpen(true);
	};

	const openEditDrawer = (override: PricingOverride) => {
		setEditingOverride(override);
		setIsDrawerOpen(true);
	};

	const handleDeleteConfirm = async () => {
		if (!deleteTarget) return;
		try {
			await deleteOverride(deleteTarget.id).unwrap();
			toast.success("Pricing override deleted");
			setDeleteTarget(null);
		} catch (deleteError) {
			toast.error("Failed to delete pricing override", { description: getErrorMessage(deleteError) });
		}
	};

	const hasActiveFilters = debouncedSearch || scopeKind !== "all" || virtualKeyID || providerID || providerKeyID;

	if (isError && !isLoading) {
		return (
			<div className="flex flex-col items-center justify-center gap-3 py-16 text-center">
				<p className="text-destructive text-sm font-medium">Failed to load pricing overrides</p>
				{error ? <p className="text-muted-foreground max-w-md text-xs">{getErrorMessage(error)}</p> : null}
				<Button type="button" variant="outline" size="sm" onClick={() => refetch()} data-testid="pricing-overrides-retry-btn">
					Retry
				</Button>
			</div>
		);
	}

	if (!isLoading && !error && totalCount === 0 && !hasActiveFilters) {
		return (
			<>
				<PricingOverridesEmptyState onCreateClick={openCreateDrawer} canCreate={canCreate} />
				<PricingOverrideSheet
					open={isDrawerOpen}
					onOpenChange={setIsDrawerOpen}
					editingOverride={editingOverride}
					scopeLock={createScopeLock}
				/>
			</>
		);
	}

	return (
		<div className="flex flex-col overflow-y-auto">
			<div className="mb-4 flex items-center justify-between gap-4">
				<div>
					<h2 className="text-lg font-semibold tracking-tight">Pricing Overrides</h2>
					<p className="text-muted-foreground text-sm">
						Custom rates by global / provider / virtual key scope. Base catalog prices come from{" "}
						<Link to="/workspace/custom-pricing" className="text-primary underline underline-offset-2">
							Model Settings
						</Link>{" "}
						sync; overrides apply at cost calculation time.
					</p>
				</div>
				<Button data-testid="pricing-override-create-btn" onClick={openCreateDrawer} className="gap-2" disabled={!canCreate}>
					<Plus className="h-4 w-4" />
					<span className="hidden sm:inline">New Override</span>
				</Button>
			</div>

			{auxLookupFailed ? (
				<QueryErrorBanner
					className="mb-4"
					testId="pricing-overrides-aux-query-error"
					message={
						getErrorMessage(auxLookupError) ||
						"Failed to load providers, virtual keys, or provider keys. Scope labels may be incomplete."
					}
				/>
			) : null}

			{/* Search + scope filters */}
			<div className="mb-4 flex flex-wrap items-center gap-3">
				<div className="relative min-w-[220px] flex-1">
					<Search className="text-muted-foreground absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
					<Input
						aria-label="Search pricing overrides by name"
						placeholder="Search by name..."
						value={search}
						onChange={(e) => setSearch(e.target.value)}
						className="pl-9"
						data-testid="pricing-overrides-search-input"
					/>
				</div>
				<Select
					value={scopeKind}
					onValueChange={(v) => {
						const next = parseScopeKind(v);
						setScopeKind(next);
						if (!next.startsWith("virtual_key")) setVirtualKeyID("");
					}}
				>
					<SelectTrigger className="w-[200px]" data-testid="pricing-overrides-filter-scope">
						<SelectValue placeholder="Scope" />
					</SelectTrigger>
					<SelectContent>
						<SelectItem value="all">All scopes</SelectItem>
						<SelectItem value="global">Global</SelectItem>
						<SelectItem value="provider">Provider</SelectItem>
						<SelectItem value="provider_key">Provider Key</SelectItem>
						<SelectItem value="virtual_key">Virtual Key</SelectItem>
						<SelectItem value="virtual_key_provider">VK + Provider</SelectItem>
						<SelectItem value="virtual_key_provider_key">VK + Provider Key</SelectItem>
					</SelectContent>
				</Select>
				{scopeKind.startsWith("virtual_key") ? (
					<Select
						value={virtualKeyID || "all"}
						onValueChange={(v) => {
							setVirtualKeyID(v === "all" ? "" : v);
						}}
					>
						<SelectTrigger className="w-[200px]" data-testid="pricing-overrides-filter-vk">
							<SelectValue placeholder="Virtual key" />
						</SelectTrigger>
						<SelectContent>
							<SelectItem value="all">All virtual keys</SelectItem>
							{virtualKeys.map((vk) => (
								<SelectItem key={vk.id} value={vk.id}>
									{vk.name}
								</SelectItem>
							))}
						</SelectContent>
					</Select>
				) : null}
			</div>

			<div className="mb-2 overflow-hidden rounded-sm border">
				{isLoading ? (
					<div className="p-4 text-sm">Loading overrides...</div>
				) : (
					<Table containerClassName="h-full overflow-auto">
						<TableHeader className="bg-muted sticky top-0 z-10">
							<TableRow className="bg-muted/50">
								<TableHead className="font-semibold">Name</TableHead>
								<TableHead className="font-semibold">Scope</TableHead>
								<TableHead className="font-semibold">Provider</TableHead>
								<TableHead className="font-semibold">Key</TableHead>
								<TableHead className="font-semibold">Model</TableHead>
								<TableHead className={`bg-muted sticky right-0 z-30 w-[50px] text-right font-semibold ${PIN_SHADOW_RIGHT}`}>
									Actions
								</TableHead>
							</TableRow>
						</TableHeader>
						<TableBody>
							{rows.length === 0 ? (
								<TableRow>
									<TableCell colSpan={6} className="h-24 text-center">
										<span className="text-muted-foreground text-sm">No matching pricing overrides found.</span>
									</TableCell>
								</TableRow>
							) : (
								rows.map((row) => (
									<TableRow
										key={row.id}
										className="group hover:bg-muted/50 cursor-pointer transition-colors"
										onClick={() => canUpdate && openEditDrawer(row)}
										data-testid={`pricing-override-row-${row.id}`}
									>
										<TableCell>{row.name || "-"}</TableCell>
										<TableCell>
											<Badge variant="secondary">{scopeLabel(row, virtualKeyMap)}</Badge>
										</TableCell>
										<TableCell>
											{(() => {
												const name = providerLabel(row, providerMap, providerKeyProviderMap);
												if (name === "-") return <span className="text-muted-foreground text-sm">-</span>;
												return (
													<div className="flex items-center gap-1.5">
														<RenderProviderIcon provider={name as ProviderIconType} size="sm" className="h-4 w-4 shrink-0" />
														<span className="text-sm">{getProviderLabel(name)}</span>
													</div>
												);
											})()}
										</TableCell>
										<TableCell>{keyLabel(row, providerKeyLabelMap)}</TableCell>
										<TableCell>{row.pattern}</TableCell>
										<TableCell
											className={`group-hover:bg-muted dark:bg-card dark:group-hover:bg-muted sticky right-0 z-20 bg-white text-right ${PIN_SHADOW_RIGHT}`}
											onClick={(e) => e.stopPropagation()}
										>
											<div className="flex items-center justify-center">
												<PricingOverrideActionsMenu
													row={row}
													onEdit={openEditDrawer}
													onDelete={setDeleteTarget}
													canUpdate={canUpdate}
													canDelete={canDelete}
												/>
											</div>
										</TableCell>
									</TableRow>
								))
							)}
						</TableBody>
					</Table>
				)}
			</div>

			{/* Standard DataTable Pagination Footer */}
			<DataTablePagination
				offset={offset}
				limit={pageSize}
				totalCount={totalCount}
				onOffsetChange={setOffset}
				onLimitChange={setPageSize}
				itemLabel="pricing overrides"
				perPageLabel="Overrides per page"
				dataTestId="pricing-overrides-pagination"
			/>

			<PricingOverrideSheet
				open={isDrawerOpen}
				onOpenChange={setIsDrawerOpen}
				editingOverride={editingOverride}
				scopeLock={createScopeLock}
			/>

			<AlertDialog open={!!deleteTarget} onOpenChange={(open) => (!open ? setDeleteTarget(null) : undefined)}>
				<AlertDialogContent>
					<AlertDialogHeader>
						<AlertDialogTitle>Delete Pricing Override</AlertDialogTitle>
						<AlertDialogDescription>
							Are you sure you want to delete &quot;{deleteTarget?.name}&quot;? This action cannot be undone.
						</AlertDialogDescription>
					</AlertDialogHeader>
					<AlertDialogFooter>
						<AlertDialogCancel data-testid="pricing-override-delete-cancel-btn" disabled={isDeleting}>
							Cancel
						</AlertDialogCancel>
						<AlertDialogAction
							data-testid="pricing-override-delete-confirm-btn"
							onClick={(e) => {
								e.preventDefault();
								void handleDeleteConfirm();
							}}
							disabled={isDeleting}
							className="bg-destructive hover:bg-destructive/90"
						>
							{isDeleting ? "Deleting..." : "Delete"}
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>
		</div>
	);
}