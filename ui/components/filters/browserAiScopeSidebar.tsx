import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scrollArea";
import { Skeleton } from "@/components/ui/skeleton";
import { TruncatedLabel } from "@/components/ui/truncatedLabel";
import {
	DEFAULT_BROWSER_AI_SCOPE,
	type BrowserAiScopeSelection,
	type BrowserAiScopeType,
	scopeActiveLabel,
	scopeSectionTitle,
} from "@/app/workspace/browser-ai/browserAiScope";
import { useGetCustomersQuery, useGetSessionUsersQuery, useGetTeamsQuery } from "@/lib/store";
import { useGetBusinessUnitsQuery } from "@enterprise/lib/store/apis/businessUnitsApi";
import { cn } from "@/lib/utils";
import { ChevronDown, PanelLeftClose, PanelLeftOpen, RotateCcw, Search } from "lucide-react";
import { useCallback, useMemo, useState } from "react";

const COLLAPSE_STORAGE_KEY = "browser-ai-scope-sidebar-collapsed";

interface Props {
	selection: BrowserAiScopeSelection;
	onSelectionChange: (next: BrowserAiScopeSelection) => void;
}

interface ScopeItem {
	id: string;
	label: string;
	/** Primary line (name). */
	title: string;
	/** Secondary line (email) — Users only. */
	subtitle?: string;
}

function SectionSkeleton({ rows = 3 }: { rows?: number }) {
	return (
		<>
			{Array.from({ length: rows }).map((_, i) => (
				<div key={i} className="flex items-center gap-2.5 px-3 py-2">
					<Skeleton className="size-4 shrink-0 rounded-[4px]" />
					<Skeleton className="h-3.5 w-full rounded" />
				</div>
			))}
		</>
	);
}

function ScopeSection({
	title,
	scopeType,
	selection,
	onSelectionChange,
	dimension,
	defaultOpen,
}: {
	title: string;
	scopeType: Exclude<BrowserAiScopeType, "common">;
	selection: BrowserAiScopeSelection;
	onSelectionChange: (next: BrowserAiScopeSelection) => void;
	dimension: "customers" | "business_units" | "teams" | "users";
	defaultOpen?: boolean;
}) {
	const active = selection.scopeType === scopeType;
	const [open, setOpen] = useState(Boolean(defaultOpen || active));
	const [q, setQ] = useState("");
	const isUsers = dimension === "users";

	const visible = open || active;
	// Governance entities come from the governance tables (not from request logs),
	// so newly created Customers / BUs / Teams show up even before they have traffic.
	const customersQuery = useGetCustomersQuery(undefined, {
		skip: dimension !== "customers" || !visible,
	});
	const businessUnitsQuery = useGetBusinessUnitsQuery(undefined, {
		skip: dimension !== "business_units" || !visible,
	});
	const teamsQuery = useGetTeamsQuery(undefined, {
		skip: dimension !== "teams" || !visible,
	});
	const sessionUsersQuery = useGetSessionUsersQuery(undefined, {
		skip: !isUsers || !visible,
	});

	const activeQuery =
		dimension === "customers"
			? customersQuery
			: dimension === "business_units"
				? businessUnitsQuery
				: dimension === "teams"
					? teamsQuery
					: sessionUsersQuery;
	const isLoading = activeQuery.isLoading;
	const isError = activeQuery.isError;
	const isFetching = activeQuery.isFetching;

	const items = useMemo((): ScopeItem[] => {
		const qq = q.trim().toLowerCase();
		if (isUsers) {
			const rows = sessionUsersQuery.data || [];
			return rows
				.filter((u) => {
					const st = String(u.status || "").toLowerCase();
					if (st === "rejected" || st === "blocked") return false;
					if (!qq) return true;
					return [u.username, u.email, u.id].some((v) => String(v || "").toLowerCase().includes(qq));
				})
				.map((u) => {
					const name = String(u.username || "").trim() || String(u.email || "").trim() || u.id;
					const email = String(u.email || "").trim();
					// Canonical governance user UUID so delete-user cascades purge by scope_id.
					// Email/username stay in the label; ScopeAppliesToAgent still matches them.
					const id = String(u.id || "").trim() || (email || name).toLowerCase();
					const label = email ? `${name} · ${email}` : name;
					return { id, label, title: name, subtitle: email || undefined };
				});
		}
		const raw: { id: string; name?: string | null }[] =
			dimension === "customers"
				? customersQuery.data?.customers || []
				: dimension === "business_units"
					? businessUnitsQuery.data?.business_units || []
					: teamsQuery.data?.teams || [];
		return raw
			.filter((row) => Boolean(row?.id))
			.map((row) => {
				const name = String(row.name || "").trim() || row.id;
				return { id: row.id, label: name, title: name };
			})
			.filter((item) => !qq || item.title.toLowerCase().includes(qq) || item.id.toLowerCase().includes(qq))
			.sort((a, b) => a.title.localeCompare(b.title));
	}, [isUsers, sessionUsersQuery.data, customersQuery.data, businessUnitsQuery.data, teamsQuery.data, dimension, q]);

	const selectSection = () => {
		onSelectionChange({
			scopeType,
			scopeIds: selection.scopeType === scopeType ? selection.scopeIds : [],
			scopeLabels: selection.scopeType === scopeType ? selection.scopeLabels : {},
		});
		setOpen(true);
	};

	/** Press one entity → that scope only (single-select). Uncheck → stay on section, no entity. */
	const toggleId = (id: string, label: string) => {
		const current = selection.scopeType === scopeType ? selection.scopeIds : [];
		if (current.includes(id) && current.length === 1) {
			onSelectionChange({ scopeType, scopeIds: [], scopeLabels: {} });
			return;
		}
		onSelectionChange({
			scopeType,
			scopeIds: [id],
			scopeLabels: { [id]: label },
		});
	};

	return (
		<Collapsible open={open} onOpenChange={setOpen} className="last:pb-2">
			<CollapsibleTrigger
				className={cn(
					"flex h-8 w-full cursor-pointer items-center gap-1.5 px-2 py-2 text-sm font-medium hover:opacity-80",
					active && "text-primary",
				)}
				onClick={selectSection}
			>
				<ChevronDown className={cn("size-3.5 transition-transform", open ? "rotate-0" : "-rotate-90")} />
				<span>{title}</span>
				{active && selection.scopeIds.length > 0 ? (
					<span className="bg-primary/10 text-primary ml-auto rounded-full px-1.5 text-[10px] font-semibold">
						{selection.scopeIds.length}
					</span>
				) : null}
			</CollapsibleTrigger>
			<CollapsibleContent className="pt-1">
				{isError && !isLoading ? (
					<div className="text-destructive border-destructive/30 bg-destructive/5 rounded-sm border px-2 py-1.5 text-[11px]">
						Failed to load options
					</div>
				) : (
					<div className="divide-border divide-y overflow-hidden rounded-sm border">
						<div className="flex items-center gap-2 border-b px-2 py-1.5">
							<Search className="text-muted-foreground size-3.5 shrink-0" />
							<Input
								value={q}
								onChange={(e) => setQ(e.target.value)}
								placeholder={`Search ${title.toLowerCase()}`}
								className="h-7 border-0 bg-transparent px-0 text-xs shadow-none focus-visible:ring-0"
							/>
							{isFetching ? <span className="text-muted-foreground text-[10px]">…</span> : null}
						</div>
						{isLoading ? (
							<SectionSkeleton />
						) : items.length === 0 ? (
							<div className="text-muted-foreground px-3 py-2 text-[11px]">No {title.toLowerCase()} found</div>
						) : (
							items.map((item) => {
								const checked = active && selection.scopeIds.includes(item.id);
								return (
									<label
										key={item.id}
										className="hover:bg-muted/40 flex cursor-pointer items-center gap-2.5 px-3 py-2 text-xs"
									>
										<Checkbox
											checked={checked}
											onCheckedChange={() => {
												if (selection.scopeType !== scopeType) {
													onSelectionChange({
														scopeType,
														scopeIds: [item.id],
														scopeLabels: { [item.id]: item.label },
													});
												} else {
													toggleId(item.id, item.label);
												}
											}}
										/>
										<span className="min-w-0 flex-1">
											<TruncatedLabel className="block w-full">{item.title}</TruncatedLabel>
											{item.subtitle ? (
												<span className="text-muted-foreground block truncate text-[10px] leading-tight">
													{item.subtitle}
												</span>
											) : null}
										</span>
									</label>
								);
							})
						)}
					</div>
				)}
			</CollapsibleContent>
		</Collapsible>
	);
}

function readCollapsedPreference(): boolean {
	if (typeof window === "undefined") return true;
	const stored = window.localStorage.getItem(COLLAPSE_STORAGE_KEY);
	if (stored === "false") return false;
	if (stored === "true") return true;
	return true;
}

export function BrowserAiScopeSidebar({ selection, onSelectionChange }: Props) {
	// Read localStorage on first paint so expanded/collapsed width matches the
	// user's preference and the Target Apps card grid does not reflow.
	const [collapsed, setCollapsed] = useState(readCollapsedPreference);

	const toggleCollapsed = useCallback(() => {
		setCollapsed((prev) => {
			const next = !prev;
			if (typeof window !== "undefined") {
				window.localStorage.setItem(COLLAPSE_STORAGE_KEY, String(next));
			}
			return next;
		});
	}, []);

	const activeCount =
		selection.scopeType === "common" ? 0 : selection.scopeIds.length > 0 ? selection.scopeIds.length : 1;

	if (collapsed) {
		return (
			<button
				type="button"
				onClick={toggleCollapsed}
				className="bg-muted/60 hover:bg-muted group flex h-auto min-h-0 w-8 min-w-8 max-w-8 shrink-0 cursor-pointer flex-col items-center gap-2 overflow-hidden rounded-md border border-border py-3 text-sm font-medium"
				title="Show governance scope"
				aria-label="Show governance scope"
			>
				<PanelLeftOpen className="text-muted-foreground group-hover:text-foreground size-3.5 shrink-0 transition-colors" />
				<span className="text-muted-foreground select-none text-[10px] leading-none tracking-wide [writing-mode:vertical-rl]">
					Scope
				</span>
				{activeCount > 0 && (
					<span className="bg-primary/10 text-primary flex size-5 shrink-0 items-center justify-center rounded-full text-[10px] font-medium">
						{activeCount}
					</span>
				)}
			</button>
		);
	}

	return (
		<div className="bg-card flex h-full w-64 min-w-64 max-w-64 shrink-0 flex-col rounded-md border border-border">
			<div className="flex h-11 items-center justify-between border-b pr-2 pl-5">
				<span className="text-sm font-semibold">Governance</span>
				<div className="flex items-center gap-1">
					{selection.scopeType !== "common" && (
						<Button
							variant="outline"
							size="sm"
							className="text-muted-foreground h-7 px-2 text-xs"
							onClick={() => onSelectionChange(DEFAULT_BROWSER_AI_SCOPE)}
						>
							<RotateCcw className="size-3" />
							Common
						</Button>
					)}
					<Button variant="ghost" size="icon" className="size-7" onClick={toggleCollapsed} title="Hide" aria-label="Hide">
						<PanelLeftClose className="size-4" />
					</Button>
				</div>
			</div>

			<ScrollArea className="flex flex-1 overflow-y-auto p-2 pb-0" viewportClassName="no-table">
				<div className="flex grow flex-col gap-1">
					<button
						type="button"
						onClick={() => onSelectionChange(DEFAULT_BROWSER_AI_SCOPE)}
						className={cn(
							"flex w-full items-center gap-2 rounded-md border px-3 py-2 text-left text-sm font-medium transition-colors",
							selection.scopeType === "common"
								? "border-primary/40 bg-primary/10 text-primary"
								: "border-border hover:bg-muted/40",
						)}
					>
						<span className="min-w-0 flex-1">Common</span>
						<span className="text-muted-foreground text-[10px] font-normal">All (unassigned)</span>
					</button>

					<p className="text-muted-foreground px-2 pt-3 pb-1 text-[10px] uppercase tracking-wide">
						Assign to
					</p>

					<ScopeSection
						title="Customers"
						scopeType="customer"
						dimension="customers"
						selection={selection}
						onSelectionChange={onSelectionChange}
					/>
					<ScopeSection
						title="Business Units"
						scopeType="business_unit"
						dimension="business_units"
						selection={selection}
						onSelectionChange={onSelectionChange}
					/>
					<ScopeSection
						title="Teams"
						scopeType="team"
						dimension="teams"
						selection={selection}
						onSelectionChange={onSelectionChange}
					/>
					<ScopeSection
						title="Users"
						scopeType="user"
						dimension="users"
						selection={selection}
						onSelectionChange={onSelectionChange}
					/>
				</div>
			</ScrollArea>

			<div className="border-t px-3 py-2 text-[10px] leading-snug">
				{selection.scopeType === "common" ? (
					<p className="text-muted-foreground">Common list + add/edit apply to everyone (unassigned).</p>
				) : selection.scopeIds.length === 0 ? (
					<p className="text-amber-600 dark:text-amber-400">
						Select one {scopeSectionTitle(selection.scopeType).replace(/s$/, "").toLowerCase()} on the left — then add/edit is only for them.
					</p>
				) : (
					<p className="text-foreground">
						<span className="text-muted-foreground">Active: </span>
						<span className="font-semibold text-primary">{scopeActiveLabel(selection)}</span>
						<span className="text-muted-foreground">
							{" "}
							— Common defaults listed; edits save here only (Common unchanged).
						</span>
					</p>
				)}
			</div>
		</div>
	);
}
