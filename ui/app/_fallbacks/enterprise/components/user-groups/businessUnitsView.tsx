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
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ComboboxSelect } from "@/components/ui/combobox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import NumberAndSelect from "@/components/ui/numberAndSelect";
import { Progress } from "@/components/ui/progress";
import { budgetDurationOptions, resetDurationLabels, resetDurationOptions } from "@/lib/constants/governance";
import { formatCurrency } from "@/lib/utils/governance";
import { cn } from "@/lib/utils";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { getErrorMessage, useGetCustomersQuery, useGetTeamsQuery } from "@/lib/store";
import {
	useAssignBusinessUnitTeamMutation,
	useCreateBusinessUnitMutation,
	useUpdateBusinessUnitMutation,
	useDeleteBusinessUnitMutation,
	useGetBusinessUnitTeamsQuery,
	useGetBusinessUnitsQuery,
	useRemoveBusinessUnitTeamMutation,
} from "@enterprise/lib/store/apis/businessUnitsApi";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { BusinessUnit } from "@enterprise/lib/types/workspace";
import { Building2, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { DataTablePagination } from "@/components/table/dataTablePagination";
import { Checkbox } from "@/components/ui/checkbox";

function budgetPayload(limit: number | undefined, reset: string) {
	if (limit === undefined || !Number.isFinite(limit) || limit <= 0) {
		return { max_limit: 0, reset_duration: reset || "1M" };
	}
	return { max_limit: limit, reset_duration: reset || "1M" };
}

function ratePayload(tokens: number | undefined, tokenReset: string, requests: number | undefined, requestReset: string) {
	const rate: {
		token_max_limit?: number;
		token_reset_duration?: string;
		request_max_limit?: number;
		request_reset_duration?: string;
	} = {};
	if (tokens !== undefined && Number.isFinite(tokens) && tokens > 0) {
		rate.token_max_limit = Math.floor(tokens);
		rate.token_reset_duration = tokenReset || "1h";
	}
	if (requests !== undefined && Number.isFinite(requests) && requests > 0) {
		rate.request_max_limit = Math.floor(requests);
		rate.request_reset_duration = requestReset || "1h";
	}
	return rate;
}

function CustomerSelect({
	value,
	onChange,
	customers,
}: {
	value: string;
	onChange: (value: string) => void;
	customers: { id: string; name: string }[];
}) {
	const missingSelectedCustomer = Boolean(value && !customers.some((c) => c.id === value));
	return (
		<div className="space-y-1">
			<Label>Customer</Label>
			<select
				value={value}
				onChange={(e) => onChange(e.target.value)}
				className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm"
			>
				<option value="">No customer</option>
				{missingSelectedCustomer ? <option value={value}>{value}</option> : null}
				{customers.map((customer) => (
					<option key={customer.id} value={customer.id}>
						{customer.name}
					</option>
				))}
			</select>
		</div>
	);
}

function TeamPicker({
	teams,
	selected,
	onChange,
	labelFor,
}: {
	teams: { id: string; name: string }[];
	selected: string[];
	onChange: (ids: string[]) => void;
	labelFor: (id: string, name?: string) => string;
}) {
	return (
		<div className="space-y-1">
			<Label>Teams</Label>
			<ComboboxSelect
				multiple
				noPortal
				options={teams.map((team) => ({ value: team.id, label: labelFor(team.id, team.name) }))}
				value={selected}
				onValueChange={onChange}
				placeholder="Select teams"
				searchPlaceholder="Search teams"
				selectAllValue="__all_teams__"
				selectAllLabel="All teams"
				selectAllTriggerLabel="All teams"
				emptyMessage="No teams yet."
			/>
		</div>
	);
}

function moneyLabel(used?: number, max?: number) {
	if (!max || max <= 0) return "—";
	return `${formatCurrency(used ?? 0)} / ${formatCurrency(max)}`;
}

function countLabel(used?: number, max?: number) {
	if (!max || max <= 0) return "—";
	return `${Math.round(used ?? 0).toLocaleString()} / ${Math.round(max).toLocaleString()}`;
}

function LimitMeter({
	used = 0,
	max,
	reset,
	money,
	unitLabel,
}: {
	used?: number;
	max?: number;
	reset?: string;
	money?: boolean;
	unitLabel?: string;
}) {
	if (!max || max <= 0) return <span className="text-muted-foreground text-sm">-</span>;
	const pct = Math.min((used / max) * 100, 100);
	const exhausted = used >= max;
	const limitLabel = money
		? formatCurrency(max)
		: unitLabel
			? `${max.toLocaleString()} ${unitLabel}`
			: max.toLocaleString();
	const resetLabel = resetDurationLabels[reset || ""] || reset || "1M";

	return (
		<Tooltip>
			<TooltipTrigger asChild>
				<div className="min-w-[140px] space-y-1 cursor-default">
					<div className="flex items-center justify-between gap-4">
						<span className="text-sm font-medium">{limitLabel}</span>
						<span className="text-muted-foreground text-xs">{resetLabel}</span>
					</div>
					<Progress
						value={pct}
						className={cn(
							"bg-muted/70 dark:bg-muted/30 h-1.5",
							exhausted
								? "[&>div]:bg-red-500/70"
								: pct > 80
									? "[&>div]:bg-amber-500/70"
									: "[&>div]:bg-emerald-500/70",
						)}
					/>
				</div>
			</TooltipTrigger>
			<TooltipContent>
				<p className="font-medium">
					{money
						? `${formatCurrency(used)} / ${formatCurrency(max)}`
						: `${(used ?? 0).toLocaleString()} / ${max.toLocaleString()} ${unitLabel === "req" ? "requests" : unitLabel || ""}`}
				</p>
				<p className="text-primary-foreground/80 text-xs">Resets {resetLabel}</p>
			</TooltipContent>
		</Tooltip>
	);
}

export function BusinessUnitsView() {
	const [selected, setSelected] = useState<BusinessUnit | null>(null);
	const [search, setSearch] = useState("");
	const [name, setName] = useState("");
	const [budgetLimit, setBudgetLimit] = useState<number | undefined>(undefined);
	const [budgetReset, setBudgetReset] = useState("1M");
	const [tokenLimit, setTokenLimit] = useState<number | undefined>(undefined);
	const [tokenReset, setTokenReset] = useState("1h");
	const [requestLimit, setRequestLimit] = useState<number | undefined>(undefined);
	const [requestReset, setRequestReset] = useState("1h");
	const [createTeamIds, setCreateTeamIds] = useState<string[]>([]);
	const [createCustomerId, setCreateCustomerId] = useState("");
	const [open, setOpen] = useState(false);
	const [unitToDelete, setUnitToDelete] = useState<BusinessUnit | null>(null);
	const [unitToEdit, setUnitToEdit] = useState<BusinessUnit | null>(null);
	const [editName, setEditName] = useState("");
	const [editBudgetLimit, setEditBudgetLimit] = useState<number | undefined>(undefined);
	const [editBudgetReset, setEditBudgetReset] = useState("1M");
	const [editTokenLimit, setEditTokenLimit] = useState<number | undefined>(undefined);
	const [editTokenReset, setEditTokenReset] = useState("1h");
	const [editRequestLimit, setEditRequestLimit] = useState<number | undefined>(undefined);
	const [editRequestReset, setEditRequestReset] = useState("1h");
	const [editTeamIds, setEditTeamIds] = useState<string[]>([]);
	const [editCustomerId, setEditCustomerId] = useState("");
	const [offset, setOffset] = useState(0);
	const [limit, setLimit] = useState(10);
	const hasCreateAccess = useRbacAny([RbacResource.BusinessUnits, RbacResource.Teams, RbacResource.Governance], RbacOperation.Create);
	const hasUpdateAccess = useRbacAny([RbacResource.BusinessUnits, RbacResource.Teams, RbacResource.Governance], RbacOperation.Update);
	const hasDeleteAccess = useRbacAny([RbacResource.BusinessUnits, RbacResource.Teams, RbacResource.Governance], RbacOperation.Delete);
	const hasTeamsAccess = useRbacAny([RbacResource.Teams, RbacResource.Governance], RbacOperation.View);
	const hasCustomersAccess = useRbacAny([RbacResource.Customers, RbacResource.Governance], RbacOperation.View);
	const { data: unitData, isError: unitsFailed, error: unitsError } = useGetBusinessUnitsQuery();
	const { data: teamData, isError: teamsFailed, error: teamsError } = useGetTeamsQuery(undefined, { skip: !hasTeamsAccess });
	const { data: customersData, isError: customersFailed, error: customersError } = useGetCustomersQuery(undefined, {
		skip: !hasCustomersAccess,
	});
	const listQueryFailed = unitsFailed || (hasTeamsAccess && teamsFailed) || (hasCustomersAccess && customersFailed);
	const listQueryError = unitsError || (hasTeamsAccess ? teamsError : undefined) || (hasCustomersAccess ? customersError : undefined);
	const {
		data: assignedData,
		isError: assignedTeamsFailed,
		error: assignedTeamsError,
	} = useGetBusinessUnitTeamsQuery(selected?.id ?? "", { skip: !selected });
	const [createUnit] = useCreateBusinessUnitMutation();
	const [updateUnit, { isLoading: isUpdating }] = useUpdateBusinessUnitMutation();
	const [deleteUnit] = useDeleteBusinessUnitMutation();
	const [assignTeam] = useAssignBusinessUnitTeamMutation();
	const [removeTeam] = useRemoveBusinessUnitTeamMutation();
	const units = unitData?.business_units || [];
	const teams = teamData?.teams || [];
	const customers = customersData?.customers || [];
	const assigned = assignedData?.teams || [];

	const filteredUnits = useMemo(() => {
		const q = search.trim().toLowerCase();
		if (!q) return units;
		return units.filter((u) => u.name.toLowerCase().includes(q) || u.id.toLowerCase().includes(q));
	}, [units, search]);

	useEffect(() => {
		setOffset(0);
	}, [search]);

	const pagedUnits = useMemo(() => filteredUnits.slice(offset, offset + limit), [filteredUnits, offset, limit]);

	const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
	const [showBulkDeleteDialog, setShowBulkDeleteDialog] = useState(false);
	const [isBulkDeleting, setIsBulkDeleting] = useState(false);

	const visibleIds = useMemo(() => pagedUnits.map((u) => u.id), [pagedUnits]);
	const selectedVisibleIds = useMemo(() => visibleIds.filter((id) => selectedIds.has(id)), [selectedIds, visibleIds]);
	const selectedCount = selectedIds.size;
	const allVisibleSelected = visibleIds.length > 0 && selectedVisibleIds.length === visibleIds.length;
	const someVisibleSelected = selectedVisibleIds.length > 0 && selectedVisibleIds.length < visibleIds.length;

	const toggleSelectAllVisible = (checked: boolean) => {
		setSelectedIds((prev) => {
			const next = new Set(prev);
			for (const id of visibleIds) {
				if (checked) {
					next.add(id);
				} else {
					next.delete(id);
				}
			}
			return next;
		});
	};

	const toggleSelectUnit = (unitId: string, checked: boolean) => {
		setSelectedIds((prev) => {
			const next = new Set(prev);
			if (checked) {
				next.add(unitId);
			} else {
				next.delete(unitId);
			}
			return next;
		});
	};

	const handleBulkDelete = async () => {
		if (selectedCount === 0) return;
		setIsBulkDeleting(true);
		let successCount = 0;
		let failCount = 0;
		const ids = Array.from(selectedIds);
		for (const id of ids) {
			try {
				await deleteUnit(id).unwrap();
				if (selected?.id === id) setSelected(null);
				successCount++;
			} catch {
				failCount++;
			}
		}
		setIsBulkDeleting(false);
		setShowBulkDeleteDialog(false);
		setSelectedIds(new Set());
		if (successCount > 0) {
			toast.success(`Successfully deleted ${successCount} business unit${successCount > 1 ? "s" : ""}`);
		}
		if (failCount > 0) {
			toast.error(`Failed to delete ${failCount} business unit${failCount > 1 ? "s" : ""}`);
		}
	};

	const teamById = useMemo(() => new Map(teams.map((t) => [t.id, t])), [teams]);
	const customerNameById = useMemo(() => new Map(customers.map((c) => [c.id, c.name])), [customers]);

	const customerAvailableForBU = (customerId: string, period: string, excludeBuId?: string) => {
		const customer = customers.find((c) => c.id === customerId);
		const customerBudget = (customer?.budgets || []).find((b) => b.reset_duration === period);
		if (!customerBudget) return null;
		const allotted = units
			.filter((u) => u.id !== excludeBuId && u.customer_id === customerId && u.budget?.reset_duration === period)
			.reduce((sum, u) => sum + (u.budget?.max_limit || 0), 0);
		return { limit: customerBudget.max_limit, available: Math.max(0, customerBudget.max_limit - allotted) };
	};

	const assertBUBudgetFitsCustomer = (customerId: string, limit: number | undefined, period: string, excludeBuId?: string) => {
		if (!customerId || limit == null || !(limit > 0)) return true;
		const allocation = customerAvailableForBU(customerId, period || "1M", excludeBuId);
		if (!allocation) return true;
		if (limit > allocation.available + 1e-9) {
			toast.error(
				`All business unit budgets under this customer must stay within the customer budget of ${formatCurrency(allocation.limit)} (available for this unit: ${formatCurrency(allocation.available)}). Totals may be less than the customer budget, but not more.`,
			);
			return false;
		}
		return true;
	};

	const create = async (e?: FormEvent) => {
		e?.preventDefault();
		if (!name.trim()) {
			toast.error("Business unit name is required");
			return;
		}
		if (!assertBUBudgetFitsCustomer(createCustomerId, budgetLimit, budgetReset)) return;
		try {
			const created = await createUnit({
				name: name.trim(),
				customer_id: createCustomerId,
				budget: budgetPayload(budgetLimit, budgetReset),
				rate_limit: ratePayload(tokenLimit, tokenReset, requestLimit, requestReset),
			}).unwrap();
			for (const team of createTeamIds) {
				await assignTeam({ id: created.business_unit.id, team_id: team }).unwrap();
			}
			toast.success("Business unit created");
			setOpen(false);
			setName("");
			setBudgetLimit(undefined);
			setBudgetReset("1M");
			setTokenLimit(undefined);
			setTokenReset("1h");
			setRequestLimit(undefined);
			setRequestReset("1h");
			setCreateTeamIds([]);
			setCreateCustomerId("");
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	const openEdit = (unit: BusinessUnit) => {
		setUnitToEdit(unit);
		setEditName(unit.name);
		setEditBudgetLimit(unit.budget?.max_limit || undefined);
		setEditBudgetReset(unit.budget?.reset_duration || "1M");
		setEditTokenLimit(unit.rate_limit?.token_max_limit || undefined);
		setEditTokenReset(unit.rate_limit?.token_reset_duration || "1h");
		setEditRequestLimit(unit.rate_limit?.request_max_limit || undefined);
		setEditRequestReset(unit.rate_limit?.request_reset_duration || "1h");
		setEditTeamIds(unit.team_ids || []);
		setEditCustomerId(unit.customer_id || "");
	};

	const remove = async (id: string) => {
		try {
			await deleteUnit(id).unwrap();
			if (selected?.id === id) setSelected(null);
			setSelectedIds((prev) => {
				const next = new Set(prev);
				next.delete(id);
				return next;
			});
			toast.success("Business unit deleted");
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	const handleUpdate = async (e?: FormEvent) => {
		e?.preventDefault();
		if (!unitToEdit || !editName.trim()) {
			if (!editName.trim()) toast.error("Business unit name is required");
			return;
		}
		if (!assertBUBudgetFitsCustomer(editCustomerId, editBudgetLimit, editBudgetReset, unitToEdit.id)) return;
		const previousIds = unitToEdit.team_ids || [];
		const previous = new Set(previousIds);
		const next = new Set(editTeamIds);
		const teamsToRemove = previousIds.filter((id) => !next.has(id));
		const teamsToAdd = editTeamIds.filter((id) => !previous.has(id));
		const customerChanged = (editCustomerId || "") !== (unitToEdit.customer_id || "");
		const removedBeforeUpdate: string[] = [];

		try {
			// When changing customers, detach unchecked teams before PUT so backend conflict check
			// does not block removing an old-customer team in the same edit operation.
			if (customerChanged) {
				for (const team of teamsToRemove) {
					await removeTeam({ id: unitToEdit.id, team_id: team }).unwrap();
					removedBeforeUpdate.push(team);
				}
			}

			let saved;
			try {
				saved = await updateUnit({
					id: unitToEdit.id,
					name: editName.trim(),
					customer_id: editCustomerId,
					budget: budgetPayload(editBudgetLimit, editBudgetReset),
					rate_limit: ratePayload(editTokenLimit, editTokenReset, editRequestLimit, editRequestReset),
				}).unwrap();
			} catch (err) {
				for (const team of removedBeforeUpdate) {
					try {
						await assignTeam({ id: unitToEdit.id, team_id: team }).unwrap();
					} catch {
						// Ignore rollback errors so the original update error surfaces.
					}
				}
				throw err;
			}

			for (const team of teamsToAdd) {
				await assignTeam({ id: unitToEdit.id, team_id: team }).unwrap();
			}
			if (!customerChanged) {
				for (const team of teamsToRemove) {
					await removeTeam({ id: unitToEdit.id, team_id: team }).unwrap();
				}
			}

			toast.success("Business unit updated");
			if (selected?.id === unitToEdit.id) {
				setSelected({
					...saved.business_unit,
					customer_id: editCustomerId || null,
					team_ids: editTeamIds,
					team_count: editTeamIds.length,
				});
			}
			setUnitToEdit(null);
			setEditName("");
			setEditBudgetLimit(undefined);
			setEditBudgetReset("1M");
			setEditTokenLimit(undefined);
			setEditTokenReset("1h");
			setEditRequestLimit(undefined);
			setEditRequestReset("1h");
			setEditCustomerId("");
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	const teamLabel = (teamIdValue: string, fallbackName?: string) => {
		const team = teamById.get(teamIdValue);
		const nameLabel = fallbackName || team?.name || teamIdValue;
		const customerName = team?.customer?.name || (team?.customer_id ? customerNameById.get(team.customer_id) : undefined);
		if (customerName) return `${nameLabel} · ${customerName}`;
		return `${nameLabel} · no customer`;
	};

	return (
		<TooltipProvider>
			<div className="grid h-full min-w-0 grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(220px,320px)]">
			<AlertDialog open={showBulkDeleteDialog} onOpenChange={setShowBulkDeleteDialog}>
				<AlertDialogContent>
					<AlertDialogHeader>
						<AlertDialogTitle>Delete Selected Business Units</AlertDialogTitle>
						<AlertDialogDescription>
							Are you sure you want to delete {selectedCount} selected business unit{selectedCount > 1 ? "s" : ""}? This action cannot be undone.
						</AlertDialogDescription>
					</AlertDialogHeader>
					<AlertDialogFooter>
						<AlertDialogCancel disabled={isBulkDeleting}>Cancel</AlertDialogCancel>
						<AlertDialogAction
							onClick={handleBulkDelete}
							disabled={isBulkDeleting || selectedCount === 0}
							className="bg-red-600 hover:bg-red-700"
							data-testid="bu-bulk-delete-confirm-btn"
						>
							{isBulkDeleting ? "Deleting..." : "Delete Selected"}
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>

			<div className="flex min-w-0 flex-col gap-4">
				<div className="flex flex-wrap items-center justify-between gap-3">
					<div>
						<h1 className="flex items-center gap-2 text-2xl font-semibold">
							<Building2 className="h-6 w-6" />
							Business Units
						</h1>
						<p className="text-muted-foreground text-sm">
							Group teams and set a spend limit for this unit. Requests from a team in the unit count against this budget.
						</p>
					</div>
					<div className="flex items-center gap-2">
						{selectedCount > 0 && (
							<Button
								variant="destructive"
								data-testid="bu-bulk-delete-btn"
								onClick={() => setShowBulkDeleteDialog(true)}
								disabled={!hasDeleteAccess || isBulkDeleting}
							>
								<Trash2 className="h-4 w-4 mr-1" />
								Delete Selected ({selectedCount})
							</Button>
						)}
						<Button
							onClick={() => {
								setName("");
								setBudgetLimit(undefined);
								setBudgetReset("1M");
								setTokenLimit(undefined);
								setTokenReset("1h");
								setRequestLimit(undefined);
								setRequestReset("1h");
								setCreateTeamIds([]);
								setCreateCustomerId("");
								setOpen(true);
							}}
							disabled={!hasCreateAccess}
						>
							<Plus className="h-4 w-4" />
							New unit
						</Button>
					</div>
				</div>
				{listQueryFailed ? (
					<QueryErrorBanner
						testId="business-units-query-error"
						message={getErrorMessage(listQueryError) || "Failed to load business units, teams, or customers."}
					/>
				) : null}

				{/* Search Bar */}
				<div className="relative max-w-sm w-full">
					<Search className="text-muted-foreground absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
					<Input
						placeholder="Search business units by name..."
						value={search}
						onChange={(e) => setSearch(e.target.value)}
						className="pl-9 pr-9 bg-muted/20 border-border/60 focus:border-teal-500/50"
						data-testid="business-units-search-input"
					/>
					{search ? (
						<button
							type="button"
							onClick={() => setSearch("")}
							className="text-muted-foreground hover:text-foreground absolute top-1/2 right-3 -translate-y-1/2"
							aria-label="Clear search"
						>
							<X className="h-4 w-4" />
						</button>
					) : null}
				</div>

				<div className="min-w-0 overflow-x-auto">
				<Table>
					<TableHeader>
						<TableRow>
							<TableHead className="w-[48px]">
								<Checkbox
									checked={allVisibleSelected || (someVisibleSelected ? "indeterminate" : false)}
									onCheckedChange={(checked) => toggleSelectAllVisible(checked === true)}
									aria-label="Select all business units on this page"
									data-testid="bu-select-all-checkbox"
								/>
							</TableHead>
							<TableHead>Name</TableHead>
							<TableHead>Customer</TableHead>
							<TableHead>Budget</TableHead>
							<TableHead>Tokens</TableHead>
							<TableHead>Requests</TableHead>
							<TableHead>Teams</TableHead>
							<TableHead className="sticky right-0 z-10 bg-muted/50 text-right">Actions</TableHead>
						</TableRow>
					</TableHeader>
					<TableBody>
						{filteredUnits.length === 0 ? (
							<TableRow>
								<TableCell colSpan={8} className="text-center py-10 text-muted-foreground text-sm">
									{search ? `No business units match "${search}"` : "No business units found."}
								</TableCell>
							</TableRow>
						) : (
							pagedUnits.map((unit) => (
								<TableRow
									key={unit.id}
									className={`cursor-pointer transition-colors hover:bg-muted/30 ${selected?.id === unit.id ? "bg-muted/50 font-medium" : ""}`}
									onClick={() => setSelected(unit)}
								>
									<TableCell className="w-[48px]" onClick={(e) => e.stopPropagation()}>
										<Checkbox
											checked={selectedIds.has(unit.id)}
											onCheckedChange={(checked) => toggleSelectUnit(unit.id, checked === true)}
											aria-label={`Select ${unit.name}`}
											data-testid={`bu-select-checkbox-${unit.id}`}
											onClick={(e) => e.stopPropagation()}
										/>
									</TableCell>
									<TableCell className="font-medium">{unit.name}</TableCell>
									<TableCell>
										{unit.customer_id ? (
											<span className="text-sm">
												{customerNameById.get(unit.customer_id) || (hasCustomersAccess ? "-" : unit.customer_id)}
											</span>
										) : (
											<span className="text-muted-foreground text-sm">-</span>
										)}
									</TableCell>
									<TableCell>
										<LimitMeter used={unit.budget?.current_usage} max={unit.budget?.max_limit} reset={unit.budget?.reset_duration} money />
									</TableCell>
									<TableCell>
										<LimitMeter
											used={unit.rate_limit?.token_current_usage}
											max={unit.rate_limit?.token_max_limit}
											reset={unit.rate_limit?.token_reset_duration}
											unitLabel="tokens"
										/>
									</TableCell>
									<TableCell>
										<LimitMeter
											used={unit.rate_limit?.request_current_usage}
											max={unit.rate_limit?.request_max_limit}
											reset={unit.rate_limit?.request_reset_duration}
											unitLabel="req"
										/>
									</TableCell>
									<TableCell>
										{(() => {
											const ids = unit.team_ids || [];
											const count = Math.max(ids.length, unit.team_count || 0);
											if (count === 0) return <span className="text-muted-foreground text-sm">-</span>;
											if (count === 1) {
												const onlyId = ids[0];
												const onlyName = onlyId ? teamById.get(onlyId)?.name : undefined;
												return <span className="text-sm">{onlyName || "1"}</span>;
											}
											return <span className="text-sm">{count}</span>;
										})()}
									</TableCell>
									<TableCell className="sticky right-0 z-10 bg-background text-right">
										<div className="flex items-center justify-end gap-1">
											<Button
												size="icon"
												variant="ghost"
												disabled={!hasUpdateAccess}
												onClick={(e) => {
													e.stopPropagation();
													openEdit(unit);
												}}
												className="h-8 w-8 text-muted-foreground hover:text-foreground"
												title="Edit business unit"
											>
												<Pencil className="h-4 w-4" />
											</Button>
											<Button
												size="icon"
												variant="ghost"
												disabled={!hasDeleteAccess}
												onClick={(e) => {
													e.stopPropagation();
													setUnitToDelete(unit);
												}}
												className="h-8 w-8 text-muted-foreground hover:text-red-400"
												title="Delete business unit"
											>
												<Trash2 className="h-4 w-4" />
											</Button>
										</div>
									</TableCell>
								</TableRow>
							))
						)}
					</TableBody>
				</Table>
				</div>
				<DataTablePagination
					offset={offset}
					limit={limit}
					totalCount={filteredUnits.length}
					onOffsetChange={setOffset}
					onLimitChange={(newLimit) => {
						setLimit(newLimit);
						setOffset(0);
					}}
					itemLabel="business units"
					perPageLabel="Units per page"
					dataTestId="business-units-pagination"
				/>
			</div>

			<div className="min-w-0 rounded-xl border p-4">
				{!selected ? (
					<p className="text-muted-foreground text-sm">Select a business unit to see its teams.</p>
				) : (
					<div className="space-y-4">
						<div className="flex items-center justify-between">
							<div>
								<h2 className="text-lg font-semibold">{selected.name}</h2>
								<p className="text-muted-foreground text-xs">
									Used {moneyLabel(selected.budget?.current_usage, selected.budget?.max_limit)} ·{" "}
									{countLabel(selected.rate_limit?.token_current_usage, selected.rate_limit?.token_max_limit)} tokens ·{" "}
									{countLabel(selected.rate_limit?.request_current_usage, selected.rate_limit?.request_max_limit)} requests
								</p>
							</div>
							<Button
								size="sm"
								variant="outline"
								disabled={!hasUpdateAccess}
								onClick={() => openEdit(selected)}
								className="gap-1.5 h-8 text-xs"
							>
								<Pencil className="h-3.5 w-3.5" />
								Edit
							</Button>
						</div>
						<div className="max-h-72 space-y-2 overflow-y-auto pr-1">
							{assignedTeamsFailed ? (
								<QueryErrorBanner
									testId="business-unit-teams-query-error"
									message={getErrorMessage(assignedTeamsError) || "Failed to load assigned teams."}
								/>
							) : assigned.length === 0 ? (
								<p className="text-muted-foreground text-sm">No teams assigned yet. Add teams from New unit or Edit.</p>
							) : (
								assigned.map((team) => (
									<div key={team.id} className="rounded-lg border px-3 py-2 text-sm">
										{teamLabel(team.id, team.name)}
									</div>
								))
							)}
						</div>
					</div>
				)}
			</div>

			<Dialog open={open} onOpenChange={setOpen}>
				<DialogContent className="max-h-[90vh] overflow-visible">
					<form onSubmit={(e) => void create(e)}>
						<DialogHeader>
							<DialogTitle>Create business unit</DialogTitle>
						</DialogHeader>
						<div className="space-y-3 py-2">
							<div className="space-y-1">
								<Label>Name</Label>
								<Input value={name} onChange={(e) => setName(e.target.value)} />
							</div>
							<CustomerSelect value={createCustomerId} onChange={setCreateCustomerId} customers={customers} />
							<NumberAndSelect
								id="bu-budget"
								label="Maximum Spend (USD)"
								value={budgetLimit}
								selectValue={budgetReset}
								onChangeNumber={setBudgetLimit}
								onChangeSelect={setBudgetReset}
								options={budgetDurationOptions}
								placeholder="No limit"
							/>
							{createCustomerId &&
								budgetLimit != null &&
								budgetLimit > 0 &&
								(() => {
									const allocation = customerAvailableForBU(createCustomerId, budgetReset || "1M");
									return allocation ? (
										<p className="text-muted-foreground text-xs" data-testid="bu-create-customer-budget-hint">
											Customer budget {formatCurrency(allocation.limit)} — available for this business unit:{" "}
											{formatCurrency(allocation.available)}. All BUs under this customer may total less than that budget, but not more.
										</p>
									) : null;
								})()}
							<NumberAndSelect
								id="bu-tokens"
								label="Maximum Tokens"
								value={tokenLimit}
								selectValue={tokenReset}
								onChangeNumber={setTokenLimit}
								onChangeSelect={setTokenReset}
								options={resetDurationOptions}
								placeholder="No limit"
							/>
							<NumberAndSelect
								id="bu-requests"
								label="Maximum Requests"
								value={requestLimit}
								selectValue={requestReset}
								onChangeNumber={setRequestLimit}
								onChangeSelect={setRequestReset}
								options={resetDurationOptions}
								placeholder="No limit"
							/>
							<TeamPicker teams={teams} selected={createTeamIds} onChange={setCreateTeamIds} labelFor={teamLabel} />
							<p className="text-muted-foreground text-xs">Leave a limit blank for no limit. Checked teams share this unit budget.</p>
						</div>
						<DialogFooter>
							<Button type="button" variant="outline" onClick={() => setOpen(false)}>
								Cancel
							</Button>
							<Button type="submit" disabled={!name.trim() || !hasCreateAccess}>
								Create
							</Button>
						</DialogFooter>
					</form>
				</DialogContent>
			</Dialog>

			<Dialog open={!!unitToEdit} onOpenChange={(isOpen) => !isOpen && setUnitToEdit(null)}>
				<DialogContent className="max-h-[90vh] overflow-visible">
					<form onSubmit={(e) => void handleUpdate(e)}>
						<DialogHeader>
							<DialogTitle>Edit business unit</DialogTitle>
						</DialogHeader>
						<div className="space-y-3 py-2">
							<div className="space-y-1">
								<Label>Name</Label>
								<Input
									value={editName}
									onChange={(e) => setEditName(e.target.value)}
									placeholder="Business unit name"
									autoFocus
								/>
							</div>
							<CustomerSelect value={editCustomerId} onChange={setEditCustomerId} customers={customers} />
							<NumberAndSelect
								id="bu-edit-budget"
								label="Maximum Spend (USD)"
								value={editBudgetLimit}
								selectValue={editBudgetReset}
								onChangeNumber={setEditBudgetLimit}
								onChangeSelect={setEditBudgetReset}
								options={budgetDurationOptions}
								placeholder="No limit"
							/>
							{editCustomerId &&
								editBudgetLimit != null &&
								editBudgetLimit > 0 &&
								unitToEdit &&
								(() => {
									const allocation = customerAvailableForBU(editCustomerId, editBudgetReset || "1M", unitToEdit.id);
									return allocation ? (
										<p className="text-muted-foreground text-xs" data-testid="bu-edit-customer-budget-hint">
											Customer budget {formatCurrency(allocation.limit)} — available for this business unit:{" "}
											{formatCurrency(allocation.available)}. All BUs under this customer may total less than that budget, but not more.
										</p>
									) : null;
								})()}
							<NumberAndSelect
								id="bu-edit-tokens"
								label="Maximum Tokens"
								value={editTokenLimit}
								selectValue={editTokenReset}
								onChangeNumber={setEditTokenLimit}
								onChangeSelect={setEditTokenReset}
								options={resetDurationOptions}
								placeholder="No limit"
							/>
							<NumberAndSelect
								id="bu-edit-requests"
								label="Maximum Requests"
								value={editRequestLimit}
								selectValue={editRequestReset}
								onChangeNumber={setEditRequestLimit}
								onChangeSelect={setEditRequestReset}
								options={resetDurationOptions}
								placeholder="No limit"
							/>
							<TeamPicker teams={teams} selected={editTeamIds} onChange={setEditTeamIds} labelFor={teamLabel} />
							<p className="text-muted-foreground text-xs">Clear a limit to remove it. Checked teams stay on this unit.</p>
						</div>
						<DialogFooter>
							<Button type="button" variant="outline" onClick={() => setUnitToEdit(null)}>
								Cancel
							</Button>
							<Button type="submit" disabled={!editName.trim() || !hasUpdateAccess || isUpdating}>
								{isUpdating ? "Saving..." : "Save changes"}
							</Button>
						</DialogFooter>
					</form>
				</DialogContent>
			</Dialog>

			<AlertDialog open={!!unitToDelete} onOpenChange={(isOpen) => !isOpen && setUnitToDelete(null)}>
				<AlertDialogContent>
					<AlertDialogHeader>
						<AlertDialogTitle>Delete business unit?</AlertDialogTitle>
						<AlertDialogDescription>
							&quot;{unitToDelete?.name}&quot; will be deleted and its teams unassigned. The teams themselves are not deleted.
						</AlertDialogDescription>
					</AlertDialogHeader>
					<AlertDialogFooter>
						<AlertDialogCancel>Cancel</AlertDialogCancel>
						<AlertDialogAction
							onClick={() => {
								if (unitToDelete) void remove(unitToDelete.id);
								setUnitToDelete(null);
							}}
						>
							Delete
						</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>
			</div>
		</TooltipProvider>
	);
}
