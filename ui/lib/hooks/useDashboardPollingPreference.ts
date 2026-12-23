"use client";

import { useCallback, useEffect, useState } from "react";

export const DASHBOARD_POLLING_STORAGE_KEY = "gateway.dashboard.polling";
export const DASHBOARD_POLLING_INTERVAL_MS = 5000;

/** Reads the persisted Live polling preference from localStorage (defaults to `true`). */
export function readStoredPollingPreference(storage: Pick<Storage, "getItem"> | undefined = globalThis.localStorage): boolean {
	try {
		const stored = storage?.getItem(DASHBOARD_POLLING_STORAGE_KEY);
		if (stored === "false") return false;
		if (stored === "true") return true;
	} catch {
		// localStorage unavailable (e.g. SSR, privacy mode) — keep default.
	}
	return true;
}

/** Persists the Live polling preference to localStorage. */
export function writeStoredPollingPreference(
	enabled: boolean,
	storage: Pick<Storage, "setItem"> | undefined = globalThis.localStorage,
): void {
	try {
		storage?.setItem(DASHBOARD_POLLING_STORAGE_KEY, String(enabled));
	} catch {
		// localStorage unavailable — preference won't persist.
	}
}

/**
 * Resolves the effective polling flag and interval from URL query state,
 * hydrated localStorage preference, and hydration status.
 */
export function resolveDashboardPollingState(
	urlPolling: boolean | null,
	storedPolling: boolean,
	isHydrated: boolean,
): { polling: boolean; pollingInterval: number } {
	const polling = urlPolling ?? storedPolling;
	const canPoll = urlPolling !== null || isHydrated;
	return {
		polling,
		pollingInterval: canPoll && polling ? DASHBOARD_POLLING_INTERVAL_MS : 0,
	};
}

/**
 * Hook that persists the Dashboard Live polling preference in localStorage.
 *
 * Returns `[polling, setPolling, isHydrated]`. Defaults to `true` for
 * first-time users. Reads localStorage in a mount effect to avoid SSR/client
 * hydration mismatches.
 */
export function useDashboardPollingPreference(): [boolean, (enabled: boolean) => void, boolean] {
	const [polling, setPollingState] = useState<boolean>(true);
	const [isHydrated, setIsHydrated] = useState<boolean>(false);

	useEffect(() => {
		setPollingState(readStoredPollingPreference());
		setIsHydrated(true);
	}, []);

	const setPolling = useCallback((enabled: boolean) => {
		setPollingState(enabled);
		writeStoredPollingPreference(enabled);
	}, []);

	return [polling, setPolling, isHydrated];
}
