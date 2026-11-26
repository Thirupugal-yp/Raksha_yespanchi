const WORKSPACE_ADMIN_ROLES = new Set(["admin", "sub_admin", "sub-admin", "super_admin", "super-admin"]);

/** True for Prompt Repository members (excludes workspace admin roles). */
export function isPromptMemberRole(role?: string | null): boolean {
	const normalized = (role || "").trim().toLowerCase();
	return Boolean(normalized && !WORKSPACE_ADMIN_ROLES.has(normalized));
}
