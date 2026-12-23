import { describe, expect, it } from "vitest";
import {
	DASHBOARD_CHART_KEYS,
	DASHBOARD_CHART_PREFS_STORAGE_KEY,
	readStoredChartPreferences,
	resolveChartType,
	writeStoredChartPreferences,
} from "./useDashboardChartPreferences";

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

describe("useDashboardChartPreferences helpers (TC_014)", () => {
	it("defaults to 'bar' for first-time users when nothing is stored", () => {
		const storage = createMemoryStorage();
		const prefs = readStoredChartPreferences(storage);
		expect(prefs).toEqual({});
		for (const key of DASHBOARD_CHART_KEYS) {
			expect(resolveChartType(null, prefs[key])).toBe("bar");
		}
	});

	it("persists and restores 'line' and 'bar' selections per chart key across navigation", () => {
		const storage = createMemoryStorage();
		writeStoredChartPreferences({ volume_chart: "line", provider_cost_chart: "line", cost_chart: "bar" }, storage);

		const restored = readStoredChartPreferences(storage);
		expect(restored).toEqual({
			volume_chart: "line",
			provider_cost_chart: "line",
			cost_chart: "bar",
		});

		// When returning to /workspace/dashboard without *_chart query params (urlValue = null):
		expect(resolveChartType(null, restored.volume_chart)).toBe("line");
		expect(resolveChartType(null, restored.provider_cost_chart)).toBe("line");
		expect(resolveChartType(null, restored.cost_chart)).toBe("bar");
		expect(resolveChartType(null, restored.token_chart)).toBe("bar");
	});

	it("preserves explicit URL query parameter overrides over stored preferences", () => {
		expect(resolveChartType("bar", "line")).toBe("bar");
		expect(resolveChartType("line", "bar")).toBe("line");
		expect(resolveChartType("unexpected", "line")).toBe("line");
	});

	it("safely ignores corrupt JSON, unknown keys, invalid values, and unavailable storage", () => {
		const corruptStorage = createMemoryStorage({ [DASHBOARD_CHART_PREFS_STORAGE_KEY]: "{not-json" });
		expect(readStoredChartPreferences(corruptStorage)).toEqual({});

		const invalidValuesStorage = createMemoryStorage({
			[DASHBOARD_CHART_PREFS_STORAGE_KEY]: JSON.stringify({
				volume_chart: "line",
				token_chart: "pie",
				unknown_key: "line",
			}),
		});
		expect(readStoredChartPreferences(invalidValuesStorage)).toEqual({ volume_chart: "line" });

		const throwingStorage = {
			getItem: () => {
				throw new Error("SecurityError");
			},
			setItem: () => {
				throw new Error("SecurityError");
			},
		};
		expect(readStoredChartPreferences(throwingStorage)).toEqual({});
		expect(() => writeStoredChartPreferences({ volume_chart: "line" }, throwingStorage)).not.toThrow();
	});
});
