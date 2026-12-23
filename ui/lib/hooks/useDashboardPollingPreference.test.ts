import { describe, expect, it } from "vitest";
import {
	DASHBOARD_POLLING_INTERVAL_MS,
	DASHBOARD_POLLING_STORAGE_KEY,
	readStoredPollingPreference,
	resolveDashboardPollingState,
	writeStoredPollingPreference,
} from "./useDashboardPollingPreference";

function createMemoryStorage(initial: Record<string, string> = {}) {
	const store = new Map<string, string>(Object.entries(initial));
	return {
		getItem: (key: string) => store.get(key) ?? null,
		setItem: (key: string, value: string) => {
			store.set(key, value);
		},
		snapshot: () => Object.fromEntries(store.entries()),
	};
}

describe("useDashboardPollingPreference helpers (TC_005)", () => {
	it("defaults to true for first-time users when nothing is stored", () => {
		const storage = createMemoryStorage();
		expect(readStoredPollingPreference(storage)).toBe(true);
	});

	it("restores false when Live mode was turned OFF and saved", () => {
		const storage = createMemoryStorage();
		writeStoredPollingPreference(false, storage);
		expect(storage.snapshot()[DASHBOARD_POLLING_STORAGE_KEY]).toBe("false");
		expect(readStoredPollingPreference(storage)).toBe(false);
	});

	it("restores true when Live mode was turned ON and saved", () => {
		const storage = createMemoryStorage({ [DASHBOARD_POLLING_STORAGE_KEY]: "false" });
		writeStoredPollingPreference(true, storage);
		expect(storage.snapshot()[DASHBOARD_POLLING_STORAGE_KEY]).toBe("true");
		expect(readStoredPollingPreference(storage)).toBe(true);
	});

	it("falls back to true for invalid stored values or unavailable storage", () => {
		const invalidStorage = createMemoryStorage({ [DASHBOARD_POLLING_STORAGE_KEY]: "unexpected" });
		expect(readStoredPollingPreference(invalidStorage)).toBe(true);

		const throwingStorage = {
			getItem: () => {
				throw new Error("SecurityError");
			},
			setItem: () => {
				throw new Error("SecurityError");
			},
		};
		expect(readStoredPollingPreference(throwingStorage)).toBe(true);
		expect(() => writeStoredPollingPreference(false, throwingStorage)).not.toThrow();
	});

	it("prevents polling before client hydration when URL has no polling param, then respects hydrated preference", () => {
		// Pre-hydration with no URL param: pollingInterval stays 0 to avoid spurious polls when stored is false
		expect(resolveDashboardPollingState(null, true, false)).toEqual({
			polling: true,
			pollingInterval: 0,
		});

		// Hydrated with stored false (e.g. returning from LLM Logs): polling stays OFF and interval is 0
		expect(resolveDashboardPollingState(null, false, true)).toEqual({
			polling: false,
			pollingInterval: 0,
		});

		// Hydrated with stored true (first-time user or Live ON): polling is ON at 5s
		expect(resolveDashboardPollingState(null, true, true)).toEqual({
			polling: true,
			pollingInterval: DASHBOARD_POLLING_INTERVAL_MS,
		});
	});

	it("preserves explicit URL query parameter overrides", () => {
		expect(resolveDashboardPollingState(false, true, true)).toEqual({
			polling: false,
			pollingInterval: 0,
		});
		expect(resolveDashboardPollingState(true, false, true)).toEqual({
			polling: true,
			pollingInterval: DASHBOARD_POLLING_INTERVAL_MS,
		});
	});
});
