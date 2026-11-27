/** Governance assignment scope for Target Domain / Guard Rules / Browser Settings. */

export type BrowserAiScopeType = "common" | "customer" | "business_unit" | "team" | "user";

export interface BrowserAiScopeSelection {
	/** Active left-nav section. */
	scopeType: BrowserAiScopeType;
	/** Selected entity ids inside that section (empty = all of that type, or Common). */
	scopeIds: string[];
	/** Display labels keyed by entity id (for create/save). */
	scopeLabels: Record<string, string>;
}

export const DEFAULT_BROWSER_AI_SCOPE: BrowserAiScopeSelection = {
	scopeType: "common",
	scopeIds: [],
	scopeLabels: {},
};

export function normalizeScopeType(raw?: string | null): BrowserAiScopeType {
	const v = String(raw || "")
		.trim()
		.toLowerCase();
	if (v === "customer" || v === "customers") return "customer";
	if (v === "business_unit" || v === "bu" || v === "business_units" || v === "business-unit") return "business_unit";
	if (v === "team" || v === "teams") return "team";
	if (v === "user" || v === "users") return "user";
	return "common";
}

export function isCommonScope(scopeType?: string | null, scopeId?: string | null): boolean {
	return normalizeScopeType(scopeType) === "common" || !String(scopeId || "").trim();
}

/** Tokens from a sidebar user label like "thru · thru@corp.com". */
function userScopeAliasTokens(selection: BrowserAiScopeSelection, selectedId: string): string[] {
	const label = String(selection.scopeLabels[selectedId] || "");
	const out = new Set<string>();
	const add = (v: string) => {
		const t = String(v || "")
			.trim()
			.toLowerCase();
		if (t) out.add(t);
	};
	add(selectedId);
	for (const part of label.split(/[·|,]/)) {
		add(part);
		// "name · email" / bare email
		if (part.includes("@")) add(part);
	}
	const emailMatch = label.match(/[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}/i);
	if (emailMatch) add(emailMatch[0]);
	return Array.from(out);
}

/** Exact match for the sidebar selection (no Common inheritance). */
export function rowMatchesScope(
	row: { scope_type?: string | null; scope_id?: string | null; scope_label?: string | null },
	selection: BrowserAiScopeSelection,
): boolean {
	const rowType = normalizeScopeType(row.scope_type);
	const rowId = String(row.scope_id || "").trim();
	if (selection.scopeType === "common") {
		return rowType === "common" || !rowId;
	}
	if (rowType !== selection.scopeType) return false;
	if (selection.scopeIds.length === 0) return true;
	if (selection.scopeIds.includes(rowId)) return true;
	// User: sidebar stores UUID; legacy rows may use email/username as scope_id.
	if (selection.scopeType === "user") {
		const rowIdLower = rowId.toLowerCase();
		const rowLabel = String(row.scope_label || "").toLowerCase();
		for (const id of selection.scopeIds) {
			const aliases = userScopeAliasTokens(selection, id);
			if (aliases.includes(rowIdLower)) return true;
			if (aliases.some((a) => a.includes("@") && rowLabel.includes(a))) return true;
		}
	}
	return false;
}

/** True when this row is the shared Common default (inherited). */
export function rowIsInheritedCommon(
	row: { scope_type?: string | null; scope_id?: string | null },
	selection: BrowserAiScopeSelection,
): boolean {
	if (selection.scopeType === "common") return false;
	return isCommonScope(row.scope_type, row.scope_id);
}

/** True when sidebar is on an entity section but no checkbox is selected yet. */
export function scopeNeedsEntityPick(selection: BrowserAiScopeSelection): boolean {
	return selection.scopeType !== "common" && selection.scopeIds.length === 0;
}

/**
 * What to show in the list for the current sidebar scope:
 * - Common view → Common rows only
 * - User/Team/… view → Common defaults + that entity's rows
 *   (entity override wins when the same domain/name exists in both)
 */
export function rowsVisibleInScope<T extends { scope_type?: string | null; scope_id?: string | null }>(
	rows: T[],
	selection: BrowserAiScopeSelection,
	dedupeKey: (row: T) => string,
): T[] {
	if (selection.scopeType === "common") {
		return rows.filter((r) => rowMatchesScope(r, selection));
	}
	if (scopeNeedsEntityPick(selection)) {
		return [];
	}
	const assigned = rows.filter((r) => rowMatchesScope(r, selection));
	const common = rows.filter((r) => isCommonScope(r.scope_type, r.scope_id));
	const assignedKeys = new Set(assigned.map(dedupeKey).filter(Boolean));
	const inherited = common.filter((r) => {
		const k = dedupeKey(r);
		return k && !assignedKeys.has(k);
	});
	return [...assigned, ...inherited];
}

/** Payload fields to stamp on create/update from the current sidebar selection.
 *  Never silently falls back to Common when user/customer/BU/team is active —
 *  caller must require a selected checkbox first.
 */
export function scopePayloadFromSelection(selection: BrowserAiScopeSelection): {
	scope_type: BrowserAiScopeType;
	scope_id: string;
	scope_label: string;
} {
	if (selection.scopeType === "common") {
		return { scope_type: "common", scope_id: "", scope_label: "Common" };
	}
	const id = selection.scopeIds[0] || "";
	return {
		scope_type: selection.scopeType,
		scope_id: id,
		scope_label: (id && selection.scopeLabels[id]) || scopeSectionTitle(selection.scopeType),
	};
}

/** Human line for banners: "User · thru" / "Common (everyone)". */
export function scopeActiveLabel(selection: BrowserAiScopeSelection): string {
	if (selection.scopeType === "common") return "Common (everyone)";
	const id = selection.scopeIds[0];
	if (!id) return `Pick a ${scopeSectionTitle(selection.scopeType).replace(/s$/, "")} on the left`;
	const name = selection.scopeLabels[id] || id;
	const kind =
		selection.scopeType === "business_unit"
			? "BU"
			: selection.scopeType === "customer"
				? "Customer"
				: selection.scopeType === "team"
					? "Team"
					: "User";
	return `${kind} · ${name}`;
}

export function scopeSectionTitle(scopeType: BrowserAiScopeType): string {
	switch (scopeType) {
		case "customer":
			return "Customers";
		case "business_unit":
			return "Business Units";
		case "team":
			return "Teams";
		case "user":
			return "Users";
		default:
			return "Common";
	}
}
