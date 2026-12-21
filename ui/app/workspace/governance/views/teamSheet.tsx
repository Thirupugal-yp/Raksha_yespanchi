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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import NumberAndSelect from "@/components/ui/numberAndSelect";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Switch } from "@/components/ui/switch";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { resetDurationOptions, supportsCalendarAlignment } from "@/lib/constants/governance";
import {
	getErrorMessage,
	useCreateTeamMutation,
	useUpdateTeamMutation,
	useGetTeamMembersQuery,
	useAddTeamMemberMutation,
	useRemoveTeamMemberMutation,
	useGetTeamsQuery,
} from "@/lib/store";
import { CreateTeamRequest, Customer, Team, UpdateTeamRequest } from "@/lib/types/governance";
import { cn } from "@/lib/utils";
import { formatCurrency } from "@/lib/utils/governance";
import { Validator } from "@/lib/utils/validation";
import { RbacOperation, RbacResource, useRbac, useRbacAny } from "@enterprise/lib";
import { useGetBusinessUnitsQuery } from "@enterprise/lib/store/apis/businessUnitsApi";
import { formatDistanceToNow } from "date-fns";
import isEqual from "lodash.isequal";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { v4 as uuid } from "uuid";
import { useGetSessionUsersQuery } from "@/lib/store";

interface TeamSheetProps {
	team?: Team | null;
	customers: Customer[];
	onSave: () => void;
	onCancel: () => void;
}

// One editable budget row; teams own multiple, each keyed by reset_duration
// on the wire. The client-side `id` is stable across re-renders and equals
// the persisted budget's id for existing rows, or a fresh UUID for new ones —
// used as the React key and for matching against `team.budgets` when we need
// to distinguish "already persisted" from "just added in the form".
interface TeamBudgetRow {
	id: string;
	maxLimit: number | undefined;
	resetDuration: string;
}

interface TeamFormData {
	name: string;
	customerId: string;
	businessUnitId: string;
	// Multi-budget: each row has a unique reset_duration on submit
	budgets: TeamBudgetRow[];
	// Rate Limit
	tokenMaxLimit: number | undefined;
	tokenResetDuration: string;
	requestMaxLimit: number | undefined;
	requestResetDuration: string;
	// Team-wide: applies to all team budgets and the team rate limit
	calendarAligned: boolean;
	isDirty: boolean;
}

// Helper function to create initial state
const createInitialState = (team?: Team | null): Omit<TeamFormData, "isDirty"> => {
	return {
		name: team?.name || "",
		customerId: team?.customer_id || "",
		businessUnitId: team?.business_unit_id || "",
		budgets:
			team?.budgets?.map((b) => ({
				id: b.id,
				maxLimit: b.max_limit,
				resetDuration: b.reset_duration,
			})) ?? [],
		// Rate Limit
		tokenMaxLimit: team?.rate_limit?.token_max_limit ?? undefined,
		tokenResetDuration: team?.rate_limit?.token_reset_duration || "1h",
		requestMaxLimit: team?.rate_limit?.request_max_limit ?? undefined,
		requestResetDuration: team?.rate_limit?.request_reset_duration || "1h",
		calendarAligned: team ? (team.calendar_aligned ?? false) : true,
	};
};

export default function TeamSheet({ team, customers, onSave, onCancel }: TeamSheetProps) {
	const isEditing = !!team;
	const [initialState, setInitialState] = useState<Omit<TeamFormData, "isDirty">>(createInitialState(team));
	const [formData, setFormData] = useState<TeamFormData>({
		...initialState,
		isDirty: false,
	});
	const [nameError, setNameError] = useState<string | null>(null);

	// Reset only when a different team is opened; refetches of the same team must not wipe in-progress edits.
	const teamId = team?.id;
	useEffect(() => {
		const nextInitial = createInitialState(team);
		setInitialState(nextInitial);
		setFormData({ ...nextInitial, isDirty: false });
		setNameError(null);
		setShowCalendarAlignWarning(false);
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [teamId]);

	const hasCreateAccess = useRbac(RbacResource.Teams, RbacOperation.Create);
	const hasUpdateAccess = useRbac(RbacResource.Teams, RbacOperation.Update);
	const hasPermission = isEditing ? hasUpdateAccess : hasCreateAccess;

	// RTK Query hooks
	const [createTeam, { isLoading: isCreating }] = useCreateTeamMutation();
	const [updateTeam, { isLoading: isUpdating }] = useUpdateTeamMutation();
	const loading = isCreating || isUpdating;

	const { data: membersData, isError: membersFailed, error: membersError } = useGetTeamMembersQuery(team?.id || "", {
		skip: !team?.id,
	});
	const { data: sessionUsers, isError: sessionUsersFailed, error: sessionUsersError } = useGetSessionUsersQuery(undefined, {
		skip: !team?.id,
	});
	const membersQueryFailed = membersFailed || sessionUsersFailed;
	const [addTeamMember, { isLoading: isAddingMember }] = useAddTeamMemberMutation();
	const [removeTeamMember, { isLoading: isRemovingMember }] = useRemoveTeamMemberMutation();
	const [memberToAdd, setMemberToAdd] = useState("");

	const memberIds = new Set((membersData?.members || []).map((m) => m.user_id || m.id));
	const availableUsers = (sessionUsers || []).filter(
		(u) => u.role !== "admin" && (!u.status || u.status === "approved") && !memberIds.has(u.id),
	);

	const handleAddMember = async () => {
		if (!team?.id || !memberToAdd) return;
		try {
			await addTeamMember({ teamId: team.id, userId: memberToAdd }).unwrap();
			setMemberToAdd("");
			toast.success("Team member added");
		} catch (error) {
			toast.error(`Failed to add member: ${getErrorMessage(error)}`);
		}
	};

	const handleRemoveMember = async (userId: string) => {
		if (!team?.id) return;
		try {
			await removeTeamMember({ teamId: team.id, userId }).unwrap();
			toast.success("Team member removed");
		} catch (error) {
			toast.error(`Failed to remove member: ${getErrorMessage(error)}`);
		}
	};

	// Team-wide calendar-align toggle: confirmation only fires on the off→on
	// transition for an existing team (mirrors the VK sheet behavior).
	const [showCalendarAlignWarning, setShowCalendarAlignWarning] = useState(false);

	const updateBudgetRow = (idx: number, patch: Partial<TeamBudgetRow>) => {
		setFormData((prev) => {
			const next = prev.budgets.map((row, i) => (i === idx ? { ...row, ...patch } : row));
			return { ...prev, budgets: next };
		});
	};

	const addBudgetRow = () => {
		setFormData((prev) => ({
			...prev,
			budgets: [
				...prev.budgets,
				{
					id: uuid(),
					maxLimit: undefined,
					resetDuration: "1M",
				},
			],
		}));
	};

	const removeBudgetRow = (idx: number) => {
		setFormData((prev) => ({
			...prev,
			budgets: prev.budgets.filter((_, i) => i !== idx),
		}));
	};

	const handleCalendarAlignedChange = (checked: boolean) => {
		// Warn only on the persisted false→true transition. Toggling off then
		// back on within the same edit session doesn't reset on save (the backend
		// snap also runs only on the persisted transition), so no warning needed.
		if (checked && isEditing && !initialState.calendarAligned) {
			setShowCalendarAlignWarning(true);
		} else {
			updateField("calendarAligned", checked);
		}
	};

	// Track isDirty state
	useEffect(() => {
		const currentData: Omit<TeamFormData, "isDirty"> = {
			name: formData.name,
			customerId: formData.customerId,
			businessUnitId: formData.businessUnitId,
			budgets: formData.budgets,
			tokenMaxLimit: formData.tokenMaxLimit,
			tokenResetDuration: formData.tokenResetDuration,
			requestMaxLimit: formData.requestMaxLimit,
			requestResetDuration: formData.requestResetDuration,
			calendarAligned: formData.calendarAligned,
		};
		setFormData((prev) => ({
			...prev,
			isDirty: !isEqual(initialState, currentData),
		}));
	}, [
		formData.name,
		formData.customerId,
		formData.businessUnitId,
		formData.budgets,
		formData.tokenMaxLimit,
		formData.tokenResetDuration,
		formData.requestMaxLimit,
		formData.requestResetDuration,
		formData.calendarAligned,
		initialState,
	]);

	const tokenMaxLimitNum = formData.tokenMaxLimit;
	const requestMaxLimitNum = formData.requestMaxLimit;

	// Teams under one customer share its budget: per reset period, their total may not exceed it.
	const {
		data: customerTeamsData,
		isError: customerTeamsFailed,
		error: customerTeamsError,
	} = useGetTeamsQuery({ customer_id: formData.customerId, limit: 500, offset: 0 }, { skip: !formData.customerId });
	const hasBusinessUnitsAccess = useRbacAny([RbacResource.BusinessUnits, RbacResource.Teams, RbacResource.Governance], RbacOperation.View);
	const { data: businessUnitsData, isError: businessUnitsFailed, error: businessUnitsError } = useGetBusinessUnitsQuery(undefined, {
		skip: !hasBusinessUnitsAccess,
	});
	const businessUnits = businessUnitsData?.business_units || [];
	const linkedBusinessUnitId = formData.businessUnitId;

	// Some team rows only appear on the business unit's team list. Fill the select once that list loads.
	useEffect(() => {
		if (!teamId || formData.isDirty || formData.businessUnitId) return;
		const fromTeam = team?.business_unit_id || "";
		const fromUnit = businessUnits.find((unit) => (unit.team_ids || []).includes(teamId))?.id || "";
		const nextId = fromTeam || fromUnit;
		if (!nextId) return;
		setInitialState((prev) => ({ ...prev, businessUnitId: nextId }));
		setFormData((prev) => ({ ...prev, businessUnitId: nextId }));
	}, [teamId, team?.business_unit_id, businessUnitsData, formData.isDirty, formData.businessUnitId]);
	const { data: allTeamsData } = useGetTeamsQuery({ limit: 500, offset: 0 }, { skip: !linkedBusinessUnitId });
	const selectableBusinessUnits = useMemo(() => {
		return businessUnits.filter((unit) => {
			if (unit.id === formData.businessUnitId) return true;
			if (!formData.customerId) return true;
			if (!unit.customer_id) return true;
			return unit.customer_id === formData.customerId;
		});
	}, [businessUnits, formData.businessUnitId, formData.customerId]);
	const customerAllocation = useMemo(() => {
		const byPeriod = new Map<string, { limit: number; available: number }>();
		const customer = customers.find((c) => c.id === formData.customerId);
		if (!customer) return byPeriod;
		const otherTeams = (customerTeamsData?.teams ?? []).filter((t) => t.id !== teamId);
		for (const cb of customer.budgets ?? []) {
			const allotted = otherTeams
				.flatMap((t) => t.budgets ?? [])
				.filter((b) => b.reset_duration === cb.reset_duration)
				.reduce((sum, b) => sum + b.max_limit, 0);
			byPeriod.set(cb.reset_duration, { limit: cb.max_limit, available: Math.max(0, cb.max_limit - allotted) });
		}
		return byPeriod;
	}, [customers, formData.customerId, customerTeamsData, teamId]);

	const buAllocation = useMemo(() => {
		const byPeriod = new Map<string, { limit: number; available: number }>();
		if (!linkedBusinessUnitId) return byPeriod;
		const bu = businessUnits.find((u) => u.id === linkedBusinessUnitId);
		if (!bu?.budget?.max_limit || !bu.budget.reset_duration) return byPeriod;
		const siblingTeams = (allTeamsData?.teams ?? []).filter((t) => t.business_unit_id === linkedBusinessUnitId && t.id !== teamId);
		const allotted = siblingTeams
			.flatMap((t) => t.budgets ?? [])
			.filter((b) => b.reset_duration === bu.budget!.reset_duration)
			.reduce((sum, b) => sum + b.max_limit, 0);
		byPeriod.set(bu.budget.reset_duration, {
			limit: bu.budget.max_limit,
			available: Math.max(0, bu.budget.max_limit - allotted),
		});
		return byPeriod;
	}, [linkedBusinessUnitId, businessUnits, allTeamsData, teamId]);

	// Validation
	const validator = useMemo(() => {
		// Per-row budget validation plus cross-row uniqueness on reset_duration.
		const budgetValidators = formData.budgets.flatMap((row, idx) => {
			if (row.maxLimit === undefined || row.maxLimit === null) return [];
			const allocation = customerAllocation.get(row.resetDuration);
			const buCap = buAllocation.get(row.resetDuration);
			return [
				Validator.minValue(row.maxLimit, 0.01, `Budget #${idx + 1} max limit must be greater than $0.01`),
				Validator.required(row.resetDuration, `Budget #${idx + 1} reset duration is required`),
				...(allocation
					? [
							Validator.custom(
								row.maxLimit <= allocation.available + 1e-9,
								`Budget #${idx + 1} exceeds the customer's remaining budget (${formatCurrency(allocation.available)} available)`,
							),
						]
					: []),
				...(buCap
					? [
							Validator.custom(
								row.maxLimit <= buCap.available + 1e-9,
								`Budget #${idx + 1} exceeds the business unit's remaining budget (${formatCurrency(buCap.available)} available)`,
							),
						]
					: []),
			];
		});
		const populatedDurations = formData.budgets.filter((r) => r.maxLimit !== undefined && r.maxLimit !== null).map((r) => r.resetDuration);
		const uniqueDurations = new Set(populatedDurations).size;

		return new Validator([
			Validator.required(formData.name.trim(), "Team name is required"),
			Validator.custom(formData.isDirty, "No changes to save"),
			...budgetValidators,
			Validator.custom(uniqueDurations === populatedDurations.length, "Each budget must have a distinct reset duration"),

			// Rate limit validation - token limits
			...(formData.tokenMaxLimit !== undefined && formData.tokenMaxLimit !== null
				? [
						Validator.minValue(tokenMaxLimitNum || 0, 1, "Token max limit must be at least 1"),
						Validator.custom(Number.isInteger(tokenMaxLimitNum), "Token max limit must be a whole number"),
						Validator.required(formData.tokenResetDuration, "Token reset duration is required"),
					]
				: []),

			// Rate limit validation - request limits
			...(formData.requestMaxLimit !== undefined && formData.requestMaxLimit !== null
				? [
						Validator.minValue(requestMaxLimitNum || 0, 1, "Request max limit must be at least 1"),
						Validator.custom(Number.isInteger(requestMaxLimitNum), "Request max limit must be a whole number"),
						Validator.required(formData.requestResetDuration, "Request reset duration is required"),
					]
				: []),
		]);
	}, [formData, tokenMaxLimitNum, requestMaxLimitNum, customerAllocation, buAllocation]);

	const updateField = <K extends keyof TeamFormData>(field: K, value: TeamFormData[K]) => {
		if (field === "name") {
			setNameError(null);
		}
		setFormData((prev) => ({ ...prev, [field]: value }));
	};

	const handleSubmit = async (e: React.FormEvent) => {
		e.preventDefault();

		if (!validator.isValid()) {
			toast.error(validator.getFirstError());
			return;
		}

		// Serialize budget rows whose max_limit was filled in — rows left blank
		// are silently dropped (the backend treats the slice as authoritative).
		const submittableBudgets = formData.budgets
			.filter((r) => r.maxLimit !== undefined && r.maxLimit !== null)
			.map((r) => ({
				max_limit: r.maxLimit as number,
				reset_duration: r.resetDuration,
			}));

		try {
			if (isEditing && team) {
				// Update existing team
				const updateData: UpdateTeamRequest = {
					name: formData.name,
					// "" is how the backend unlinks the customer; undefined would leave it unchanged.
					customer_id: formData.customerId || "",
					// "" unlinks the business unit; undefined would leave it unchanged.
					business_unit_id: formData.businessUnitId || "",
					// Always send: backend treats `budgets` as a full replacement.
					budgets: submittableBudgets,
					// Team-wide setting that governs both team budgets and the team rate limit.
					calendar_aligned: formData.calendarAligned,
				};

				// Detect rate limit changes using had/has pattern
				const hadRateLimit = !!team.rate_limit;
				const hasRateLimit =
					(tokenMaxLimitNum !== undefined && tokenMaxLimitNum !== null) ||
					(requestMaxLimitNum !== undefined && requestMaxLimitNum !== null);
				if (hasRateLimit) {
					updateData.rate_limit = {
						token_max_limit: tokenMaxLimitNum,
						token_reset_duration: tokenMaxLimitNum !== undefined && tokenMaxLimitNum !== null ? formData.tokenResetDuration : undefined,
						request_max_limit: requestMaxLimitNum,
						request_reset_duration:
							requestMaxLimitNum !== undefined && requestMaxLimitNum !== null ? formData.requestResetDuration : undefined,
					};
				} else if (hadRateLimit) {
					updateData.rate_limit = {} as UpdateTeamRequest["rate_limit"];
				}

				await updateTeam({ teamId: team.id, data: updateData }).unwrap();
				toast.success("Team updated successfully");
			} else {
				// Create new team
				const createData: CreateTeamRequest = {
					name: formData.name,
					customer_id: formData.customerId || undefined,
					business_unit_id: formData.businessUnitId || undefined,
					budgets: submittableBudgets.length > 0 ? submittableBudgets : undefined,
					// Team-wide setting that governs both team budgets and the team rate limit.
					calendar_aligned: formData.calendarAligned,
				};

				// Add rate limit if enabled (token or request limits)
				if (
					(tokenMaxLimitNum !== undefined && tokenMaxLimitNum !== null) ||
					(requestMaxLimitNum !== undefined && requestMaxLimitNum !== null)
				) {
					createData.rate_limit = {
						token_max_limit: tokenMaxLimitNum,
						token_reset_duration: tokenMaxLimitNum !== undefined && tokenMaxLimitNum !== null ? formData.tokenResetDuration : undefined,
						request_max_limit: requestMaxLimitNum,
						request_reset_duration:
							requestMaxLimitNum !== undefined && requestMaxLimitNum !== null ? formData.requestResetDuration : undefined,
					};
				}

				await createTeam(createData).unwrap();
				toast.success("Team created successfully");
			}

			onSave();
		} catch (error: any) {
			if (error?.status === 409) {
				setNameError(getErrorMessage(error));
				return;
			}
			toast.error(getErrorMessage(error));
		}
	};

	return (
		<Sheet open onOpenChange={(open) => !open && onCancel()}>
			<SheetContent
				className="flex w-full flex-col gap-4 overflow-x-hidden p-0 pt-4"
				data-testid="team-sheet-content"
				onInteractOutside={(e) => e.preventDefault()}
				onEscapeKeyDown={() => onCancel()}
			>
				<SheetHeader className="flex flex-col items-start px-0 py-4" headerClassName="mb-0 sticky -top-4 bg-card z-10 px-8">
					<SheetTitle className="flex items-center gap-2">
						{isEditing ? (hasPermission ? "Edit Team" : "View Team") : "Create Team"}
						{!hasPermission && (
							<Badge variant="outline" className="text-amber-500 border-amber-500/30 bg-amber-500/10 text-xs">
								View Only
							</Badge>
						)}
					</SheetTitle>
					<SheetDescription>
						{isEditing ? "Update the team information and settings." : "Create a new team to organize users and manage shared resources."}
					</SheetDescription>
					{!hasPermission && (
						<div className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-500 mt-2">
							View-only access: this team cannot be modified.
						</div>
					)}
				</SheetHeader>

				<form onSubmit={handleSubmit} className="flex h-full flex-col gap-6">
					<div className="grow space-y-6 px-8">
						{/* Basic Information */}
						<div className="flex flex-col gap-6">
							<div className="space-y-2">
								<Label htmlFor="name">Team Name *</Label>
								<Input
									id="name"
									placeholder="e.g., Engineering Team"
									value={formData.name}
									maxLength={50}
									disabled={!hasPermission}
									onChange={(e) => updateField("name", e.target.value)}
									data-testid="team-name-input"
								/>
								{nameError && <p className="text-destructive text-sm">{nameError}</p>}
							</div>

							{/* Customer Assignment */}
							<div className="space-y-2">
								<Label htmlFor="customer">Customer (optional)</Label>
								<Select
									value={formData.customerId || "__none__"}
									disabled={!hasPermission}
									onValueChange={(value) => {
										const nextCustomerId = value === "__none__" ? "" : value;
										const selectedUnit = businessUnits.find((unit) => unit.id === formData.businessUnitId);
										const unitCustomerId = selectedUnit?.customer_id || "";
										const keepBusinessUnit =
											!formData.businessUnitId || !unitCustomerId || !nextCustomerId || unitCustomerId === nextCustomerId;
										setFormData((prev) => ({
											...prev,
											customerId: nextCustomerId,
											businessUnitId: keepBusinessUnit ? prev.businessUnitId : "",
										}));
									}}
								>
									<SelectTrigger id="customer" className="w-full" disabled={!hasPermission} data-testid="team-customer-select-trigger">
										<SelectValue placeholder="Select a customer" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="__none__" data-testid="team-customer-option-none">
											None
										</SelectItem>
										{customers.map((customer) => (
											<SelectItem key={customer.id} value={customer.id} data-testid={`team-customer-option-${customer.id}`}>
												{customer.name}
											</SelectItem>
										))}
									</SelectContent>
								</Select>
								<p className="text-muted-foreground text-sm">Assign to a customer or leave independent.</p>
							</div>

							{/* Business unit assignment */}
							<div className="space-y-2">
								<Label htmlFor="business-unit">Business unit (optional)</Label>
								{businessUnitsFailed ? (
									<QueryErrorBanner
										testId="team-sheet-business-units-query-error"
										message={getErrorMessage(businessUnitsError) || "Failed to load business units."}
									/>
								) : null}
								<Select
									value={formData.businessUnitId || "__none__"}
									disabled={!hasPermission}
									onValueChange={(value) => {
										const nextBusinessUnitId = value === "__none__" ? "" : value;
										const selectedUnit = businessUnits.find((unit) => unit.id === nextBusinessUnitId);
										setFormData((prev) => ({
											...prev,
											businessUnitId: nextBusinessUnitId,
											customerId: selectedUnit?.customer_id || prev.customerId,
										}));
									}}
								>
									<SelectTrigger
										id="business-unit"
										className="w-full"
										disabled={!hasPermission}
										data-testid="team-business-unit-select-trigger"
									>
										<SelectValue placeholder="Select a business unit" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="__none__" data-testid="team-business-unit-option-none">
											None
										</SelectItem>
										{selectableBusinessUnits.map((unit) => (
											<SelectItem key={unit.id} value={unit.id} data-testid={`team-business-unit-option-${unit.id}`}>
												{unit.name}
											</SelectItem>
										))}
									</SelectContent>
								</Select>
								<p className="text-muted-foreground text-sm">Assign to a business unit or leave independent.</p>
							</div>
						</div>

						{/* Multi-budget configuration: one row per budget, each keyed by reset_duration */}
						<div className="space-y-3">
							{customerTeamsFailed ? (
								<QueryErrorBanner
									testId="team-sheet-customer-teams-query-error"
									message={
										getErrorMessage(customerTeamsError) ||
										"Failed to load sibling teams. Customer budget remaining may be inaccurate."
									}
								/>
							) : null}
							<div className="flex items-center justify-between">
								<Label>Budgets</Label>
								<button
									type="button"
									onClick={addBudgetRow}
									disabled={!hasPermission}
									className={cn("text-primary text-xs font-medium hover:underline", !hasPermission && "pointer-events-none opacity-50")}
									data-testid="team-add-budget-btn"
								>
									+ Add budget
								</button>
							</div>
							{formData.budgets.length === 0 && (
								<p className="text-muted-foreground text-xs">No budgets. Click "Add budget" to enforce a spend limit.</p>
							)}
							{formData.budgets.map((row, idx) => (
								<div key={row.id} className="space-y-2 rounded-md border p-3" data-testid={`team-budget-row-${idx}`}>
									<div className="flex items-start gap-2">
										<div className="flex-1">
											<NumberAndSelect
												id={`budgetMaxLimit-${idx}`}
												label={`Budget #${idx + 1} — Maximum Spend (USD)`}
												value={row.maxLimit}
												selectValue={row.resetDuration}
												disabled={!hasPermission}
												onChangeNumber={(value) => updateBudgetRow(idx, { maxLimit: value })}
												onChangeSelect={(value) => updateBudgetRow(idx, { resetDuration: value })}
												options={resetDurationOptions}
												dataTestId={`budget-max-limit-input-${idx}`}
											/>
										</div>
										<button
											type="button"
											onClick={() => removeBudgetRow(idx)}
											disabled={!hasPermission}
											className={cn("text-muted-foreground hover:text-destructive mt-6 text-xs font-medium", !hasPermission && "pointer-events-none opacity-50")}
											data-testid={`team-remove-budget-btn-${idx}`}
										>
											Remove
										</button>
									</div>
									{customerAllocation.has(row.resetDuration) && (
										<p className="text-muted-foreground text-xs" data-testid={`team-budget-customer-available-${idx}`}>
											Customer budget {formatCurrency(customerAllocation.get(row.resetDuration)?.limit)} — available for this team:{" "}
											{formatCurrency(customerAllocation.get(row.resetDuration)?.available)}
										</p>
									)}
									{buAllocation.has(row.resetDuration) && (
										<p className="text-muted-foreground text-xs" data-testid={`team-budget-bu-available-${idx}`}>
											Business unit budget {formatCurrency(buAllocation.get(row.resetDuration)?.limit)} — available for this team:{" "}
											{formatCurrency(buAllocation.get(row.resetDuration)?.available)}
										</p>
									)}
								</div>
							))}
						</div>

						{/* Rate Limit Configuration - Token Limits */}
						<NumberAndSelect
							id="tokenMaxLimit"
							label="Maximum Tokens"
							value={formData.tokenMaxLimit}
							selectValue={formData.tokenResetDuration}
							disabled={!hasPermission}
							onChangeNumber={(value) => updateField("tokenMaxLimit", value)}
							onChangeSelect={(value) => updateField("tokenResetDuration", value)}
							options={resetDurationOptions}
						/>

						{/* Rate Limit Configuration - Request Limits */}
						<NumberAndSelect
							id="requestMaxLimit"
							label="Maximum Requests"
							value={formData.requestMaxLimit}
							selectValue={formData.requestResetDuration}
							disabled={!hasPermission}
							onChangeNumber={(value) => updateField("requestMaxLimit", value)}
							onChangeSelect={(value) => updateField("requestResetDuration", value)}
							options={resetDurationOptions}
						/>

						{/* Calendar alignment — team-wide setting that applies to all team budgets and the team rate limit */}
						{(() => {
							const hasAlignableBudget = formData.budgets.some(
								(b) => b.maxLimit !== undefined && b.maxLimit !== null && supportsCalendarAlignment(b.resetDuration),
							);
							const hasAlignableRateLimit =
								(formData.tokenMaxLimit !== undefined &&
									formData.tokenMaxLimit !== null &&
									supportsCalendarAlignment(formData.tokenResetDuration)) ||
								(formData.requestMaxLimit !== undefined &&
									formData.requestMaxLimit !== null &&
									supportsCalendarAlignment(formData.requestResetDuration));
							if (!hasAlignableBudget && !hasAlignableRateLimit) return null;
							return (
								<div className="flex items-center justify-between gap-4 rounded-md border px-3 py-2">
									<div className="space-y-0.5">
										<Label htmlFor="team-calendar-aligned-toggle" className="text-sm font-normal">
											Align to calendar cycle
										</Label>
										<p className="text-muted-foreground text-xs">
											Reset budgets and rate limits at the start of each period (e.g. 1st of month) instead of rolling from creation date.
											Applies to durations of a day or longer.
										</p>
									</div>
									<Switch
										id="team-calendar-aligned-toggle"
										checked={formData.calendarAligned}
										disabled={!hasPermission}
										onCheckedChange={handleCalendarAlignedChange}
										data-testid="team-calendar-aligned-toggle"
									/>
								</div>
							);
						})()}

						{/* Warning dialog shown when enabling calendar alignment on an existing team */}
						<AlertDialog open={showCalendarAlignWarning} onOpenChange={setShowCalendarAlignWarning}>
							<AlertDialogContent>
								<AlertDialogHeader>
									<AlertDialogTitle>Reset budget and rate-limit usage?</AlertDialogTitle>
									<AlertDialogDescription>
										Enabling calendar alignment will reset budget usage to <span className="font-semibold">$0.00</span> and token/request
										rate-limit counters to <span className="font-semibold">0</span> for this team, then snap each reset date to the start of
										its current period (e.g. start of day, week, month, or year). The usage reset cannot be undone, but calendar alignment
										can be turned off later. This will take effect when you save.
									</AlertDialogDescription>
								</AlertDialogHeader>
								<AlertDialogFooter>
									<AlertDialogCancel data-testid="team-calendar-align-cancel-btn">Cancel</AlertDialogCancel>
									<AlertDialogAction
										data-testid="team-calendar-align-enable-btn"
										onClick={() => {
											updateField("calendarAligned", true);
											setShowCalendarAlignWarning(false);
										}}
									>
										Enable Calendar Alignment
									</AlertDialogAction>
								</AlertDialogFooter>
							</AlertDialogContent>
						</AlertDialog>

						{/* Current Usage Section (only shown when editing with existing limits) */}
						{isEditing && ((team?.budgets && team.budgets.length > 0) || team?.rate_limit) && (
							<div className="bg-muted/50 space-y-4 rounded-lg border p-4">
								<p className="text-sm font-medium">Current Usage</p>
								<div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
									{team?.budgets?.map((b) => (
										<div key={b.id} className="space-y-1">
											<p className="text-muted-foreground text-xs">Budget ({b.reset_duration})</p>
											<div className="flex items-center gap-2">
												<span className="font-mono text-sm">
													{formatCurrency(b.current_usage)} / {formatCurrency(b.max_limit)}
												</span>
												<Badge variant={b.max_limit > 0 && b.current_usage >= b.max_limit ? "destructive" : "default"} className="text-xs">
													{b.max_limit > 0 ? Math.round((b.current_usage / b.max_limit) * 100) : 0}%
												</Badge>
											</div>
											<p className="text-muted-foreground text-xs">
												Last Reset:{" "}
												{formatDistanceToNow(new Date(b.last_reset), {
													addSuffix: true,
												})}
											</p>
										</div>
									))}
									{team?.rate_limit?.token_max_limit && (
										<div className="space-y-1">
											<p className="text-muted-foreground text-xs">Tokens</p>
											<div className="flex items-center gap-2">
												<span className="font-mono text-sm">
													{(team.rate_limit.token_current_usage ?? 0).toLocaleString()} / {(team.rate_limit.token_max_limit ?? 0).toLocaleString()}
												</span>
												<Badge
													variant={
														team.rate_limit.token_max_limit > 0 && (team.rate_limit.token_current_usage ?? 0) >= team.rate_limit.token_max_limit
															? "destructive"
															: "default"
													}
													className="text-xs"
												>
													{team.rate_limit.token_max_limit > 0
														? Math.round(((team.rate_limit.token_current_usage ?? 0) / team.rate_limit.token_max_limit) * 100)
														: 0}
													%
												</Badge>
											</div>
											<p className="text-muted-foreground text-xs">
												Last Reset: {formatDistanceToNow(new Date(team.rate_limit.token_last_reset), { addSuffix: true })}
											</p>
										</div>
									)}
									{team?.rate_limit?.request_max_limit && (
										<div className="space-y-1">
											<p className="text-muted-foreground text-xs">Requests</p>
											<div className="flex items-center gap-2">
												<span className="font-mono text-sm">
													{(team.rate_limit.request_current_usage ?? 0).toLocaleString()} / {(team.rate_limit.request_max_limit ?? 0).toLocaleString()}
												</span>
												<Badge
													variant={
														team.rate_limit.request_max_limit > 0 &&
														(team.rate_limit.request_current_usage ?? 0) >= team.rate_limit.request_max_limit
															? "destructive"
															: "default"
													}
													className="text-xs"
												>
													{team.rate_limit.request_max_limit > 0
														? Math.round(((team.rate_limit.request_current_usage ?? 0) / team.rate_limit.request_max_limit) * 100)
														: 0}
													%
												</Badge>
											</div>
											<p className="text-muted-foreground text-xs">
												Last Reset: {formatDistanceToNow(new Date(team.rate_limit.request_last_reset), { addSuffix: true })}
											</p>
										</div>
									)}
								</div>
							</div>
						)}
					</div>

					{isEditing && team?.id && (
						<div className="space-y-3 border-t pt-6">
							<Label>Team members</Label>
							<p className="text-muted-foreground text-sm">Assign users to this team for org membership and BU rankings.</p>
							{membersQueryFailed ? (
								<QueryErrorBanner
									testId="team-sheet-members-query-error"
									message={
										getErrorMessage(membersError || sessionUsersError) || "Failed to load team members or available users."
									}
								/>
							) : null}
							{(membersData?.members || []).length === 0 && !membersQueryFailed ? (
								<p className="text-muted-foreground text-xs">No members yet.</p>
							) : (membersData?.members || []).length > 0 ? (
								<ul className="space-y-2">
									{(membersData?.members || []).map((m) => (
										<li key={m.user_id || m.id} className="flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-sm">
											<div className="flex flex-col">
												<div className="flex items-center gap-2">
													<span className="font-medium">{m.username}</span>
													{m.email ? <span className="text-muted-foreground text-xs">{m.email}</span> : null}
												</div>
												<div className="text-muted-foreground mt-0.5 font-mono text-xs">
													Spent: <span className="text-foreground font-semibold">${(m.budget_current_usage ?? 0).toFixed(2)}</span>
													{m.budget && m.budget > 0 ? ` / $${m.budget.toFixed(2)}` : " (Unlimited)"}
												</div>
											</div>
											<Button
												type="button"
												variant="ghost"
												size="sm"
												disabled={!hasUpdateAccess || isRemovingMember}
												onClick={() => handleRemoveMember(m.user_id || m.id)}
											>
												Remove
											</Button>
										</li>
									))}
								</ul>
							) : null}
							<div className="flex gap-2">
								<Select value={memberToAdd || "__none__"} onValueChange={(v) => setMemberToAdd(v === "__none__" ? "" : v)} disabled={!hasUpdateAccess}>
									<SelectTrigger className="w-full" disabled={!hasUpdateAccess}>
										<SelectValue placeholder="Select a user" />
									</SelectTrigger>
									<SelectContent>
										<SelectItem value="__none__">Select a user</SelectItem>
										{availableUsers.map((u) => (
											<SelectItem key={u.id} value={u.id}>
												{u.username}
												{u.email ? ` (${u.email})` : ""}
											</SelectItem>
										))}
									</SelectContent>
								</Select>
								<Button type="button" variant="outline" disabled={!memberToAdd || !hasUpdateAccess || isAddingMember} onClick={handleAddMember}>
									Add
								</Button>
							</div>
						</div>
					)}

					<div className="border-border bg-card sticky bottom-0 z-10 border-t px-8 py-4">
						<div className="flex justify-end gap-2">
							<Button type="button" variant="outline" onClick={onCancel} disabled={loading}>
								Cancel
							</Button>
							<TooltipProvider>
								<Tooltip>
									<TooltipTrigger asChild>
										<span className="inline-block">
											<Button type="submit" disabled={loading || !validator.isValid() || !hasPermission} data-testid="team-save-btn">
												{loading ? "Saving..." : isEditing ? "Update Team" : "Create Team"}
											</Button>
										</span>
									</TooltipTrigger>
									{(loading || !validator.isValid() || !hasPermission) && (
										<TooltipContent>
											<p>
												{!hasPermission
													? "You don't have permission to perform this action"
													: loading
														? "Saving..."
														: validator.getFirstError() || "Please fix validation errors"}
											</p>
										</TooltipContent>
									)}
								</Tooltip>
							</TooltipProvider>
						</div>
					</div>
				</form>
			</SheetContent>
		</Sheet>
	);
}