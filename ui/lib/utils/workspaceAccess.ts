import {
	getDefaultPathForSections,
	hasAnyWorkspaceSection,
	isPathAllowedForUser,
	parseAdminAllowedSections,
} from "@/lib/constants/workspaceSections";
import { DEFAULT_POST_LOGIN_PATH, normalizeLoginGoto } from "@/lib/utils/loginGoto";
import { getApiBaseUrl } from "@/lib/utils/port";

export interface SessionAuth {
	is_auth_enabled: boolean;
	has_valid_token: boolean;
	role?: string;
	allowed_sections?: string;
	must_change_password?: boolean;
}

let cachedAuth: { data: SessionAuth | null; timestamp: number } | null = null;
let pendingAuthPromise: Promise<SessionAuth | null> | null = null;
const AUTH_CACHE_TTL_MS = 30_000; // 30 seconds

export function invalidateSessionAuthCache() {
	cachedAuth = null;
	pendingAuthPromise = null;
}

export async function fetchSessionAuth(forceRefresh = false): Promise<SessionAuth | null> {
	const now = Date.now();
	if (!forceRefresh && cachedAuth && now - cachedAuth.timestamp < AUTH_CACHE_TTL_MS) {
		return cachedAuth.data;
	}
	if (!forceRefresh && pendingAuthPromise) {
		return pendingAuthPromise;
	}

	pendingAuthPromise = (async () => {
		try {
			const controller = new AbortController();
			const timeoutId = setTimeout(() => controller.abort(), 3000);
			const res = await fetch(`${getApiBaseUrl()}/session/is-auth-enabled`, {
				credentials: "include",
				signal: controller.signal,
			});
			clearTimeout(timeoutId);
			if (res.ok) {
				const data = await res.json();
				cachedAuth = { data, timestamp: Date.now() };
				return data;
			}
		} catch {
			// Clear cached auth on transient/network error so stale role or session
			// state is never trusted beyond TTL.
		} finally {
			pendingAuthPromise = null;
		}
		cachedAuth = null;
		return null;
	})();

	return pendingAuthPromise;
}

export const USER_ROLE_HOME_PATH = "/workspace/prompt-repo";

const PUBLIC_WORKSPACE_PATHS = [
	"/workspace/mcp-sessions/auth",
	"/workspace/mcp-sessions/auth-success",
	"/workspace/mcp-sessions/auth-failed",
	"/workspace/oauth",
];

/** Workspace pages reachable without a session or section grant (OAuth / MCP auth callbacks). */
export function isPublicWorkspacePath(pathname: string): boolean {
	return PUBLIC_WORKSPACE_PATHS.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

/**
 * Section grants that apply to this session, or null for "no section filter".
 * Admins (and sessions without a role, e.g. auth disabled) are unrestricted.
 * Built-in "user" sees granted Workspace Access sections (plus Prompt Repository);
 * with no grants they only get Prompt Repository. sub_admin / custom roles use
 * their allowed_sections only.
 */
export function getScopedWorkspaceSections(
	auth: Pick<SessionAuth, "role" | "allowed_sections"> | null | undefined,
): Set<string> | null {
	if (!auth || !auth.role) {
		return null;
	}
	if (auth.role === "admin" || auth.role === "sub_admin") {
		// Empty allowed_sections is unrestricted only for the super-admin. A
		// sub-admin must receive explicit workspace sections.
		const parsed = parseAdminAllowedSections(auth.allowed_sections);
		if (auth.role === "admin" && parsed.size === 0) {
			return null;
		}
		return parsed;
	}
	if (auth.role === "user") {
		const parsed = parseAdminAllowedSections(auth.allowed_sections);
		if (parsed.size > 0) {
			parsed.add("prompt-repository");
			return parsed;
		}
		return new Set(["prompt-repository"]);
	}
	return parseAdminAllowedSections(auth.allowed_sections);
}

/** True for a scoped session whose grants unlock no workspace page at all. */
export function hasNoWorkspaceSections(auth: Pick<SessionAuth, "role" | "allowed_sections"> | null | undefined): boolean {
	const limited = getScopedWorkspaceSections(auth);
	return !!limited && !hasAnyWorkspaceSection(limited);
}

export function getDefaultWorkspacePath(auth: SessionAuth | null | undefined): string {
	const limited = getScopedWorkspaceSections(auth);
	const role = (auth?.role || "").trim().toLowerCase();
	if (role === "user") {
		return USER_ROLE_HOME_PATH;
	}
	if (limited && hasAnyWorkspaceSection(limited)) {
		return getDefaultPathForSections(limited);
	}
	return "/workspace/dashboard";
}

export function resolvePostLoginPath(
	auth: Pick<SessionAuth, "role" | "allowed_sections"> | null | undefined,
	goto?: string | null,
): string {
	const safeGoto = normalizeLoginGoto(goto);
	const defaultPath = auth?.role ? getDefaultWorkspacePath(auth as SessionAuth) : DEFAULT_POST_LOGIN_PATH;
	const role = (auth?.role || "").trim().toLowerCase();

	if (role === "user") {
		if (!safeGoto || safeGoto === "/workspace" || safeGoto === "/workspace/" || safeGoto === "/workspace/dashboard") {
			return USER_ROLE_HOME_PATH;
		}
	}

	if (!safeGoto || safeGoto === "/workspace" || safeGoto === "/workspace/") {
		return defaultPath;
	}

	const limited = getScopedWorkspaceSections(auth);
	if (limited) {
		return hasAnyWorkspaceSection(limited) && isPathAllowedForUser(safeGoto, limited) ? safeGoto : defaultPath;
	}

	return safeGoto;
}

/** Non-null when the current workspace path must be replaced for this session. */
export function getWorkspaceAccessRedirect(
	auth: SessionAuth | null | undefined,
	pathname: string,
): string | null {
	if (isPublicWorkspacePath(pathname)) {
		return null;
	}
	let target: string | null = null;

	const limited = getScopedWorkspaceSections(auth);
	const role = (auth?.role || "").trim().toLowerCase();

	if (role === "user") {
		if (pathname === "/workspace" || pathname === "/workspace/") {
			return USER_ROLE_HOME_PATH;
		}
		if (limited && !isPathAllowedForUser(pathname, limited)) {
			return USER_ROLE_HOME_PATH;
		}
	} else if (limited) {
		if (!isPathAllowedForUser(pathname, limited)) {
			target = getDefaultWorkspacePath(auth);
		} else if (pathname === "/workspace" || pathname === "/workspace/") {
			target = getDefaultWorkspacePath(auth);
		}
	} else if (hasNoWorkspaceSections(auth)) {
		// The workspace layout renders a "No sections assigned" panel instead.
		return null;
	} else if (pathname === "/workspace" || pathname === "/workspace/") {
		target = getDefaultWorkspacePath(auth);
	}

	// Grants with no recognised keys resolve to a fallback path that may itself be
	// disallowed; redirecting to the current path would loop forever.
	if (target && target.split("?")[0] === pathname) {
		return null;
	}
	return target;
}
