import { useVirtualKeyUsage } from "@/app/workspace/virtual-keys/hooks/useVirtualKeyUsage";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
import { AsyncMultiSelect } from "@/components/ui/asyncMultiselect";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DateTimePicker } from "@/components/ui/datePickerWithRange";
import { ComboboxSelect } from "@/components/ui/combobox";
import { ConfigSyncAlert } from "@/components/ui/configSyncAlert";
import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ModelMultiselect } from "@/components/ui/modelMultiselect";
import MultiBudgetLines from "@/components/ui/multibudgets";
import { MultiSelect } from "@/components/ui/multiSelect";
import NumberAndSelect from "@/components/ui/numberAndSelect";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { DottedSeparator } from "@/components/ui/separator";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import Toggle from "@/components/ui/toggle";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/components/ui/utils";
import { ModelPlaceholders } from "@/lib/constants/config";
import { resetDurationOptions, supportsCalendarAlignment } from "@/lib/constants/governance";
import { ProviderIconType, RenderProviderIcon } from "@/lib/constants/icons";
import { ProviderLabels, ProviderName } from "@/lib/constants/logs";
import {
	getErrorMessage,
	useCreateVirtualKeyMutation,
	useGetAllKeysQuery,
	useGetMCPClientsQuery,
	useGetProvidersQuery,
	useIsAuthEnabledQuery,
	useRotateVirtualKeyMutation,
	useUpdateVirtualKeyMutation,
} from "@/lib/store";
import { useListFeatureFlagsQuery } from "@/lib/store/apis/featureFlagsApi";
import { isSectionFlagEnabled } from "@/lib/constants/sectionFlags";
import { useGetSessionUsersQuery } from "@/lib/store/apis/sessionUsersApi";
import { KnownProvider } from "@/lib/types/config";
import { CreateVirtualKeyRequest, Customer, Team, UpdateVirtualKeyRequest, VirtualKey } from "@/lib/types/governance";
import { useGetBusinessUnitsQuery } from "@enterprise/lib/store/apis/businessUnitsApi";
import { RbacOperation, RbacResource, useRbac, useRbacAny } from "@enterprise/lib";
import { zodResolver } from "@hookform/resolvers/zod";
import { useNavigate } from "@tanstack/react-router";
import { formatDistanceToNow } from "date-fns";
import { Info, Lock, RotateCcw, Search, Trash2, Users, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { FieldErrors, useForm } from "react-hook-form";
import { components, MultiValueProps, OptionProps } from "react-select";
import { toast } from "sonner";
import { z } from "zod";

interface VirtualKeySheetProps {
	virtualKey?: VirtualKey | null;
	teams: Team[];
	customers: Customer[];
	// When set, the new VK is created under this team. The entity assignment is pre-set
	// and cannot be changed (but all other fields remain editable).
	defaultTeamId?: string;
	onSave: () => void;
	onCancel: () => void;
}

// Provider configuration schema
const providerConfigSchema = z.object({
	id: z.number().optional(),
	provider: z.string().min(1, "Provider is required"),
	weight: z.number().min(0, "Weight must be at least 0").max(1, "Weight must be at most 1").optional(),
	allowed_models: z.array(z.string()).optional(),
	blacklisted_models: z.array(z.string()).optional(),
	key_ids: z.array(z.string()).optional(), // Keys associated with this provider config
	// Provider-level budget
	budgets: z
		.array(
			z.object({
				id: z.string().optional(),
				max_limit: z.number().positive("Budget must be greater than 0").optional(),
				reset_duration: z.string().optional(),
			}),
		)
		.optional(),
	// Provider-level rate limits
	rate_limit: z
		.object({
			token_max_limit: z.number().int().positive("Must be greater than 0").optional(),
			token_reset_duration: z.string().optional(),
			request_max_limit: z.number().int().positive("Must be greater than 0").optional(),
			request_reset_duration: z.string().optional(),
		})
		.optional(),
});

const mcpConfigSchema = z.object({
	id: z.number().optional(),
	mcp_client_name: z.string().min(1, "MCP client name is required"),
	tools_to_execute: z.array(z.string()).optional(),
});

// Main form schema
const formSchema = z
	.object({
		name: z.string().min(1, "Virtual key name is required"),
		description: z.string().optional(),
		providerConfigs: z.array(providerConfigSchema).optional(),
		mcpConfigs: z.array(mcpConfigSchema).optional(),
		entityType: z.enum(["team", "customer", "user", "none", "custom"]).optional(),
		teamId: z.string().optional(),
		teamIds: z.array(z.string()).optional(),
		customerId: z.string().optional(),
		customerIds: z.array(z.string()).optional(),
		userIds: z.array(z.string()).optional(),
		businessUnitIds: z.array(z.string()).optional(),
		isActive: z.boolean(),
		expiresAt: z.string().nullable().optional(), // ISO 8601 datetime-local string, or null to clear
		// Budget
		budgetCalendarAligned: z.boolean(),
		budgets: z
			.array(
				z.object({
					id: z.string().optional(),
					max_limit: z.number().positive("Budget must be greater than 0").optional(),
					reset_duration: z.string(),
				}),
			)
			.optional()
			.superRefine((budgets, ctx) => {
				const seen = new Set<string>();
				(budgets ?? []).forEach((b, i) => {
					if (b.max_limit === undefined) return;
					if (seen.has(b.reset_duration)) {
						ctx.addIssue({ code: "custom", path: [i, "reset_duration"], message: "Each budget needs a different reset period" });
					}
					seen.add(b.reset_duration);
				});
			}),
		// Token limits
		tokenMaxLimit: z.number().int().positive("Must be greater than 0").optional(),
		tokenResetDuration: z.string().optional(),
		// Request limits
		requestMaxLimit: z.number().int().positive("Must be greater than 0").optional(),
		requestResetDuration: z.string().optional(),
	});

type FormData = z.infer<typeof formSchema>;
type BudgetComparisonEntry = {
	id?: string;
	max_limit?: number;
	reset_duration?: string;
	current_usage?: number;
};

type VirtualKeyType = {
	label: string;
	value: string;
	description: string;
	provider: string;
};

const pad2 = (n: number) => n.toString().padStart(2, "0");

const toDatetimeLocal = (d: Date) =>
	`${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;

const presetFromNow = (offsetMs: number) => toDatetimeLocal(new Date(Date.now() + offsetMs));

const EXPIRY_PRESETS = [
	{ label: "30 min", ms: 30 * 60_000 },
	{ label: "1 hour", ms: 60 * 60_000 },
	{ label: "24 hours", ms: 24 * 60 * 60_000 },
	{ label: "7 days", ms: 7 * 24 * 60 * 60_000 },
] as const;

interface ExpiryFieldProps {
	value: string | null | undefined;
	onChange: (v: string | null) => void;
}

function ExpiryPickerField({ value, onChange }: ExpiryFieldProps) {
	// Preset timestamps are computed from Date.now() at click time, so the picked
	// preset can't be derived back from the value; track it for highlighting.
	const [selectedPreset, setSelectedPreset] = useState<string | null>(null);

	return (
		<FormItem>
			<FormLabel>Expiry</FormLabel>
			<p className="text-muted-foreground text-xs">
				{value ? `This key expires ${formatDistanceToNow(new Date(value), { addSuffix: true })}.` : "This key never expires."}
			</p>
			<div className="flex flex-wrap gap-1.5">
				<Button
					type="button"
					variant={!value ? "default" : "outline"}
					size="sm"
					onClick={() => {
						setSelectedPreset(null);
						onChange(null);
					}}
				>
					Never
				</Button>
				{EXPIRY_PRESETS.map(({ label, ms }) => (
					<Button
						key={label}
						type="button"
						variant={value && selectedPreset === label ? "default" : "outline"}
						size="sm"
						onClick={() => {
							setSelectedPreset(label);
							onChange(presetFromNow(ms));
						}}
					>
						{label}
					</Button>
				))}
				<DateTimePicker
					buttonClassName="h-8 text-sm px-3"
					buttonVariant={value && !selectedPreset ? "default" : "outline"}
					dateTime={value ? new Date(value) : undefined}
					disabledBefore={new Date()}
					onDateTimeUpdate={(dt) => {
						setSelectedPreset(null);
						onChange(toDatetimeLocal(dt));
					}}
				/>
			</div>
			<FormMessage />
		</FormItem>
	);
}

export default function VirtualKeySheet({ virtualKey, teams, customers, defaultTeamId, onSave, onCancel }: VirtualKeySheetProps) {
	const [isOpen, setIsOpen] = useState(true);
	const [sheetSearch, setSheetSearch] = useState("");
	const navigate = useNavigate();
	const isEditing = !!virtualKey;

	const hasCreateAccess = useRbac(RbacResource.VirtualKeys, RbacOperation.Create);
	const hasUpdateAccess = useRbac(RbacResource.VirtualKeys, RbacOperation.Update);
	// VK↔user assign accepts VirtualKeys, Users, or Governance Update permissions (mirrors enforce.go).
	const hasUserAssignAccess = useRbacAny([RbacResource.VirtualKeys, RbacResource.Users, RbacResource.Governance], RbacOperation.Update);
	const canAssignUser = (isEditing ? hasUpdateAccess : hasCreateAccess) && hasUserAssignAccess;
	const canSubmit = isEditing ? hasUpdateAccess : hasCreateAccess;

	const { data: authStatus } = useIsAuthEnabledQuery();
	const { data: featureFlags } = useListFeatureFlagsQuery();
	const isModelsEnabled = isSectionFlagEnabled(featureFlags?.flags, "models");
	const isMCPEnabled = isSectionFlagEnabled(featureFlags?.flags, "mcp-gateway");
	const hasUsersAccess =
		useRbac(RbacResource.Users, RbacOperation.View) &&
		(!authStatus?.is_auth_enabled || authStatus?.role === "admin" || authStatus?.role === "sub_admin");
	const hasMCPAccess = useRbacAny([RbacResource.MCPCatalog, RbacResource.MCPGateway], RbacOperation.View);
	const canLoadMCPClients = hasMCPAccess && isMCPEnabled;
	const hasBusinessUnitsAccess = useRbacAny([RbacResource.BusinessUnits, RbacResource.Teams, RbacResource.Governance], RbacOperation.View);

	// Detect AP-managed status via the managing profile's virtual_key_ids, not just by the presence
	// of assignees — directly-attached users don't imply an access-profile relation.
	// Only direct links belong to the form; team/customer members reach the key through those.
	const { directUsers, isManagedByProfile: isManagedByProfileHook } = useVirtualKeyUsage(virtualKey);
	const isManagedByProfile = isEditing && isManagedByProfileHook;
	const { data: sessionUsers = [], isError: sessionUsersFailed, error: sessionUsersError } = useGetSessionUsersQuery(undefined, {
		skip: !hasUsersAccess,
	});
	// Team attachment: when creating from a team context (defaultTeamId provided), the entity
	// assignment is pre-set and locked. When editing an existing VK the assignment can be changed.
	const attachedTeamId = isEditing ? virtualKey?.team_id || "" : defaultTeamId || "";
	const attachedTeam = attachedTeamId ? teams.find((t) => t.id === attachedTeamId) : undefined;
	const isTeamLocked = !isEditing && !!defaultTeamId;

	const handleClose = () => {
		setIsOpen(false);
		setTimeout(() => {
			onCancel();
		}, 150); // Slightly longer than the 100ms animation duration
	};

	// RTK Query hooks
	const { data: providersData, error: providersError } = useGetProvidersQuery(undefined, { skip: !isModelsEnabled });
	const { data: keysData, error: keysError } = useGetAllKeysQuery();
	const [createVirtualKey, { isLoading: isCreating }] = useCreateVirtualKeyMutation();
	const [updateVirtualKey, { isLoading: isUpdating }] = useUpdateVirtualKeyMutation();
	const [rotateVirtualKey, { isLoading: isRotating }] = useRotateVirtualKeyMutation();
	const { data: mcpClientsResponse, error: mcpClientsError } = useGetMCPClientsQuery(undefined, { skip: !canLoadMCPClients });
	const mcpClientsData = mcpClientsResponse?.clients || [];
	const isLoading = isCreating || isUpdating || isRotating;

	const { data: businessUnitsData, isError: businessUnitsFailed, error: businessUnitsError } = useGetBusinessUnitsQuery(undefined, {
		skip: !hasBusinessUnitsAccess,
	});
	const businessUnits = businessUnitsData?.business_units || [];
	const businessUnitOptions = businessUnits.map((unit) => ({
		value: unit.id,
		label: unit.team_count ? `${unit.name} (${unit.team_count} teams)` : unit.name,
	}));

	const availableKeys = keysData || [];
	const availableProviders = providersData || [];
	const sheetSearchQuery = sheetSearch.trim().toLowerCase();
	const providerMatchesSearch = (providerName: string) => {
		if (!sheetSearchQuery) return true;
		const label = ProviderLabels[providerName as ProviderName] || providerName;
		return providerName.toLowerCase().includes(sheetSearchQuery) || label.toLowerCase().includes(sheetSearchQuery);
	};

	// Form setup
	const form = useForm<z.input<typeof formSchema>, unknown, FormData>({
		resolver: zodResolver(formSchema),
		defaultValues: {
			name: virtualKey?.name || "",
			description: virtualKey?.description || "",
			providerConfigs:
				virtualKey?.provider_configs?.map((config) => ({
					id: config.id,
					provider: config.provider,
					weight: config.weight ?? undefined,
					allowed_models: config.allowed_models || [],
					blacklisted_models: config.blacklisted_models || [],
					key_ids: config.allow_all_keys ? ["*"] : config.keys?.map((key) => key.key_id) || [],
					budgets: config.budgets?.map((b) => ({
						id: b.id,
						max_limit: b.max_limit,
						reset_duration: b.reset_duration,
					})),
					rate_limit: config.rate_limit
						? {
								token_max_limit: config.rate_limit.token_max_limit ?? undefined,
								token_reset_duration: config.rate_limit.token_reset_duration,
								request_max_limit: config.rate_limit.request_max_limit ?? undefined,
								request_reset_duration: config.rate_limit.request_reset_duration,
							}
						: undefined,
				})) || [],
			mcpConfigs:
				virtualKey?.mcp_configs?.map((config) => ({
					id: config.id,
					mcp_client_name: config.mcp_client?.name || "",
					tools_to_execute: config.tools_to_execute || [],
				})) || [],
			entityType:
				virtualKey?.team_ids && virtualKey.team_ids.length > 0
					? "team"
					: virtualKey?.customer_ids && virtualKey.customer_ids.length > 0
						? "customer"
						: virtualKey?.user_ids && virtualKey.user_ids.length > 0
							? "user"
							: virtualKey?.team_id
								? "team"
								: virtualKey?.customer_id
									? "customer"
									: directUsers.length > 0
										? "user"
										: !isEditing && defaultTeamId
											? "team"
											: "none",
			teamId: virtualKey?.team_id || (!isEditing ? defaultTeamId || "" : ""),
			teamIds:
				virtualKey?.team_ids && virtualKey.team_ids.length > 0
					? virtualKey.team_ids
					: virtualKey?.teams && virtualKey.teams.length > 0
						? virtualKey.teams.map((t) => t.id)
						: virtualKey?.team_id
							? [virtualKey.team_id]
							: !isEditing && defaultTeamId
								? [defaultTeamId]
								: [],
			customerId: virtualKey?.customer_id || "",
			customerIds:
				virtualKey?.customer_ids && virtualKey.customer_ids.length > 0
					? virtualKey.customer_ids
					: virtualKey?.customers && virtualKey.customers.length > 0
						? virtualKey.customers.map((c) => c.id)
						: virtualKey?.customer_id
							? [virtualKey.customer_id]
							: [],
			userIds:
				virtualKey?.user_ids && virtualKey.user_ids.length > 0
					? virtualKey.user_ids
					: virtualKey?.users && virtualKey.users.length > 0
						? virtualKey.users.map((u) => u.user_id)
						: directUsers.map((u) => u.id),
			businessUnitIds:
				virtualKey?.business_unit_ids && virtualKey.business_unit_ids.length > 0
					? virtualKey.business_unit_ids
					: virtualKey?.business_units?.map((unit) => unit.id) || [],
			isActive: virtualKey?.is_active ?? true,
			expiresAt: virtualKey?.expires_at
				? (() => {
						const d = new Date(virtualKey.expires_at);
						return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
					})()
				: null,
			budgets:
				virtualKey?.budgets && virtualKey.budgets.length > 0
					? virtualKey.budgets.map((b) => ({
							id: b.id,
							max_limit: b.max_limit,
							reset_duration: b.reset_duration ?? "1M",
						}))
					: [],
			budgetCalendarAligned: virtualKey ? (virtualKey.calendar_aligned ?? false) : true,
			tokenMaxLimit: virtualKey?.rate_limit?.token_max_limit ?? undefined,
			tokenResetDuration: virtualKey?.rate_limit?.token_reset_duration || "1h",
			requestMaxLimit: virtualKey?.rate_limit?.request_max_limit ?? undefined,
			requestResetDuration: virtualKey?.rate_limit?.request_reset_duration || "1h",
		},
	});

	// Handle keys loading error
	useEffect(() => {
		if (keysError) {
			toast.error(`Failed to load available keys: ${getErrorMessage(keysError)}`);
		}
	}, [keysError]);

	// Handle providers loading error
	useEffect(() => {
		if (isModelsEnabled && providersError) {
			toast.error(`Failed to load available providers: ${getErrorMessage(providersError)}`);
		}
	}, [isModelsEnabled, providersError]);

	// Handle mcp clients loading error
	useEffect(() => {
		if (canLoadMCPClients && mcpClientsError) {
			toast.error(`Failed to load available MCP clients: ${getErrorMessage(mcpClientsError)}`);
		}
	}, [canLoadMCPClients, mcpClientsError]);

	useEffect(() => {
		if (hasUsersAccess && sessionUsersFailed) {
			toast.error(`Failed to load users: ${getErrorMessage(sessionUsersError)}`);
		}
	}, [hasUsersAccess, sessionUsersFailed, sessionUsersError]);

	// Sync direct users from hook when loaded for an existing virtual key if userIds empty
	useEffect(() => {
		if (directUsers.length > 0 && !form.formState.dirtyFields.userIds) {
			const current = form.getValues("userIds") || [];
			if (current.length === 0) {
				form.setValue("userIds", directUsers.map((u) => u.id));
			}
		}
	}, [directUsers, form]);

	// MultiSelect options for Teams, Customers, and Users
	// Team-only assignment never involves the customer, so show the plain team name; the customer
	// is appended only to tell apart teams that share a name.
	// With customers selected, only their teams can be added (the backend rejects foreign teams);
	// already-selected teams stay listed so they can be removed.
	const watchedCustomerIds = form.watch("customerIds");
	const watchedTeamIds = form.watch("teamIds");
	const teamMultiSelectOptions = useMemo(() => {
		const nameCounts = new Map<string, number>();
		for (const team of teams || []) nameCounts.set(team.name, (nameCounts.get(team.name) ?? 0) + 1);
		const customerFilter = new Set(watchedCustomerIds ?? []);
		const selected = new Set(watchedTeamIds ?? []);
		return (teams || [])
			.filter((team) => customerFilter.size === 0 || selected.has(team.id) || (!!team.customer_id && customerFilter.has(team.customer_id)))
			.map((team) => ({
				value: team.id,
				label: (nameCounts.get(team.name) ?? 0) > 1 && team.customer ? `${team.name} (${team.customer.name})` : team.name,
			}));
	}, [teams, watchedCustomerIds, watchedTeamIds]);

	const customerMultiSelectOptions = useMemo(
		() =>
			(customers || []).map((customer) => ({
				value: customer.id,
				label: customer.name,
			})),
		[customers],
	);

	const userMultiSelectOptions = useMemo(() => {
		const approved = (sessionUsers || []).filter((u) => (u.status || "approved") === "approved");
		return approved.map((u) => ({
			value: u.id,
			label: u.username ? (u.email ? `${u.username} (${u.email})` : u.username) : u.email || u.id,
		}));
	}, [sessionUsers]);

	// Provider configuration state
	const [selectedProvider, setSelectedProvider] = useState<string>("");

	// MCP client configuration state
	const [selectedMCPClient, setSelectedMCPClient] = useState<string>("");

	// Get current provider configs from form
	const providerConfigs = form.watch("providerConfigs") || [];

	// Get current MCP configs from form
	const mcpConfigs = form.watch("mcpConfigs") || [];

	// Watch budget/rate-limit fields for conditional rendering of reset buttons
	const watchedBudgets = form.watch("budgets");
	const watchedTokenMaxLimit = form.watch("tokenMaxLimit");
	const watchedRequestMaxLimit = form.watch("requestMaxLimit");
	const watchedTokenResetDuration = form.watch("tokenResetDuration");
	const watchedRequestResetDuration = form.watch("requestResetDuration");
	const watchedBudgetCalendarAligned = form.watch("budgetCalendarAligned");

	// Calendar alignment is VK-wide and applies to both budgets and rate limits: show the
	// toggle when any configured budget or rate-limit uses a calendar-alignable duration.
	const hasAnyAlignableBudget =
		watchedBudgets &&
		watchedBudgets.length > 0 &&
		watchedBudgets.some((b) => b.max_limit !== undefined && b.max_limit !== null && supportsCalendarAlignment(b.reset_duration || "1M"));
	const hasAnyAlignableRateLimit =
		(watchedTokenMaxLimit !== undefined && watchedTokenMaxLimit !== null && supportsCalendarAlignment(watchedTokenResetDuration || "1h")) ||
		(watchedRequestMaxLimit !== undefined &&
			watchedRequestMaxLimit !== null &&
			supportsCalendarAlignment(watchedRequestResetDuration || "1h"));
	const showCalendarAlignToggle = hasAnyAlignableBudget || hasAnyAlignableRateLimit;

	// Handle adding a new provider configuration
	const handleAddProvider = (provider: string) => {
		const existingConfig = providerConfigs.find((config) => config.provider === provider);
		if (existingConfig) {
			toast.error("This provider is already configured");
			return;
		}

		const newConfig = {
			provider: provider,
			weight: undefined as number | undefined, // undefined = excluded from weighted routing until user sets a weight
			allowed_models: [] as string[],
			blacklisted_models: [] as string[],
			key_ids: [] as string[],
		};

		form.setValue("providerConfigs", [...providerConfigs, newConfig], {
			shouldDirty: true,
		});
	};

	// Handle removing a provider configuration
	const handleRemoveProvider = (index: number) => {
		const updatedConfigs = providerConfigs.filter((_, i) => i !== index);
		form.setValue("providerConfigs", updatedConfigs, { shouldDirty: true });
	};

	// Handle updating provider configuration
	const handleUpdateProviderConfig = (index: number, field: string, value: any) => {
		const updatedConfigs = [...providerConfigs];
		updatedConfigs[index] = { ...updatedConfigs[index], [field]: value };
		form.setValue("providerConfigs", updatedConfigs, { shouldDirty: true });
	};

	// Handle adding a new MCP client configuration
	const handleAddMCPClient = (mcpClientName: string) => {
		const existingConfig = mcpConfigs.find((config) => config.mcp_client_name === mcpClientName);
		if (existingConfig) {
			toast.error("This MCP client is already configured");
			return;
		}

		const newConfig = {
			mcp_client_name: mcpClientName,
			tools_to_execute: ["*"],
		};

		form.setValue("mcpConfigs", [...mcpConfigs, newConfig], {
			shouldDirty: true,
		});
	};

	// Handle removing an MCP client configuration
	const handleRemoveMCPClient = (index: number) => {
		const updatedConfigs = mcpConfigs.filter((_, i) => i !== index);
		form.setValue("mcpConfigs", updatedConfigs, { shouldDirty: true });
	};

	// Handle updating MCP client configuration
	const handleUpdateMCPConfig = (index: number, field: keyof (typeof mcpConfigs)[0], value: any) => {
		const updatedConfigs = [...mcpConfigs];
		updatedConfigs[index] = { ...updatedConfigs[index], [field]: value };
		form.setValue("mcpConfigs", updatedConfigs, { shouldDirty: true });
	};

	const [showCalendarAlignWarning, setShowCalendarAlignWarning] = useState(false);
	const [showReassignTeamWarning, setShowReassignTeamWarning] = useState(false);
	const [pendingTeamId, setPendingTeamId] = useState<string | null>(null);
	const [showRotateWarning, setShowRotateWarning] = useState(false);
	const [showBudgetResetPrompt, setShowBudgetResetPrompt] = useState(false);
	const [pendingBudgetResetData, setPendingBudgetResetData] = useState<FormData | null>(null);
	const [pendingBudgetUsageWarning, setPendingBudgetUsageWarning] = useState<string | null>(null);

	const handleCalendarAlignedChange = (checked: boolean) => {
		if (checked && isEditing) {
			// Show warning when enabling on an existing VK
			setShowCalendarAlignWarning(true);
		} else {
			form.setValue("budgetCalendarAligned", checked, { shouldDirty: true });
		}
	};

	const clearVirtualKeyBudget = () => {
		form.setValue("budgets", [], { shouldDirty: true });
		form.setValue("budgetCalendarAligned", false, { shouldDirty: true });
	};

	const clearVirtualKeyRateLimits = () => {
		form.setValue("tokenMaxLimit", undefined, { shouldDirty: true });
		form.setValue("tokenResetDuration", "1h", { shouldDirty: true });
		form.setValue("requestMaxLimit", undefined, { shouldDirty: true });
		form.setValue("requestResetDuration", "1h", { shouldDirty: true });
	};

	const normalizeProviderConfigs = (configs: typeof providerConfigs, existingConfigs?: VirtualKey["provider_configs"]): any[] => {
		return configs.map((config) => ({
			...config,
			budgets: config.budgets?.filter((b): b is { id?: string; max_limit: number; reset_duration: string } => b.max_limit !== undefined),
			weight: config.weight ?? null,
			rate_limit: (() => {
				const hasTokenMaxLimit = config.rate_limit?.token_max_limit !== undefined;
				const hasRequestMaxLimit = config.rate_limit?.request_max_limit !== undefined;
				if (hasTokenMaxLimit || hasRequestMaxLimit) {
					return {
						token_max_limit: config.rate_limit?.token_max_limit ?? null,
						token_reset_duration: hasTokenMaxLimit ? config.rate_limit?.token_reset_duration || "1h" : null,
						request_max_limit: config.rate_limit?.request_max_limit ?? null,
						request_reset_duration: hasRequestMaxLimit ? config.rate_limit?.request_reset_duration || "1h" : null,
					};
				}

				const existingConfig = existingConfigs?.find((item) => (config.id ? item.id === config.id : item.provider === config.provider));
				if (existingConfig?.rate_limit) {
					return {};
				}

				return undefined;
			})(),
		}));
	};

	const budgetSignature = (budgets?: BudgetComparisonEntry[]) =>
		(budgets || [])
			.filter((budget) => budget.max_limit !== undefined)
			.map((budget) => `${budget.id ?? ""}:${budget.max_limit}:${budget.reset_duration ?? ""}`)
			.sort()
			.join("|");

	const parseResetDurationMs = (duration?: string) => {
		if (!duration) return null;
		const match = duration.match(/^(\d+(?:\.\d+)?)(ms|s|m|h|d|w|M|Y)$/);
		if (!match) return null;
		const amount = Number(match[1]);
		const unit = match[2];
		const multipliers: Record<string, number> = {
			ms: 1,
			s: 1000,
			m: 60 * 1000,
			h: 60 * 60 * 1000,
			d: 24 * 60 * 60 * 1000,
			w: 7 * 24 * 60 * 60 * 1000,
			M: 30 * 24 * 60 * 60 * 1000,
			Y: 365 * 24 * 60 * 60 * 1000,
		};
		return amount * multipliers[unit];
	};

	const formatBudgetAmount = (value: number) =>
		new Intl.NumberFormat("en-US", {
			style: "currency",
			currency: "USD",
			maximumFractionDigits: 2,
		}).format(value);

	const findBudgetUsageWarning = (
		currentBudgets: BudgetComparisonEntry[] | undefined,
		existingBudgets: BudgetComparisonEntry[] | undefined,
		scopeLabel: string,
	) => {
		const current = (currentBudgets || [])
			.filter(
				(
					budget,
				): budget is BudgetComparisonEntry & {
					max_limit: number;
					reset_duration: string;
				} => {
					return budget.max_limit !== undefined && !!budget.reset_duration;
				},
			)
			.sort((left, right) => (parseResetDurationMs(left.reset_duration) ?? 0) - (parseResetDurationMs(right.reset_duration) ?? 0));
		const existingByID = new Map((existingBudgets || []).filter((budget) => budget.id).map((budget) => [budget.id, budget]));
		const existingByDuration = new Map((existingBudgets || []).map((budget) => [budget.reset_duration, budget]));
		const reconciled: BudgetComparisonEntry[] = [];

		for (const budget of current) {
			const existing = budget.id ? existingByID.get(budget.id) : existingByDuration.get(budget.reset_duration);
			if (existing) {
				const configChanged = existing.max_limit !== budget.max_limit || existing.reset_duration !== budget.reset_duration;
				const usage = existing.current_usage ?? 0;
				if (configChanged && usage >= budget.max_limit) {
					return `${scopeLabel} ${budget.reset_duration} budget has ${formatBudgetAmount(usage)} usage, which meets or exceeds the new ${formatBudgetAmount(budget.max_limit)} limit.`;
				}
				reconciled.push({ ...budget, current_usage: usage });
				continue;
			}

			const targetDuration = parseResetDurationMs(budget.reset_duration);
			const closestShorter = reconciled.reduce<BudgetComparisonEntry | null>((closest, candidate) => {
				const candidateDuration = parseResetDurationMs(candidate.reset_duration);
				const closestDuration = parseResetDurationMs(closest?.reset_duration);
				if (targetDuration === null || candidateDuration === null || candidateDuration >= targetDuration) {
					return closest;
				}
				if (closest === null || closestDuration === null || candidateDuration > closestDuration) {
					return candidate;
				}
				return closest;
			}, null);
			const inheritedUsage = closestShorter?.current_usage ?? 0;
			if (inheritedUsage >= budget.max_limit) {
				return `${scopeLabel} ${budget.reset_duration} budget will inherit ${formatBudgetAmount(inheritedUsage)} from the ${closestShorter?.reset_duration} budget, which meets or exceeds the new ${formatBudgetAmount(budget.max_limit)} limit.`;
			}
			reconciled.push({ ...budget, current_usage: inheritedUsage });
		}

		return null;
	};

	const getBudgetUsageWarning = (data: FormData) => {
		if (!isEditing || !virtualKey || isManagedByProfile) {
			return null;
		}

		const vkWarning = findBudgetUsageWarning(data.budgets, virtualKey.budgets, "Virtual key");
		if (vkWarning) {
			return vkWarning;
		}

		const existingProviderConfigs = new Map<string, NonNullable<VirtualKey["provider_configs"]>[number]>();
		(virtualKey.provider_configs || []).forEach((config) => {
			existingProviderConfigs.set(String(config.id ?? config.provider), config);
		});
		for (const config of data.providerConfigs || []) {
			const existingConfig = existingProviderConfigs.get(String(config.id ?? config.provider));
			const providerLabel = ProviderLabels[config.provider as ProviderName] ?? config.provider;
			const warning = findBudgetUsageWarning(config.budgets, existingConfig?.budgets, `${providerLabel} provider`);
			if (warning) {
				return warning;
			}
		}

		return null;
	};

	const hasBudgetResetRelevantChanges = (data: FormData) => {
		if (!isEditing || !virtualKey || isManagedByProfile) {
			return false;
		}

		const currentBudgets = (data.budgets || []).filter(
			(budget): budget is { id?: string; max_limit: number; reset_duration: string } => budget.max_limit !== undefined,
		);
		const existingBudgets = virtualKey.budgets || [];
		const hasBudgetFields =
			currentBudgets.length > 0 ||
			existingBudgets.length > 0 ||
			(data.providerConfigs || []).some((config) => (config.budgets || []).some((budget) => budget.max_limit !== undefined)) ||
			(virtualKey.provider_configs || []).some((config) => (config.budgets || []).length > 0);

		if (budgetSignature(currentBudgets) !== budgetSignature(existingBudgets)) {
			return true;
		}

		if (hasBudgetFields && data.budgetCalendarAligned !== (virtualKey.calendar_aligned ?? false)) {
			return true;
		}

		const existingProviderConfigs = new Map<string, NonNullable<VirtualKey["provider_configs"]>[number]>();
		(virtualKey.provider_configs || []).forEach((config) => {
			existingProviderConfigs.set(String(config.id ?? config.provider), config);
		});

		const currentProviderConfigs = new Map<string, NonNullable<FormData["providerConfigs"]>[number]>();
		(data.providerConfigs || []).forEach((config) => {
			currentProviderConfigs.set(String(config.id ?? config.provider), config);
		});

		const providerConfigKeys = new Set([...existingProviderConfigs.keys(), ...currentProviderConfigs.keys()]);
		for (const key of providerConfigKeys) {
			const currentSignature = budgetSignature(currentProviderConfigs.get(key)?.budgets);
			const existingSignature = budgetSignature(existingProviderConfigs.get(key)?.budgets);
			if (currentSignature !== existingSignature) {
				return true;
			}
		}

		return false;
	};

	const handleRotateVirtualKey = async () => {
		if (!virtualKey) return;
		if (!hasUpdateAccess) {
			toast.error("You don't have permission to perform this action");
			return;
		}
		try {
			await rotateVirtualKey(virtualKey.id).unwrap();
			toast.success("Virtual key rotated successfully");
			setShowRotateWarning(false);
			onSave();
		} catch (error) {
			toast.error(getErrorMessage(error));
		}
	};

	const submitVirtualKeyForm = async (data: FormData, resetBudgetUsage = false) => {
		if (!canSubmit) {
			toast.error("You don't have permission to perform this action");
			return;
		}
		try {
			// Managed VKs only allow name + description updates; all other fields are owned by the access profile.
			if (isManagedByProfile && virtualKey) {
				await updateVirtualKey({
					vkId: virtualKey.id,
					data: {
						name: data.name,
						description: data.description,
					},
				}).unwrap();
				toast.success("Virtual key updated");
				onSave();
				return;
			}

			// Normalize provider configs to ensure weights are numbers and handle budget/rate limits
			const normalizedProviderConfigs = data.providerConfigs
				? normalizeProviderConfigs(data.providerConfigs, virtualKey?.provider_configs)
				: [];
			const selectedTeamIds = data.teamIds?.length ? data.teamIds : data.teamId ? [data.teamId] : [];
			const selectedCustomerIds = data.customerIds?.length ? data.customerIds : data.customerId ? [data.customerId] : [];
			const selectedUserIds = data.userIds || [];
			const selectedBusinessUnitIds = data.businessUnitIds || [];
			// Without assign rights the key's user links are left as they are.
			const userIdsPayload = canAssignUser ? { user_ids: selectedUserIds } : {};

			if (isEditing && virtualKey) {
				// Update existing virtual key
				// Only include expires_at when the user actually changed the expiry field
				// (a timestamp sets it, "" clears it). Pre-filled defaultValues are not dirty,
				// so an unchanged expired key won't resend its old expired timestamp and
				// cause the backend to reject the edit.
				const expiryChanged = !!form.formState.dirtyFields.expiresAt;
				const expiryPayload = expiryChanged
					? data.expiresAt
						? { expires_at: new Date(data.expiresAt).toISOString() }
						: virtualKey?.expires_at
							? { expires_at: "" }
							: {}
					: {};

				const updateData: UpdateVirtualKeyRequest = {
					name: data.name,
					description: data.description,
					provider_configs: normalizedProviderConfigs,
					mcp_configs: data.mcpConfigs,
					team_id: selectedTeamIds.length > 0 ? selectedTeamIds[0] : null,
					team_ids: selectedTeamIds,
					customer_id: selectedCustomerIds.length > 0 ? selectedCustomerIds[0] : null,
					customer_ids: selectedCustomerIds,
					business_unit_ids: selectedBusinessUnitIds,
					...userIdsPayload,
					is_active: data.isActive,
					calendar_aligned: data.budgetCalendarAligned,
					reset_budget_usage: resetBudgetUsage,
					...expiryPayload,
				};

				// Add budgets if enabled
				const validBudgets = (data.budgets || []).filter(
					(b): b is { id?: string; max_limit: number; reset_duration: string } => b.max_limit !== undefined,
				);
				const hadBudget = virtualKey.budgets && virtualKey.budgets.length > 0;
				if (validBudgets.length > 0) {
					updateData.budgets = validBudgets;
				} else if (hadBudget) {
					updateData.budgets = [];
				}

				// Add rate limit if enabled
				const hadRateLimit = !!virtualKey.rate_limit;
				const hasTokenMaxLimit = data.tokenMaxLimit !== undefined;
				const hasRequestMaxLimit = data.requestMaxLimit !== undefined;
				const hasRateLimit = hasTokenMaxLimit || hasRequestMaxLimit;
				if (hasRateLimit) {
					updateData.rate_limit = {
						token_max_limit: data.tokenMaxLimit ?? null,
						token_reset_duration: hasTokenMaxLimit ? data.tokenResetDuration || "1h" : null,
						request_max_limit: data.requestMaxLimit ?? null,
						request_reset_duration: hasRequestMaxLimit ? data.requestResetDuration || "1h" : null,
					};
				} else if (hadRateLimit) {
					updateData.rate_limit = {};
				}

				await updateVirtualKey({
					vkId: virtualKey.id,
					data: updateData,
				}).unwrap();

				toast.success("Virtual key updated successfully");
			} else {
				// Create new virtual key
				const baseCreateData: CreateVirtualKeyRequest = {
					name: data.name,
					description: data.description || undefined,
					provider_configs: normalizedProviderConfigs,
					mcp_configs: data.mcpConfigs,
					team_id: selectedTeamIds.length > 0 ? selectedTeamIds[0] : undefined,
					team_ids: selectedTeamIds,
					customer_id: selectedCustomerIds.length > 0 ? selectedCustomerIds[0] : undefined,
					customer_ids: selectedCustomerIds,
					business_unit_ids: selectedBusinessUnitIds,
					...userIdsPayload,
					is_active: data.isActive,
					// VK-level setting that governs both budget and rate-limit calendar alignment.
					calendar_aligned: data.budgetCalendarAligned,
					// Optional expiry: send as UTC ISO string, or omit for no expiry
					...(data.expiresAt ? { expires_at: new Date(data.expiresAt).toISOString() } : {}),
				};

				// Add budgets if enabled
				const validBudgets = (data.budgets || []).filter(
					(b): b is { id?: string; max_limit: number; reset_duration: string } => b.max_limit !== undefined,
				);
				if (validBudgets.length > 0) {
					baseCreateData.budgets = validBudgets;
				}

				// Add rate limit if enabled
				const hasTokenMaxLimit = data.tokenMaxLimit !== undefined;
				const hasRequestMaxLimit = data.requestMaxLimit !== undefined;
				if (hasTokenMaxLimit || hasRequestMaxLimit) {
					baseCreateData.rate_limit = {
						token_max_limit: data.tokenMaxLimit,
						token_reset_duration: hasTokenMaxLimit ? data.tokenResetDuration || "1h" : undefined,
						request_max_limit: data.requestMaxLimit,
						request_reset_duration: hasRequestMaxLimit ? data.requestResetDuration || "1h" : undefined,
					};
				}

				await createVirtualKey(baseCreateData).unwrap();

				toast.success("Virtual key created successfully");
			}

			onSave();
		} catch (error: any) {
			if (error?.status === 409) {
				form.setError("name", { message: getErrorMessage(error) });
				return;
			}
			toast.error(getErrorMessage(error));
		}
	};

	// Budget lines have no inline field errors, so surface why the submit was blocked.
	const onInvalid = (errors: FieldErrors<z.input<typeof formSchema>>) => {
		const providerErrors = Array.isArray(errors.providerConfigs) ? errors.providerConfigs : [];
		const lineGroups = [errors.budgets, ...providerErrors.map((pc) => pc?.budgets)];
		for (const line of lineGroups.flatMap((group) => (Array.isArray(group) ? group : []))) {
			const message = line?.max_limit?.message || line?.reset_duration?.message;
			if (message) {
				toast.error(message);
				return;
			}
		}
	};

	// Handle form submission
	const onSubmit = async (data: FormData) => {
		if (hasBudgetResetRelevantChanges(data)) {
			setPendingBudgetResetData(data);
			setPendingBudgetUsageWarning(getBudgetUsageWarning(data));
			setShowBudgetResetPrompt(true);
			return;
		}

		await submitVirtualKeyForm(data, false);
	};

	const handleBudgetResetChoice = async (resetBudgetUsage: boolean) => {
		if (!pendingBudgetResetData) return;
		const data = pendingBudgetResetData;
		setPendingBudgetResetData(null);
		setPendingBudgetUsageWarning(null);
		setShowBudgetResetPrompt(false);
		await submitVirtualKeyForm(data, resetBudgetUsage);
	};

	return (
		<Sheet open={isOpen} onOpenChange={(open) => !open && handleClose()}>
			<SheetContent
				className="flex w-full flex-col gap-4 overflow-x-hidden p-0 pt-4"
				data-testid="vk-sheet-content"
				onInteractOutside={(e) => e.preventDefault()}
				onEscapeKeyDown={() => handleClose()}
			>
				<SheetHeader className="flex flex-col items-start px-0 py-4" headerClassName="mb-0 sticky -top-4 bg-card z-10 px-8">
					<SheetTitle className="flex items-center gap-2">
						{isEditing ? virtualKey?.name : "Create Virtual Key"}
						{!canSubmit && (
							<Badge variant="outline" className="text-amber-500 border-amber-500/30 bg-amber-500/10 text-xs">
								View Only
							</Badge>
						)}
					</SheetTitle>
					<SheetDescription>
						{isEditing
							? "Update the virtual key configuration and permissions."
							: "Create a new virtual key with specific permissions, budgets, and rate limits."}{" "}
						{isEditing && virtualKey?.id ? (
							<>
								Custom cost rates:{" "}
								<a
									href={`/workspace/custom-pricing/overrides?scope_kind=virtual_key&virtual_key_id=${encodeURIComponent(virtualKey.id)}`}
									className="text-primary underline underline-offset-2"
									data-testid="vk-pricing-overrides-link"
								>
									Pricing Overrides for this key
								</a>
								.
							</>
						) : null}
					</SheetDescription>
					{!canSubmit && (
						<div className="w-full rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-500 mt-2">
							View-only access: this virtual key cannot be modified.
						</div>
					)}
					<div className="relative mt-3 w-full">
						<Search className="text-muted-foreground absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2" />
						<Input
							type="search"
							value={sheetSearch}
							onChange={(e) => setSheetSearch(e.target.value)}
							placeholder="Search providers in this key..."
							className="h-8 pl-8"
							data-testid="vk-sheet-search"
							aria-label="Search providers on this virtual key"
						/>
					</div>
				</SheetHeader>

				<Form {...form}>
					<form onSubmit={form.handleSubmit(onSubmit, onInvalid)} className="flex h-full flex-col gap-6">
						<div className="grow space-y-4 px-8">
							{isManagedByProfile && (
								<Alert variant="info">
									<Lock className="h-4 w-4" />
									<AlertDescription>
										This virtual key is managed by an access profile. Only the name and description can be modified — providers, budgets,
										rate limits, and MCP access are controlled by the profile.
									</AlertDescription>
								</Alert>
							)}

							{isTeamLocked && !isManagedByProfile && (
								<Alert variant="info">
									<Users className="h-4 w-4" />
									<AlertDescription>
										Creating this virtual key under team <span className="font-medium">{attachedTeam?.name ?? attachedTeamId}</span>. Team
										assignment is pre-set — all other fields are editable.
									</AlertDescription>
								</Alert>
							)}

							{/* Assigned User — displayed when Access Profile-managed */}
							{isManagedByProfile && (
								<div className="space-y-1">
									<Label className="text-sm font-medium">Assigned User(s)</Label>
									<p className="text-muted-foreground text-xs">
										Managed by Access Profile: {directUsers.map((u) => u.name || u.email || u.id).join(", ")}
									</p>
								</div>
							)}

							{/* Basic Information */}
							<div className="space-y-4">
								<FormField
									control={form.control}
									name="name"
									render={({ field }) => (
										<FormItem>
											<FormLabel>Name *</FormLabel>
											<FormControl>
												<Input placeholder="e.g., Production API Key" data-testid="vk-name-input" disabled={!canSubmit} {...field} />
											</FormControl>
											<FormMessage />
										</FormItem>
									)}
								/>

								<FormField
									control={form.control}
									name="description"
									render={({ field }) => (
										<FormItem>
											<FormLabel>Description</FormLabel>
											<FormControl>
												<Textarea placeholder="This key is used for..." data-testid="vk-description-input" disabled={!canSubmit} {...field} rows={3} />
											</FormControl>
											<FormMessage />
										</FormItem>
									)}
								/>
							</div>
							<fieldset
								disabled={!canSubmit || isManagedByProfile}
								aria-disabled={!canSubmit || isManagedByProfile}
								inert={(!canSubmit || isManagedByProfile) ? true : undefined}
								className={(!canSubmit || isManagedByProfile) ? "pointer-events-none space-y-4 opacity-70" : "space-y-4"}
							>
								<div className="space-y-4">
									<FormField
										control={form.control}
										name="isActive"
										render={({ field }) => (
											<FormItem>
												<Toggle label="Is this key active?" val={field.value} setVal={field.onChange} data-testid="vk-is-active-toggle" />
											</FormItem>
										)}
									/>
									<FormField
										control={form.control}
										name="expiresAt"
										render={({ field }) => <ExpiryPickerField value={field.value} onChange={field.onChange} />}
									/>
								</div>
								{/* Provider Configurations */}
								<div className="space-y-2">
									<div className="flex items-center gap-2">
										<Label className="text-sm font-medium">Provider Configurations</Label>
										<TooltipProvider>
											<Tooltip>
												<TooltipTrigger asChild>
													<span>
														<Info className="text-muted-foreground h-3 w-3" />
													</span>
												</TooltipTrigger>
												<TooltipContent>
													<p>
														LLM / model access for this key. Leave empty for an MCP-only key. Add providers + allowed models for chat.
														Customer = all its teams and users; Team = only that team&apos;s members.
													</p>
												</TooltipContent>
											</Tooltip>
										</TooltipProvider>
									</div>
									<p className="text-muted-foreground text-xs">
										Models door: empty = no LLM. Pair with MCP configs below for tools-only, models-only, or both.
									</p>

									{/* Add Provider Dropdown */}
									<div className="flex gap-2">
										<Select
											value={selectedProvider}
											onValueChange={(provider) => {
												if (provider === "__manage_providers__") {
													navigate({ to: "/workspace/providers" });
													setSelectedProvider("");
													return;
												}
												handleAddProvider(provider);
												setSelectedProvider(""); // Reset to placeholder state
											}}
										>
											<SelectTrigger className="flex-1" data-testid="vk-provider-select">
												<SelectValue placeholder="Select a provider to add" />
											</SelectTrigger>
											<SelectContent>
												{(() => {
													// Filter out already configured providers
													const unconfiguredProviders = availableProviders.filter(
														(provider) => !providerConfigs.some((config) => config.provider === provider.name),
													);

													if (unconfiguredProviders.length === 0) {
														return (
															<SelectItem
																value="__manage_providers__"
																className="text-muted-foreground hover:text-foreground"
																data-testid="vk-provider-config-link"
															>
																<span>
																	No providers left to configure. <span className="text-primary font-medium underline">Click to add</span>
																</span>
															</SelectItem>
														);
													}

													// Separate base providers and custom providers
													const baseProviders = unconfiguredProviders.filter((provider) => !provider.custom_provider_config);
													const customProviders = unconfiguredProviders.filter((provider) => provider.custom_provider_config);

													return (
														<>
															{/* Base providers first */}
															{baseProviders
																.filter((p) => p.name)
																.map((provider, index) => (
																	<SelectItem key={`base-${index}`} value={provider.name}>
																		<RenderProviderIcon provider={provider.name as KnownProvider} size="sm" className="h-4 w-4" />
																		{ProviderLabels[provider.name as ProviderName]}
																	</SelectItem>
																))}

															{/* Custom providers second */}
															{customProviders
																.filter((p) => p.name)
																.map((provider, index) => (
																	<SelectItem key={`custom-${index}`} value={provider.name}>
																		<RenderProviderIcon
																			provider={provider.custom_provider_config?.base_provider_type || (provider.name as KnownProvider)}
																			size="sm"
																			className="h-4 w-4"
																		/>
																		{provider.name}
																	</SelectItem>
																))}
														</>
													);
												})()}
											</SelectContent>
										</Select>
									</div>

									{/* Provider Configurations Table */}
									{providerConfigs.length > 0 && (
										<div className="rounded-md border px-2">
											<Accordion type="multiple" className="w-full">
												{providerConfigs.map((config, index) => {
													const providerConfig = availableProviders.find((provider) => provider.name === config.provider);
													return (
														<AccordionItem key={index} className="w-full" value={`${config.provider}-${index}`}>
															<AccordionTrigger className="flex h-12 items-center gap-0 px-1">
																<div className="flex w-full items-center justify-between">
																	<div className="flex w-fit items-center gap-2">
																		<RenderProviderIcon
																			provider={
																				providerConfig?.custom_provider_config?.base_provider_type || (config.provider as ProviderIconType)
																			}
																			size="sm"
																			className="h-4 w-4"
																		/>
																		{providerConfig?.custom_provider_config
																			? providerConfig.name
																			: ProviderLabels[config.provider as ProviderName]}
																	</div>
																	<Button
																		type="button"
																		variant="ghost"
																		size="icon"
																		aria-label={`Remove ${config.provider} provider`}
																		className="hover:bg-accent/50 h-8 w-8 rounded-sm p-2"
																		data-testid={`vk-delete-provider-${index}`}
																		onClick={(e) => {
																			e.stopPropagation();
																			handleRemoveProvider(index);
																		}}
																	>
																		<Trash2 className="h-4 w-4 opacity-75" />
																	</Button>
																</div>
															</AccordionTrigger>
															<AccordionContent className="flex flex-col gap-4 px-1 text-balance">
																<div className="flex w-full items-start gap-2">
																	<div className="w-1/4">
																		<NumberAndSelect
																			id={`vk-weight-${index}`}
																			label="Weight"
																			labelClassName="text-sm font-medium"
																			placeholder="Exclude from routing"
																			inputClassName="h-[38px] w-full"
																			dataTestId={`vk-weight-input-${index}`}
																			value={config.weight}
																			onChangeNumber={(value) => handleUpdateProviderConfig(index, "weight", value)}
																		/>
																	</div>
																	<div className="w-3/4 space-y-2">
																		<Label className="text-sm font-medium">
																			Allowed Models <span className="text-muted-foreground ml-auto text-xs italic">type to search</span>
																		</Label>
																		{(() => {
																			const hasWildcardModels = (config.allowed_models || []).includes("*");
																			return (
																				<ModelMultiselect
																					data-testid={`vk-models-multiselect-${index}`}
																					provider={config.provider}
																					keys={availableKeys
																						.filter((key) => key.provider === config.provider)
																						.map((key) => key.key_id)}
																					unfiltered
																					allowAllOption={true}
																					value={hasWildcardModels ? ["*"] : config.allowed_models || []}
																					onChange={(models: string[]) => {
																						const hadStar = (config.allowed_models || []).includes("*");
																						const hasStar = models.includes("*");
																						if (!hadStar && hasStar) {
																							handleUpdateProviderConfig(index, "allowed_models", ["*"]);
																						} else if (hadStar && hasStar && models.length > 1) {
																							handleUpdateProviderConfig(
																								index,
																								"allowed_models",
																								models.filter((m) => m !== "*"),
																							);
																						} else {
																							handleUpdateProviderConfig(index, "allowed_models", models);
																						}
																					}}
																					placeholder={
																						hasWildcardModels
																							? "All models allowed"
																							: (config.allowed_models || []).length === 0
																								? "Choose models for this key"
																								: config.provider
																									? ModelPlaceholders[config.provider as keyof typeof ModelPlaceholders] ||
																										ModelPlaceholders.default
																									: ModelPlaceholders.default
																					}
																					className="min-h-10 max-w-[500px] min-w-[200px]"
																				/>
																			);
																		})()}
																		<p className="text-muted-foreground text-xs">
																			Users with this VK only see these models. Leave empty to deny all, or choose “Allow All Models”.
																		</p>
																	</div>
																</div>

																{/* Blocked Models for this provider */}
																<div className="flex w-full items-start gap-2">
																	<div className="w-1/4" />
																	<div className="w-3/4 space-y-2">
																		<div className="flex items-center gap-2">
																			<Label className="text-sm font-medium">Blocked Models</Label>
																			<TooltipProvider>
																				<Tooltip>
																					<TooltipTrigger asChild>
																						<span>
																							<Info className="text-muted-foreground h-3 w-3" />
																						</span>
																					</TooltipTrigger>
																					<TooltipContent>
																						<p>
																							Models this VK must never serve. The denylist wins if a model appears in both Allowed Models
																							and Blocked Models.
																						</p>
																					</TooltipContent>
																				</Tooltip>
																			</TooltipProvider>
																		</div>
																		{(() => {
																			const hasWildcardBlocked = (config.blacklisted_models || []).includes("*");
																			return (
																				<ModelMultiselect
																					data-testid={`vk-models-blocked-multiselect-${index}`}
																					provider={config.provider}
																					keys={(() => {
																						const providerKeys = availableKeys.filter((key) => key.provider === config.provider);
																						const configKeyIds = config.key_ids || [];
																						return configKeyIds.includes("*")
																							? providerKeys.map((key) => key.key_id)
																							: providerKeys.filter((key) => configKeyIds.includes(key.key_id)).map((key) => key.key_id);
																					})()}
																					allowAllOption={true}
																					value={hasWildcardBlocked ? ["*"] : config.blacklisted_models || []}
																					onChange={(models: string[]) => {
																						const hadStar = (config.blacklisted_models || []).includes("*");
																						const hasStar = models.includes("*");
																						if (!hadStar && hasStar) {
																							handleUpdateProviderConfig(index, "blacklisted_models", ["*"]);
																						} else if (hadStar && hasStar && models.length > 1) {
																							handleUpdateProviderConfig(
																								index,
																								"blacklisted_models",
																								models.filter((m) => m !== "*"),
																							);
																						} else {
																							handleUpdateProviderConfig(index, "blacklisted_models", models);
																						}
																					}}
																					placeholder={
																						hasWildcardBlocked
																							? "All models blocked"
																							: (config.blacklisted_models || []).length === 0
																								? "No models blocked"
																								: "Search models..."
																					}
																					className="min-h-10 max-w-[500px] min-w-[200px]"
																				/>
																			);
																		})()}
																	</div>
																</div>

																{/* Allowed Keys for this provider */}
																{(() => {
																	const providerKeys = availableKeys.filter((key) => key.provider === config.provider);
																	const configKeyIds = config.key_ids || [];
																	const hasWildcard = configKeyIds.includes("*");
																	const allKeyOptions = [
																		{
																			label: "Allow All Keys",
																			value: "*",
																			description: "Allow all current and future keys for this provider",
																			provider: "",
																		},
																		...providerKeys.map((key) => ({
																			label: key.name,
																			value: key.key_id,
																			description:
																				key.models == null || key.models.includes("*")
																					? "All models"
																					: key.models.filter((m) => m !== "*").join(", ") || "No models (deny all)",
																			provider: key.provider,
																		})),
																	];
																	const selectedProviderKeys = hasWildcard
																		? [allKeyOptions[0]]
																		: providerKeys
																				.filter((key) => configKeyIds.includes(key.key_id))
																				.map((key) => ({
																					label: key.name,
																					value: key.key_id,
																					description:
																						key.models == null || key.models.includes("*")
																							? "All models"
																							: key.models.filter((m) => m !== "*").join(", ") || "No models (deny all)",
																					provider: key.provider,
																				}));

																	return (
																		<div className="mx-0.5 space-y-2">
																			<Label className="text-sm font-medium">Allowed Keys</Label>
																			<p className="text-muted-foreground text-xs">
																				Select specific keys or allow all. Leave empty to assign none for this provider.
																			</p>
																			<AsyncMultiSelect
																				hideSelectedOptions
																				isNonAsync
																				closeMenuOnSelect={false}
																				menuPlacement="auto"
																				defaultOptions={allKeyOptions}
																				views={{
																					multiValue: (multiValueProps: MultiValueProps<VirtualKeyType>) => {
																						return (
																							<div
																								{...multiValueProps.innerProps}
																								className="bg-accent dark:!bg-card flex cursor-pointer items-center gap-1 rounded-sm px-1 py-0.5 text-sm"
																							>
																								{multiValueProps.data.label}{" "}
																								<X
																									className="hover:text-foreground text-muted-foreground h-4 w-4 cursor-pointer"
																									onClick={(e) => {
																										e.stopPropagation();
																										multiValueProps.removeProps.onClick?.(e as any);
																									}}
																								/>
																							</div>
																						);
																					},
																					option: (optionProps: OptionProps<VirtualKeyType>) => {
																						const { Option } = components;
																						return (
																							<Option
																								{...optionProps}
																								className={cn(
																									"flex w-full cursor-pointer items-center gap-2 rounded-sm px-2 py-2 text-sm",
																									optionProps.isFocused && "bg-accent dark:!bg-card",
																									"hover:bg-accent",
																									optionProps.isSelected && "bg-accent dark:!bg-card",
																								)}
																							>
																								<span className="text-content-primary grow truncate text-sm">{optionProps.data.label}</span>
																								{optionProps.data.description && (
																									<span className="text-content-tertiary max-w-[70%] text-sm">
																										{optionProps.data.description}
																									</span>
																								)}
																							</Option>
																						);
																					},
																				}}
																				value={selectedProviderKeys}
																				onChange={(keys) => {
																					const hadStar = hasWildcard;
																					const hasStar = keys.some((k) => k.value === "*");
																					if (!hadStar && hasStar) {
																						// Just selected "Allow All Keys" — set to ["*"] only
																						handleUpdateProviderConfig(index, "key_ids", ["*"]);
																					} else if (hadStar && hasStar && keys.length > 1) {
																						// Had "*", still has "*", but user also selected a specific key — drop "*"
																						handleUpdateProviderConfig(
																							index,
																							"key_ids",
																							keys.filter((k) => k.value !== "*").map((k) => k.value as string),
																						);
																					} else {
																						handleUpdateProviderConfig(
																							index,
																							"key_ids",
																							keys.map((k) => k.value as string),
																						);
																					}
																				}}
																				placeholder={
																					hasWildcard
																						? "All keys allowed"
																						: configKeyIds.length === 0
																							? "No keys selected"
																							: "Select keys..."
																				}
																				className="hover:bg-accent w-full"
																				menuClassName="z-[60] max-h-[300px] overflow-y-auto w-full cursor-pointer custom-scrollbar"
																			/>
																		</div>
																	);
																})()}

																<DottedSeparator />

																{/* Provider Budget Configuration */}
																<MultiBudgetLines
																	data-testid={`vk-provider-budget-${index}`}
																	label="Provider Budget"
																	lines={
																		config.budgets && config.budgets.length > 0
																			? config.budgets.map((b) => ({
																					id: b.id,
																					max_limit: b.max_limit,
																					reset_duration: b.reset_duration || "1M",
																				}))
																			: []
																	}
																	onChange={(lines) => {
																		const updatedConfigs = [...providerConfigs];
																		updatedConfigs[index] = {
																			...updatedConfigs[index],
																			budgets: lines.map((l) => ({
																				id: l.id,
																				max_limit: l.max_limit,
																				reset_duration: l.reset_duration,
																			})),
																		};
																		form.setValue("providerConfigs", updatedConfigs, { shouldDirty: true });
																	}}
																/>

																<DottedSeparator />

																{/* Provider Rate Limit Configuration */}
																<div className="space-y-4">
																	<Label className="text-sm font-medium">Provider Rate Limits</Label>

																	<NumberAndSelect
																		id={`providerTokenLimit-${index}`}
																		labelClassName="font-normal"
																		label="Maximum Tokens"
																		value={config.rate_limit?.token_max_limit}
																		selectValue={config.rate_limit?.token_reset_duration || "1h"}
																		onChangeNumber={(value) => {
																			const currentRateLimit = config.rate_limit || {};
																			handleUpdateProviderConfig(index, "rate_limit", {
																				...currentRateLimit,
																				token_max_limit: value,
																			});
																		}}
																		onChangeSelect={(value) => {
																			const currentRateLimit = config.rate_limit || {};
																			handleUpdateProviderConfig(index, "rate_limit", {
																				...currentRateLimit,
																				token_reset_duration: value,
																			});
																		}}
																		options={resetDurationOptions}
																	/>

																	<NumberAndSelect
																		id={`providerRequestLimit-${index}`}
																		labelClassName="font-normal"
																		label="Maximum Requests"
																		value={config.rate_limit?.request_max_limit}
																		selectValue={config.rate_limit?.request_reset_duration || "1h"}
																		onChangeNumber={(value) => {
																			const currentRateLimit = config.rate_limit || {};
																			handleUpdateProviderConfig(index, "rate_limit", {
																				...currentRateLimit,
																				request_max_limit: value,
																			});
																		}}
																		onChangeSelect={(value) => {
																			const currentRateLimit = config.rate_limit || {};
																			handleUpdateProviderConfig(index, "rate_limit", {
																				...currentRateLimit,
																				request_reset_duration: value,
																			});
																		}}
																		options={resetDurationOptions}
																	/>
																</div>
															</AccordionContent>
														</AccordionItem>
													);
												})}
											</Accordion>
										</div>
									)}
									{/* Display validation errors for provider configurations */}
									{form.formState.errors.providerConfigs && (
										<div className="text-destructive text-sm">{form.formState.errors.providerConfigs.message}</div>
									)}
								</div>
								{/* MCP Client Configurations */}
								{((mcpClientsData && mcpClientsData.length > 0) || (mcpConfigs && mcpConfigs.length > 0)) && (
									<div className="mt-6 space-y-2">
										<div className="flex items-center gap-2">
											<Label className="text-sm font-medium">MCP Client Configurations</Label>
											<TooltipProvider>
												<Tooltip>
													<TooltipTrigger asChild>
														<span>
															<Info className="text-muted-foreground h-3 w-3" />
														</span>
													</TooltipTrigger>
													<TooltipContent>
														<p>
															Configure which MCP clients this virtual key can use and their allowed tools. Leaving this section empty
															blocks all MCP tools. After adding an MCP client, you must select specific tools or choose{" "}
															<span className="font-medium">Allow All Tools</span> to grant tool access.
														</p>
													</TooltipContent>
												</Tooltip>
											</TooltipProvider>
										</div>

										{/* MCP servers available on all virtual keys by default, excluding explicitly overridden ones */}
										{(() => {
											const defaultMCPClients = mcpClientsData.filter(
												(client) =>
													client.config?.allow_on_all_virtual_keys &&
													client.config?.name &&
													!mcpConfigs.some((config) => config.mcp_client_name === client.config?.name),
											);
											return defaultMCPClients.length > 0 ? (
												<div className="text-muted-foreground rounded-md border p-3 text-xs">
													<div className="flex items-start gap-1.5">
														<Info className="mt-0.5 h-3 w-3 shrink-0" />
														<span>
															The following MCP servers are available to this key by default with all tools enabled on that client:{" "}
															<span className="text-foreground font-medium">
																{defaultMCPClients.map((c) => c.config?.name).filter(Boolean).join(", ")}
															</span>
															. Adding an explicit config for any of them below will override the all-tools default for this key.
														</span>
													</div>
												</div>
											) : null;
										})()}

										{/* Add MCP Client Dropdown */}
										{mcpClientsData && mcpClientsData.length > 0 && (
											<div className="flex gap-2">
												<Select
													value={selectedMCPClient}
													onValueChange={(mcpClientId) => {
														handleAddMCPClient(mcpClientId);
														setSelectedMCPClient(""); // Reset to placeholder state
													}}
												>
													<SelectTrigger className="flex-1">
														<SelectValue placeholder="Select an MCP client to add" />
													</SelectTrigger>
													<SelectContent>
														{mcpClientsData.filter(
															(client) => client.config?.name && !mcpConfigs.some((config) => config.mcp_client_name === client.config?.name),
														).length > 0 ? (
															mcpClientsData
																.filter(
																	(client) =>
																		client.config?.name && !mcpConfigs.some((config) => config.mcp_client_name === client.config?.name),
																)
																.map((client, index) => {
																	const client_tools = client.tools || [];
																	const totalTools = client.config?.tools_to_execute?.includes("*")
																		? client_tools.length
																		: client_tools.filter((tool) => client.config?.tools_to_execute?.includes(tool.name)).length;
																	return (
																		<SelectItem key={index} value={client.config!.name}>
																			<div className="flex items-center gap-2">
																				{client.config?.name}
																				<span className="text-muted-foreground text-xs">
																					({totalTools} {totalTools === 1 ? "enabled tool" : "enabled tools"})
																				</span>
																			</div>
																		</SelectItem>
																	);
																})
														) : (
															<div className="text-muted-foreground px-2 py-1.5 text-sm">All MCP clients configured</div>
														)}
													</SelectContent>
												</Select>
											</div>
										)}

										{/* MCP Configurations Table */}
										{mcpConfigs.length > 0 && (
											<div className="rounded-md border">
												<Table>
													<TableHeader>
														<TableRow>
															<TableHead>MCP Client</TableHead>
															<TableHead>Allowed Tools</TableHead>
															<TableHead className="w-[50px]"></TableHead>
														</TableRow>
													</TableHeader>
													<TableBody>
														{mcpConfigs.map((config, index) => {
															const mcpClient = mcpClientsData?.find((client) => client.config?.name === config.mcp_client_name);

															// Handle new wildcard semantics for client-level filtering
															const clientToolsToExecute = mcpClient?.config?.tools_to_execute;
															let availableTools: any[] = [];

															if (!clientToolsToExecute || clientToolsToExecute.length === 0) {
																// nil/undefined or empty array - no tools available from client config
																availableTools = [];
															} else if (clientToolsToExecute.includes("*")) {
																// Wildcard - all tools available
																availableTools = mcpClient?.tools || [];
															} else {
																// Specific tools listed
																availableTools = (mcpClient?.tools || []).filter((tool) => clientToolsToExecute.includes(tool.name)) || [];
															}

															const enabledToolsByConfig =
																(mcpClient?.tools || []).filter((tool) => config.tools_to_execute?.includes(tool.name)) || [];
															const selectedTools = config.tools_to_execute || [];

															return (
																<TableRow key={`${config.mcp_client_name}-${index}`}>
																	<TableCell className="w-[150px]">{config.mcp_client_name}</TableCell>
																	<TableCell>
																		<MultiSelect
																			options={[
																				{
																					label: "Allow All Tools",
																					value: "*",
																					description: "Allow all current and future tools",
																				},
																				...[...availableTools, ...enabledToolsByConfig]
																					.filter((tool, index, arr) => arr.findIndex((t) => t.name === tool.name) === index)
																					.map((tool) => ({
																						label: tool.name,
																						value: tool.name,
																						description: tool.description,
																					})),
																			]}
																			defaultValue={selectedTools}
																			onValueChange={(tools: string[]) => {
																				const hadStar = selectedTools.includes("*");
																				const hasStar = tools.includes("*");
																				if (!hadStar && hasStar) {
																					// Just selected "Allow All Tools" — set to ["*"] only
																					handleUpdateMCPConfig(index, "tools_to_execute", ["*"]);
																				} else if (hadStar && hasStar && tools.length > 1) {
																					// Had "*", still has "*", but user also selected a specific tool — drop "*"
																					handleUpdateMCPConfig(
																						index,
																						"tools_to_execute",
																						tools.filter((t) => t !== "*"),
																					);
																				} else {
																					handleUpdateMCPConfig(index, "tools_to_execute", tools);
																				}
																			}}
																			placeholder={
																				selectedTools.length === 0
																					? "No tools selected"
																					: selectedTools.includes("*")
																						? "All tools allowed"
																						: "Select tools..."
																			}
																			variant="inverted"
																			className="hover:bg-accent w-full bg-white dark:bg-zinc-800"
																			commandClassName="w-full max-w-96"
																			modalPopover={true}
																			animation={0}
																		/>
																	</TableCell>
																	<TableCell>
																		<Button
																			type="button"
																			variant="ghost"
																			size="sm"
																			onClick={() => handleRemoveMCPClient(index)}
																			data-testid={`vk-delete-mcp-${index}`}
																		>
																			<Trash2 className="h-4 w-4" />
																		</Button>
																	</TableCell>
																</TableRow>
															);
														})}
													</TableBody>
												</Table>
											</div>
										)}
									</div>
								)}
								<DottedSeparator className="mt-6 mb-5" />
								{/* Budget Configuration */}
								<div className="space-y-4">
									<MultiBudgetLines
										data-testid="vk-budget-lines"
										label="Budget Configuration"
										lines={form.watch("budgets") ?? []}
										onChange={(lines) => {
											form.setValue("budgets", lines, { shouldDirty: true });
										}}
										onReset={clearVirtualKeyBudget}
										showReset={isEditing && !!(virtualKey?.budgets?.length || (watchedBudgets && watchedBudgets.length > 0))}
									/>

									{/* Reassign team confirmation dialog */}
									<AlertDialog
										open={showReassignTeamWarning}
										onOpenChange={(open) => {
											setShowReassignTeamWarning(open);
											if (!open) {
												setPendingTeamId(null);
											}
										}}
									>
										<AlertDialogContent>
											<AlertDialogHeader>
												<AlertDialogTitle>Reassign to a different team?</AlertDialogTitle>
												<AlertDialogDescription>
													This key is currently assigned to another team. Reassigning it will move budget tracking to this team — future
													requests through this key will count against this team’s budget, not the previous one.
												</AlertDialogDescription>
											</AlertDialogHeader>
											<AlertDialogFooter>
												<AlertDialogCancel data-testid="virtual-key-reassign-cancel" onClick={() => setPendingTeamId(null)}>
													Cancel
												</AlertDialogCancel>
												<AlertDialogAction
													data-testid="virtual-key-reassign-confirm"
													onClick={() => {
														if (pendingTeamId !== null) {
															form.setValue("teamId", pendingTeamId, {
																shouldDirty: true,
															});
														}
														setPendingTeamId(null);
														setShowReassignTeamWarning(false);
													}}
												>
													Reassign
												</AlertDialogAction>
											</AlertDialogFooter>
										</AlertDialogContent>
									</AlertDialog>
								</div>
								{/* Rate Limiting Configuration */}
								<div className="space-y-4">
									<div className="flex items-center justify-between gap-2">
										<Label className="text-sm font-medium">Rate Limiting Configuration</Label>
										{isEditing && (virtualKey?.rate_limit || watchedTokenMaxLimit || watchedRequestMaxLimit) && (
											<Button
												type="button"
												variant="ghost"
												size="sm"
												onClick={clearVirtualKeyRateLimits}
												data-testid="vk-rate-limit-reset-button"
											>
												<RotateCcw className="h-4 w-4" />
												Reset
											</Button>
										)}
									</div>

									<FormField
										control={form.control}
										name="tokenMaxLimit"
										render={({ field }) => (
											<FormItem>
												<NumberAndSelect
													id="tokenMaxLimit"
													labelClassName="font-normal"
													label="Maximum Tokens"
													value={field.value}
													selectValue={form.watch("tokenResetDuration") || "1h"}
													onChangeNumber={(value) => {
														field.onChange(value);
													}}
													onChangeSelect={(value) =>
														form.setValue("tokenResetDuration", value, {
															shouldDirty: true,
														})
													}
													options={resetDurationOptions}
												/>
												<FormMessage />
											</FormItem>
										)}
									/>

									<FormField
										control={form.control}
										name="requestMaxLimit"
										render={({ field }) => (
											<FormItem>
												<NumberAndSelect
													id="requestMaxLimit"
													labelClassName="font-normal"
													label="Maximum Requests"
													value={field.value}
													selectValue={form.watch("requestResetDuration") || "1h"}
													onChangeNumber={(value) => {
														field.onChange(value);
													}}
													onChangeSelect={(value) =>
														form.setValue("requestResetDuration", value, {
															shouldDirty: true,
														})
													}
													options={resetDurationOptions}
												/>
												<FormMessage />
											</FormItem>
										)}
									/>
								</div>
								{/* Calendar alignment — VK-wide setting that applies to both budgets and rate limits */}
								{showCalendarAlignToggle && (
									<div className="flex items-center justify-between gap-4 rounded-md border px-3 py-2">
										<div className="space-y-0.5">
											<Label htmlFor="vk-budget-calendar-aligned-toggle" className="text-sm font-normal">
												Align to calendar cycle
											</Label>
											<p id="vk-budget-calendar-aligned-description" className="text-muted-foreground text-xs">
												Reset budgets and rate limits at the start of each period (e.g. 1st of month) instead of rolling from creation date.
												Applies to durations of a day or longer.
											</p>
										</div>
										<Switch
											id="vk-budget-calendar-aligned-toggle"
											aria-describedby="vk-budget-calendar-aligned-description"
											checked={watchedBudgetCalendarAligned}
											onCheckedChange={handleCalendarAlignedChange}
											data-testid="vk-budget-calendar-aligned-toggle"
										/>
									</div>
								)}

								{/* Warning dialog shown when enabling calendar alignment on an existing VK */}
								<AlertDialog open={showCalendarAlignWarning} onOpenChange={setShowCalendarAlignWarning}>
									<AlertDialogContent>
										<AlertDialogHeader>
											<AlertDialogTitle>Reset budget and rate-limit usage?</AlertDialogTitle>
											<AlertDialogDescription>
												Enabling calendar alignment will reset budget usage to <span className="font-semibold">$0.00</span> and
												token/request rate-limit counters to <span className="font-semibold">0</span> for this virtual key, then snap each
												reset date to the start of its current period (e.g. start of day, week, month, or year). The usage reset cannot be
												undone, but calendar alignment can be turned off later. This will take effect when you save.
											</AlertDialogDescription>
										</AlertDialogHeader>
										<AlertDialogFooter>
											<AlertDialogCancel data-testid="vk-calendar-align-cancel-btn">Cancel</AlertDialogCancel>
											<AlertDialogAction
												data-testid="vk-calendar-align-enable-btn"
												onClick={() => {
													form.setValue("budgetCalendarAligned", true, {
														shouldDirty: true,
													});
													setShowCalendarAlignWarning(false);
												}}
											>
												Enable Calendar Alignment
											</AlertDialogAction>
										</AlertDialogFooter>
									</AlertDialogContent>
								</AlertDialog>
								<>
									<DottedSeparator className="my-6" />

										{/* Entity Assignment */}
										<div className="space-y-4">
											<div>
												<Label className="text-sm font-medium">Entity Assignment</Label>
												<p className="text-muted-foreground text-xs mt-1">
													Attach this key to Teams, Customers, Users, and Business units. Leave a field empty when that link is not needed.
												</p>
												<ul className="text-muted-foreground mt-1.5 list-disc space-y-0.5 pl-4 text-xs">
													<li>
														<span className="text-foreground font-medium">Customer</span> — every team and every user under that customer
														gets this key; usage counts against the user&apos;s budget, their team&apos;s budget and the customer budget.
													</li>
													<li>
														<span className="text-foreground font-medium">Team</span> — only that team&apos;s members get this key (not the
														customer&apos;s other teams); usage counts against the team budget.
													</li>
													<li>
														<span className="text-foreground font-medium">User</span> — only the selected users.
													</li>
													<li>
														<span className="text-foreground font-medium">Business unit</span> — every team inside that unit, and every
														user in those teams, gets this key. Usage counts against that user&apos;s budget, their team&apos;s budget, and the
														business unit&apos;s budget.
													</li>
												</ul>
											</div>

											<div className="flex flex-col gap-4">
												{teams?.length > 0 && (
													<FormField
														control={form.control}
														name="teamIds"
														render={({ field }) => (
															<FormItem>
																<FormLabel className="font-normal">
																	Teams {field.value && field.value.length > 0 ? `(${field.value.length})` : ""}
																</FormLabel>
																<MultiSelect
																	options={teamMultiSelectOptions}
																	defaultValue={field.value || []}
																	resetOnDefaultValueChange
																	onValueChange={(vals) => {
																		field.onChange(vals);
																		form.setValue("teamId", vals[0] || "", { shouldDirty: true });
																	}}
																	placeholder="Select teams..."
																	emptyIndicator="No teams found."
																	disabled={isTeamLocked}
																	maxCount={2}
																	className="border-input text-foreground hover:bg-accent min-h-9 rounded-sm bg-transparent font-normal"
																	popoverClassName="w-[var(--radix-popover-trigger-width)]"
																	data-testid="vk-teams-multiselect"
																/>
																<FormMessage />
															</FormItem>
														)}
													/>
												)}

												{customers?.length > 0 && (
													<FormField
														control={form.control}
														name="customerIds"
														render={({ field }) => (
															<FormItem>
																<FormLabel className="font-normal">
																	Customers {field.value && field.value.length > 0 ? `(${field.value.length})` : ""}
																</FormLabel>
																<MultiSelect
																	options={customerMultiSelectOptions}
																	defaultValue={field.value || []}
																	resetOnDefaultValueChange
																	onValueChange={(vals) => {
																		field.onChange(vals);
																		form.setValue("customerId", vals[0] || "", { shouldDirty: true });
																	}}
																	placeholder="Select customers..."
																	emptyIndicator="No customers found."
																	maxCount={2}
																	className="border-input text-foreground hover:bg-accent min-h-9 rounded-sm bg-transparent font-normal"
																	popoverClassName="w-[var(--radix-popover-trigger-width)]"
																	data-testid="vk-customers-multiselect"
																/>
																<FormMessage />
															</FormItem>
														)}
													/>
												)}

												{userMultiSelectOptions?.length > 0 && (
													<FormField
														control={form.control}
														name="userIds"
														render={({ field }) => (
															<FormItem>
																<FormLabel className="font-normal">
																	Users {field.value && field.value.length > 0 ? `(${field.value.length})` : ""}
																</FormLabel>
																<MultiSelect
																	options={userMultiSelectOptions}
																	defaultValue={field.value || []}
																	resetOnDefaultValueChange
																	onValueChange={(vals) => field.onChange(vals)}
																	placeholder="Select users..."
																	emptyIndicator="No approved users found."
																	disabled={!canAssignUser && isEditing}
																	maxCount={2}
																	className="border-input text-foreground hover:bg-accent min-h-9 rounded-sm bg-transparent font-normal"
																	popoverClassName="w-[var(--radix-popover-trigger-width)]"
																	data-testid="vk-users-multiselect"
																/>
																{!canAssignUser && isEditing ? (
																	<p className="text-destructive text-xs">
																		Need Virtual Keys + Governance update permission to assign users.
																	</p>
																) : null}
																<FormMessage />
															</FormItem>
														)}
													/>
												)}

												<FormField
													control={form.control}
													name="businessUnitIds"
													render={({ field }) => (
														<FormItem>
															<FormLabel className="font-normal">
																Business units {field.value && field.value.length > 0 ? `(${field.value.length})` : ""}
															</FormLabel>
															<MultiSelect
																options={businessUnitOptions}
																defaultValue={field.value || []}
																resetOnDefaultValueChange
																onValueChange={(vals) => field.onChange(vals)}
																placeholder="Select business units..."
																emptyIndicator="No business units found."
																maxCount={2}
																className="border-input text-foreground hover:bg-accent min-h-9 rounded-sm bg-transparent font-normal"
																popoverClassName="w-[var(--radix-popover-trigger-width)]"
																data-testid="vk-business-units-multiselect"
															/>
															{hasBusinessUnitsAccess && businessUnitsFailed ? (
																<p className="text-destructive text-xs">{getErrorMessage(businessUnitsError) || "Failed to load business units."}</p>
															) : null}
															<FormMessage />
														</FormItem>
													)}
												/>
											</div>
										</div>
								</>
							</fieldset>
						</div>
						<AlertDialog open={showRotateWarning} onOpenChange={setShowRotateWarning}>
							<AlertDialogContent>
								<AlertDialogHeader>
									<AlertDialogTitle>Rotate virtual key?</AlertDialogTitle>
									<AlertDialogDescription>
										This will replace the secret value for &quot;
										{virtualKey?.name}&quot;. The key ID, budgets, rate limits, provider permissions, MCP access, and assignments stay the
										same. The previous key value will stop working immediately.
									</AlertDialogDescription>
								</AlertDialogHeader>
								<AlertDialogFooter>
									<AlertDialogCancel data-testid="vk-rotate-cancel-btn">Cancel</AlertDialogCancel>
									<AlertDialogAction onClick={handleRotateVirtualKey} disabled={isRotating} data-testid="vk-rotate-confirm-btn">
										{isRotating ? "Rotating..." : "Rotate Key"}
									</AlertDialogAction>
								</AlertDialogFooter>
							</AlertDialogContent>
						</AlertDialog>
						<AlertDialog open={showBudgetResetPrompt} onOpenChange={setShowBudgetResetPrompt}>
							<AlertDialogContent data-testid="vk-budget-reset-dialog">
								<AlertDialogHeader>
									<AlertDialogTitle>{pendingBudgetUsageWarning ? "Preserve over-limit usage?" : "Reset budget usage?"}</AlertDialogTitle>
									<AlertDialogDescription>
										{pendingBudgetUsageWarning
											? `${pendingBudgetUsageWarning} You can preserve usage anyway, or reset usage to 0.`
											: "You changed a budget amount, reset frequency, or calendar alignment. Reset current budget usage to 0, or preserve the existing usage counters."}
									</AlertDialogDescription>
								</AlertDialogHeader>
								<AlertDialogFooter>
									<AlertDialogCancel onClick={() => handleBudgetResetChoice(false)} data-testid="vk-budget-reset-preserve-btn">
										{pendingBudgetUsageWarning ? "Preserve Anyway" : "Preserve Usage"}
									</AlertDialogCancel>
									<AlertDialogAction onClick={() => handleBudgetResetChoice(true)} data-testid="vk-budget-reset-confirm-btn">
										Reset Usage
									</AlertDialogAction>
								</AlertDialogFooter>
							</AlertDialogContent>
						</AlertDialog>
						{isEditing && virtualKey?.config_hash && (
							<div className="px-8">
								<ConfigSyncAlert className="mt-2" />
							</div>
						)}
						{/* Form Footer */}
						<div className="border-border bg-card sticky bottom-0 z-10 border-t px-8 py-4">
							<div className="flex items-center justify-between gap-2">
								{isEditing ? (
									<Button
										type="button"
										variant="outline"
										onClick={() => setShowRotateWarning(true)}
										disabled={!hasUpdateAccess || isRotating}
										data-testid="vk-rotate-btn"
									>
										<RotateCcw className="h-4 w-4" />
										{isRotating ? "Rotating..." : "Rotate Key"}
									</Button>
								) : (
									<span />
								)}
								<div className="flex justify-end gap-2">
									<Button type="button" variant="outline" onClick={handleClose} data-testid="vk-cancel-btn">
										Cancel
									</Button>
									<TooltipProvider>
										<Tooltip>
											<TooltipTrigger asChild>
												<span className="inline-block">
													<Button type="submit" disabled={isLoading || !form.formState.isDirty || !canSubmit} data-testid="vk-save-btn">
														{isLoading ? "Saving..." : isEditing ? "Update" : "Create"}
													</Button>
												</span>
											</TooltipTrigger>
											{(isLoading || !form.formState.isDirty || !canSubmit) && (
												<TooltipContent>
													<p>
														{!canSubmit
															? "You don't have permission to perform this action"
															: isLoading
																? "Saving..."
																: !form.formState.isDirty
																	? "No changes made"
																	: ""}
													</p>
												</TooltipContent>
											)}
										</Tooltip>
									</TooltipProvider>
								</div>
							</div>
						</div>
					</form>
				</Form>
			</SheetContent>
		</Sheet>
	);
}