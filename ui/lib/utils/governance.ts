/**
 * Parses a duration string (e.g., "1m", "5m", "1h", "1d", "1w", "1M") into human readable format
 */
export function parseResetPeriod(duration: string): string {
	if (!duration) return "Unknown";

	const timeValue = parseInt(duration.slice(0, -1));
	const timeUnit = duration.slice(-1);

	const unitMap: Record<string, { singular: string; plural: string }> = {
		s: { singular: "second", plural: "seconds" },
		m: { singular: "minute", plural: "minutes" },
		h: { singular: "hour", plural: "hours" },
		d: { singular: "day", plural: "days" },
		w: { singular: "week", plural: "weeks" },
		M: { singular: "month", plural: "months" },
		Y: { singular: "year", plural: "years" },
	};

	const unit = unitMap[timeUnit];
	if (!unit) return duration;

	const unitName = timeValue === 1 ? unit.singular : unit.plural;
	return `${timeValue} ${unitName}`;
}

import type { Team, VirtualKey } from "@/lib/types/governance";
import { formatCompactNumber } from "./numbers";

/** Team ids a VK is linked to (multi-team join table plus the legacy single field). */
export function vkTeamIds(vk: VirtualKey): string[] {
	const ids = new Set<string>(vk.team_ids ?? []);
	for (const t of vk.teams ?? []) ids.add(t.id);
	if (vk.team_id) ids.add(vk.team_id);
	return [...ids];
}

/** Customer ids a VK is assigned to directly (multi-customer join table plus the legacy single field). */
export function vkCustomerIds(vk: VirtualKey): string[] {
	const ids = new Set<string>(vk.customer_ids ?? []);
	for (const c of vk.customers ?? []) ids.add(c.id);
	if (vk.customer_id) ids.add(vk.customer_id);
	return [...ids];
}

/** Business unit ids a VK is assigned to directly. */
export function vkBusinessUnitIds(vk: VirtualKey): string[] {
	const ids = new Set<string>(vk.business_unit_ids ?? []);
	for (const bu of vk.business_units ?? []) ids.add(bu.id);
	return [...ids];
}

export interface BusinessUnitRelation {
	id: string;
	name: string;
	customer_id?: string | null;
	team_ids?: string[];
}

/** Group teams by owning customer ID, including standalone teams attached via a customer's business unit. */
export function groupTeamsByCustomer(teams: Team[], businessUnits?: BusinessUnitRelation[]): Map<string, Team[]> {
	const teamById = new Map(teams.map((team) => [team.id, team]));
	const grouped = new Map<string, Team[]>();
	const add = (customerId: string, team: Team) => {
		const list = grouped.get(customerId) || [];
		if (!list.some((item) => item.id === team.id)) list.push(team);
		grouped.set(customerId, list);
	};
	for (const team of teams) {
		if (team.customer_id) add(team.customer_id, team);
	}
	for (const unit of businessUnits || []) {
		if (!unit.customer_id) continue;
		for (const teamId of unit.team_ids || []) {
			const team = teamById.get(teamId);
			if (team) add(unit.customer_id, team);
		}
	}
	return grouped;
}

/** Return all teams belonging to customerId directly or through one of its business units. */
export function teamsForCustomer(teams: Team[], customerId: string, businessUnits?: BusinessUnitRelation[]): Team[] {
	return groupTeamsByCustomer(teams, businessUnits).get(customerId) || [];
}

export type CustomerVirtualKey = {
	vk: VirtualKey;
	/** "customer": every team and user under the customer; "team": only the listed teams/units. */
	scope: "customer" | "team";
	teamNames: string[];
};

/**
 * Keys visible under a customer: keys assigned to the customer itself, plus keys assigned only to
 * some of its teams or business units (reported with those names — they are NOT shared with other teams).
 */
export function virtualKeysForCustomer(
	virtualKeys: VirtualKey[],
	customerId: string,
	customerTeams: Team[],
	customerBusinessUnits?: BusinessUnitRelation[],
): CustomerVirtualKey[] {
	const teamNameById = new Map(customerTeams.map((t) => [t.id, t.name]));
	const buById = new Map((customerBusinessUnits || []).filter((bu) => bu.customer_id === customerId).map((bu) => [bu.id, bu]));
	const result: CustomerVirtualKey[] = [];
	for (const vk of virtualKeys) {
		if (vkCustomerIds(vk).includes(customerId)) {
			result.push({ vk, scope: "customer", teamNames: [] });
			continue;
		}
		const scopeLabels = new Set<string>();
		for (const tid of vkTeamIds(vk)) {
			const name = teamNameById.get(tid);
			if (name) scopeLabels.add(name);
		}
		for (const buId of vkBusinessUnitIds(vk)) {
			const bu = buById.get(buId);
			if (!bu) continue;
			const buTeamNames = (bu.team_ids || []).map((tid) => teamNameById.get(tid)).filter((n): n is string => !!n);
			if (buTeamNames.length > 0) {
				for (const n of buTeamNames) scopeLabels.add(n);
			} else {
				scopeLabels.add(bu.name);
			}
		}
		if (scopeLabels.size > 0) result.push({ vk, scope: "team", teamNames: [...scopeLabels] });
	}
	return result;
}

export type TeamVirtualKey = {
	vk: VirtualKey;
	/** "team": assigned to this team; "business_unit": inherited from a business unit; "customer": inherited from the team's customer. */
	via: "team" | "business_unit" | "customer";
};

/** Build a map from team_id to business_unit_ids containing that team. */
export function mapBusinessUnitIdsByTeam(businessUnits?: BusinessUnitRelation[]): Map<string, string[]> {
	const byTeam = new Map<string, string[]>();
	for (const unit of businessUnits || []) {
		for (const tid of unit.team_ids || []) {
			const list = byTeam.get(tid) || [];
			if (!list.includes(unit.id)) list.push(unit.id);
			byTeam.set(tid, list);
		}
	}
	return byTeam;
}

/** Keys a team's members get: keys linked to the team, plus keys assigned to its business units or customer. */
export function virtualKeysForTeam(
	virtualKeys: VirtualKey[],
	team: Pick<Team, "id" | "customer_id" | "business_unit_id">,
	teamBusinessUnitIds?: string[],
): TeamVirtualKey[] {
	const buIds = new Set<string>(teamBusinessUnitIds ?? []);
	if (team.business_unit_id) buIds.add(team.business_unit_id);
	const result: TeamVirtualKey[] = [];
	for (const vk of virtualKeys) {
		if (vkTeamIds(vk).includes(team.id)) result.push({ vk, via: "team" });
		else if ([...buIds].some((id) => vkBusinessUnitIds(vk).includes(id))) result.push({ vk, via: "business_unit" });
		else if (team.customer_id && vkCustomerIds(vk).includes(team.customer_id)) result.push({ vk, via: "customer" });
	}
	return result;
}

export function describeTeamVirtualKey(entry: TeamVirtualKey): string {
	if (entry.via === "team") return entry.vk.name;
	if (entry.via === "business_unit") return `${entry.vk.name} (from business unit)`;
	return `${entry.vk.name} (from customer)`;
}

export function describeCustomerVirtualKey(entry: CustomerVirtualKey): string {
	return entry.scope === "customer" ? `${entry.vk.name} (all teams)` : `${entry.vk.name} (only: ${entry.teamNames.join(", ")})`;
}

export function formatCurrency(dollars: number | null | undefined) {
	const value = typeof dollars === "number" && Number.isFinite(dollars) ? dollars : 0;
	return `$${value.toFixed(2)}`;
}

const shortDurationLabels: Record<string, string> = {
	"1m": "/min",
	"5m": "/5min",
	"15m": "/15min",
	"30m": "/30min",
	"1h": "/hr",
	"6h": "/6hr",
	"1d": "/day",
	"1w": "/wk",
	"1M": "/mo",
	"1Y": "/yr",
};

/**
 * Formats rate limit into compact display lines.
 * e.g. ["10K tokens/hr", "100 req/hr"]
 */
export function formatRateLimitLines(
	rateLimits:
		| {
				token_max_limit?: number | null;
				token_reset_duration?: string | null;
				request_max_limit?: number | null;
				request_reset_duration?: string | null;
		  }
		| null
		| undefined,
): string[] {
	if (!rateLimits) return [];
	const lines: string[] = [];
	if (rateLimits.token_max_limit != null) {
		const duration = rateLimits.token_reset_duration ?? "";
		const suffix = shortDurationLabels[duration] ?? (duration ? `/${duration}` : "");
		lines.push(`${formatCompactNumber(rateLimits.token_max_limit)} tokens${suffix}`);
	}
	if (rateLimits.request_max_limit != null) {
		const duration = rateLimits.request_reset_duration ?? "";
		const suffix = shortDurationLabels[duration] ?? (duration ? `/${duration}` : "");
		lines.push(`${formatCompactNumber(rateLimits.request_max_limit)} req${suffix}`);
	}
	return lines;
}

/**
 * Calculates usage percentage for rate limits
 */
export function calculateUsagePercentage(current: number, max: number): number {
	if (max === 0) return 0;
	return Math.round((current / max) * 100);
}

/**
 * Gets the appropriate variant for usage percentage badges
 */
export function getUsageVariant(percentage: number): "default" | "secondary" | "destructive" | "outline" {
	if (percentage >= 90) return "destructive";
	if (percentage >= 75) return "secondary";
	return "default";
}