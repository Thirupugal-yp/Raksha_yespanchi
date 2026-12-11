import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useGetCustomersQuery, useGetTeamsQuery, useGetVirtualKeysQuery } from "@/lib/store";
import { useGetBusinessUnitsQuery } from "@enterprise/lib/store/apis/businessUnitsApi";
import { useGetRolesQuery } from "@enterprise/lib/store/apis/rbacApi";
import type { ActiveDirectoryConfig, ADRoleMapping, ADTeamSource } from "@enterprise/lib/store/apis/scimApi";
import { Plus, Trash2 } from "lucide-react";
import { PRODUCT_NAME } from "@/lib/constants/config";

const SELECT_CLASS = "border-input bg-background h-9 w-full rounded-md border px-3 text-sm";

const SYNC_INTERVALS: { value: number; label: string }[] = [
	{ value: 0, label: "Manual only" },
	{ value: 15, label: "Every 15 minutes" },
	{ value: 60, label: "Every hour" },
	{ value: 360, label: "Every 6 hours" },
	{ value: 1440, label: "Every 24 hours" },
];

const TEAM_SOURCES: { value: ADTeamSource; label: string; hint: string }[] = [
	{ value: "auto", label: "Automatic", hint: "Department first, otherwise the user's first AD group." },
	{ value: "department", label: "Department", hint: "Team = the user's AD department attribute." },
	{ value: "group", label: "AD group", hint: "Team = one of the user's AD groups (optionally filtered by prefix)." },
];

interface Props {
	config: ActiveDirectoryConfig;
	onChange: (next: ActiveDirectoryConfig) => void;
}

/**
 * Everything an Active Directory sync decides about the users and teams it creates: how people sign in,
 * which team they land in, what they get by default, and whether the sync runs by itself.
 */
export function ADProvisioningSettings({ config, onChange }: Props) {
	const { data: teamsData } = useGetTeamsQuery({ limit: 500, offset: 0 });
	const { data: vkData } = useGetVirtualKeysQuery({ limit: 500, offset: 0 });
	const { data: buData } = useGetBusinessUnitsQuery();
	const { data: customersData } = useGetCustomersQuery();
	const { data: rolesData } = useGetRolesQuery();

	const teams = (teamsData?.teams || []).slice().sort((a, b) => a.name.localeCompare(b.name));
	const virtualKeys = (vkData?.virtual_keys || []).filter((vk) => vk.is_active !== false);
	const businessUnits = buData?.business_units || [];
	const customers = customersData?.customers || [];
	const roles = (rolesData?.roles || []).map((r) => r.name).filter((name) => name !== "super_admin");

	const set = (patch: Partial<ActiveDirectoryConfig>) => onChange({ ...config, ...patch });
	const mappings = config.role_mappings || [];
	const setMappings = (next: ADRoleMapping[]) => set({ role_mappings: next });
	const teamSource = config.team_source || "auto";

	return (
		<>
			<Card>
				<CardHeader>
					<CardTitle className="text-base">Sync schedule &amp; sign-in</CardTitle>
					<CardDescription>When the directory is synced, and how Active Directory users prove who they are.</CardDescription>
				</CardHeader>
				<CardContent className="space-y-4">
					<div className="space-y-1">
						<Label>Automatic sync</Label>
						<select
							className={SELECT_CLASS}
							value={config.sync_interval_minutes || 0}
							onChange={(e) => set({ sync_interval_minutes: Number(e.target.value) })}
							data-testid="ad-sync-interval"
						>
							{SYNC_INTERVALS.map((o) => (
								<option key={o.value} value={o.value}>
									{o.label}
								</option>
							))}
						</select>
						<p className="text-muted-foreground text-[11px]">
							Runs on the {PRODUCT_NAME} server while Active Directory sync is enabled. Save to apply.
						</p>
					</div>

					<div className="flex items-center justify-between rounded-lg border p-3">
						<div className="pr-4">
							<Label className="text-sm font-medium">Disable users removed from Active Directory</Label>
							<p className="text-muted-foreground text-xs">
								Users that left the directory or were disabled there are set to disabled here (their sessions end). Only users created by
								this sync are touched, never the built-in admin. A sync that would disable more than half of the AD users is refused.
							</p>
						</div>
						<Switch checked={!!config.deactivate_removed} onCheckedChange={(v) => set({ deactivate_removed: v })} />
					</div>

					<div className="flex items-center justify-between rounded-lg border p-3">
						<div className="pr-4">
							<Label className="text-sm font-medium">Sign in with the Active Directory password</Label>
							<p className="text-muted-foreground text-xs">
								Synced users log in with their domain password (verified against the domain controller on every login). Users that are not
								from Active Directory keep their local password.
							</p>
						</div>
						<Switch checked={!!config.auth_via_ad} onCheckedChange={(v) => set({ auth_via_ad: v })} />
					</div>

					{config.auth_via_ad && (
						<div className="flex items-center justify-between rounded-lg border p-3">
							<div className="pr-4">
								<Label className="text-sm font-medium">Do not create a local password for AD users</Label>
								<p className="text-muted-foreground text-xs">
									The emailed temporary password stops working, so the domain password is the only way in.
								</p>
							</div>
							<Switch checked={!!config.disable_local_password_for_ad} onCheckedChange={(v) => set({ disable_local_password_for_ad: v })} />
						</div>
					)}
				</CardContent>
			</Card>

			<Card>
				<CardHeader>
					<CardTitle className="text-base">Teams</CardTitle>
					<CardDescription>
						A user belongs to exactly one team. AD teams are created automatically; a team an administrator assigned by hand is never
						overridden.
					</CardDescription>
				</CardHeader>
				<CardContent className="space-y-4">
					<div className="grid grid-cols-1 gap-4 md:grid-cols-2">
						<div className="space-y-1">
							<Label>Team comes from</Label>
							<select
								className={SELECT_CLASS}
								value={teamSource}
								onChange={(e) => set({ team_source: e.target.value as ADTeamSource })}
								data-testid="ad-team-source"
							>
								{TEAM_SOURCES.map((o) => (
									<option key={o.value} value={o.value}>
										{o.label}
									</option>
								))}
							</select>
							<p className="text-muted-foreground text-[11px]">{TEAM_SOURCES.find((o) => o.value === teamSource)?.hint}</p>
						</div>
						{teamSource !== "department" && (
							<div className="space-y-1">
								<Label>Only AD groups starting with</Label>
								<Input
									placeholder="e.g. Raksha-"
									value={config.team_group_prefix || ""}
									onChange={(e) => set({ team_group_prefix: e.target.value })}
								/>
								<p className="text-muted-foreground text-[11px]">Leave empty to use any non-system group.</p>
							</div>
						)}
					</div>

					<div className="space-y-1">
						<Label>Default team (users without an AD team)</Label>
						<select
							className={SELECT_CLASS}
							value={config.default_team_id || ""}
							onChange={(e) => set({ default_team_id: e.target.value })}
							data-testid="ad-default-team"
						>
							<option value="">None (use the SCIM default team, if any)</option>
							{teams.map((t) => (
								<option key={t.id} value={t.id}>
									{t.name}
								</option>
							))}
						</select>
					</div>
				</CardContent>
			</Card>

			<Card>
				<CardHeader>
					<CardTitle className="text-base">Defaults for new users &amp; teams</CardTitle>
					<CardDescription>
						Connect what the sync creates to the rest of the platform. These apply to users and teams created from now on.
					</CardDescription>
				</CardHeader>
				<CardContent className="space-y-4">
					<div className="grid grid-cols-1 gap-4 md:grid-cols-2">
						<div className="space-y-1">
							<Label>Default role</Label>
							<select
								className={SELECT_CLASS}
								value={config.default_role || "user"}
								onChange={(e) => set({ default_role: e.target.value })}
							>
								{(roles.length ? roles : ["user"]).map((r) => (
									<option key={r} value={r}>
										{r}
									</option>
								))}
							</select>
						</div>
						<div className="space-y-1">
							<Label>Virtual key for new teams</Label>
							<select
								className={SELECT_CLASS}
								value={config.default_virtual_key_id || ""}
								onChange={(e) => set({ default_virtual_key_id: e.target.value })}
								data-testid="ad-default-vk"
							>
								<option value="">None</option>
								{virtualKeys.map((vk) => (
									<option key={vk.id} value={vk.id}>
										{vk.name}
									</option>
								))}
							</select>
							<p className="text-muted-foreground text-[11px]">Linked to every AD team so members can use the models behind it.</p>
						</div>
						<div className="space-y-1">
							<Label>Business unit for new teams</Label>
							<select
								className={SELECT_CLASS}
								value={config.default_business_unit_id || ""}
								onChange={(e) => set({ default_business_unit_id: e.target.value })}
							>
								<option value="">None</option>
								{businessUnits.map((b) => (
									<option key={b.id} value={b.id}>
										{b.name}
									</option>
								))}
							</select>
						</div>
						<div className="space-y-1">
							<Label>Customer for new teams</Label>
							<select
								className={SELECT_CLASS}
								value={config.default_customer_id || ""}
								onChange={(e) => set({ default_customer_id: e.target.value })}
							>
								<option value="">None</option>
								{customers.map((c) => (
									<option key={c.id} value={c.id}>
										{c.name}
									</option>
								))}
							</select>
						</div>
					</div>

					<div className="grid grid-cols-1 gap-4 md:grid-cols-2">
						<div className="space-y-1">
							<Label>Monthly budget per new user (USD)</Label>
							<Input
								type="number"
								min={0}
								step="0.01"
								placeholder="0 = no budget"
								value={config.default_budget ? String(config.default_budget) : ""}
								onChange={(e) => set({ default_budget: Math.max(0, Number(e.target.value) || 0) })}
							/>
						</div>
						<div className="space-y-1">
							<Label>Requests per minute per new user</Label>
							<Input
								type="number"
								min={0}
								step="1"
								placeholder="0 = no limit"
								value={config.default_rate_limit ? String(config.default_rate_limit) : ""}
								onChange={(e) => set({ default_rate_limit: Math.max(0, Math.floor(Number(e.target.value) || 0)) })}
							/>
						</div>
					</div>

					<div className="space-y-1">
						<Label>Sidebar sections for new users</Label>
						<Input
							className="font-mono text-xs"
							placeholder="e.g. prompt-repository,observability (empty = role default)"
							value={config.default_allowed_sections || ""}
							onChange={(e) => set({ default_allowed_sections: e.target.value })}
						/>
						<p className="text-muted-foreground text-[11px]">Comma-separated section keys, as in Users → Allowed sections.</p>
					</div>
				</CardContent>
			</Card>

			<Card>
				<CardHeader>
					<CardTitle className="text-base">Role mapping</CardTitle>
					<CardDescription>
						Give a role to members of an AD group. First matching row wins. Nobody becomes an administrator unless you map a group to it
						here.
					</CardDescription>
				</CardHeader>
				<CardContent className="space-y-3">
					{mappings.length === 0 && <p className="text-muted-foreground text-xs">No mappings: everyone gets the default role.</p>}
					{mappings.map((m, i) => (
						<div key={i} className="flex items-center gap-2">
							<Input
								placeholder="AD group name (e.g. Raksha-Analysts)"
								value={m.group}
								onChange={(e) => setMappings(mappings.map((x, j) => (j === i ? { ...x, group: e.target.value } : x)))}
							/>
							<select
								className={`${SELECT_CLASS} max-w-[180px]`}
								value={m.role}
								onChange={(e) => setMappings(mappings.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)))}
							>
								{!roles.includes(m.role) && m.role && <option value={m.role}>{m.role}</option>}
								{roles.map((r) => (
									<option key={r} value={r}>
										{r}
									</option>
								))}
							</select>
							<Button
								type="button"
								variant="ghost"
								size="icon"
								aria-label="Remove mapping"
								onClick={() => setMappings(mappings.filter((_, j) => j !== i))}
							>
								<Trash2 className="h-4 w-4" />
							</Button>
						</div>
					))}
					<Button
						type="button"
						variant="outline"
						size="sm"
						onClick={() => setMappings([...mappings, { group: "", role: roles.includes("user") ? "user" : roles[0] || "user" }])}
					>
						<Plus className="h-4 w-4" />
						Add mapping
					</Button>
				</CardContent>
			</Card>
		</>
	);
}
