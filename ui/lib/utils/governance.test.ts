import { describe, expect, it } from "vitest";
import type { Team, VirtualKey } from "@/lib/types/governance";
import {
	describeTeamVirtualKey,
	groupTeamsByCustomer,
	mapBusinessUnitIdsByTeam,
	teamsForCustomer,
	virtualKeysForCustomer,
	virtualKeysForTeam,
	type BusinessUnitRelation,
} from "./governance";

const makeVK = (overrides: Partial<VirtualKey>): VirtualKey => ({
	id: "vk-1",
	name: "Default VK",
	value: "sk-1",
	is_active: true,
	created_at: "2026-01-01T00:00:00Z",
	updated_at: "2026-01-01T00:00:00Z",
	...overrides,
});

describe("governance helpers", () => {
	it("includes business-unit inherited virtual keys in virtualKeysForTeam and describeTeamVirtualKey", () => {
		const units: BusinessUnitRelation[] = [
			{ id: "bu-eng", name: "Engineering", customer_id: "cust-1", team_ids: ["team-core"] },
		];
		const team: Team = { id: "team-core", name: "Core", customer_id: "cust-1" };
		const byTeam = mapBusinessUnitIdsByTeam(units);

		const vks: VirtualKey[] = [
			makeVK({ id: "vk-team", name: "Team Key", team_ids: ["team-core"] }),
			makeVK({ id: "vk-bu", name: "BU Key", business_unit_ids: ["bu-eng"] }),
			makeVK({ id: "vk-cust", name: "Customer Key", customer_ids: ["cust-1"] }),
			makeVK({ id: "vk-other", name: "Other BU Key", business_unit_ids: ["bu-other"] }),
		];

		const matched = virtualKeysForTeam(vks, team, byTeam.get(team.id));
		expect(matched.map((m) => [m.vk.id, describeTeamVirtualKey(m)])).toEqual([
			["vk-team", "Team Key"],
			["vk-bu", "BU Key (from business unit)"],
			["vk-cust", "Customer Key (from customer)"],
		]);
	});

	it("groups standalone BU teams under their customer and exposes BU keys in virtualKeysForCustomer", () => {
		const teams: Team[] = [
			{ id: "team-direct", name: "Direct Team", customer_id: "cust-1" },
			{ id: "team-bu-standalone", name: "Platform Team" },
		];
		const units: BusinessUnitRelation[] = [
			{ id: "bu-1", name: "Platform BU", customer_id: "cust-1", team_ids: ["team-bu-standalone"] },
		];

		const grouped = groupTeamsByCustomer(teams, units);
		expect(grouped.get("cust-1")?.map((t) => t.id)).toEqual(["team-direct", "team-bu-standalone"]);
		expect(teamsForCustomer(teams, "cust-1", units).map((t) => t.id)).toEqual(["team-direct", "team-bu-standalone"]);

		const vks: VirtualKey[] = [
			makeVK({ id: "vk-cust", name: "Org Key", customer_ids: ["cust-1"] }),
			makeVK({ id: "vk-team-bu", name: "Platform Key", team_ids: ["team-bu-standalone"] }),
			makeVK({ id: "vk-bu", name: "BU Shared Key", business_unit_ids: ["bu-1"] }),
		];

		const customerTeams = teamsForCustomer(teams, "cust-1", units);
		const customerVKs = virtualKeysForCustomer(vks, "cust-1", customerTeams, units);
		expect(customerVKs).toEqual([
			{ vk: vks[0], scope: "customer", teamNames: [] },
			{ vk: vks[1], scope: "team", teamNames: ["Platform Team"] },
			{ vk: vks[2], scope: "team", teamNames: ["Platform Team"] },
		]);
	});
});
