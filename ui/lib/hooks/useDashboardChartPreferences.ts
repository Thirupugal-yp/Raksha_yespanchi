"use client";

import type { ChartType } from "@/app/workspace/dashboard/components/charts/chartTypeToggle";
import { useCallback, useEffect, useState } from "react";

export const DASHBOARD_CHART_PREFS_STORAGE_KEY = "gateway.dashboard.chartTypes";

export const DASHBOARD_CHART_KEYS = [
	"volume_chart",
	"token_chart",
	"cost_chart",
	"model_chart",
	"latency_chart",
	"provider_cost_chart",
	"provider_token_chart",
	"provider_latency_chart",
	"mcp_volume_chart",
	"mcp_cost_chart",
] as const;

export type DashboardChartKey = (typeof DASHBOARD_CHART_KEYS)[number];
export type DashboardChartPreferences = Partial<Record<DashboardChartKey, ChartType>>;

const VALID_CHART_KEY_SET = new Set<string>(DASHBOARD_CHART_KEYS);

function isChartType(value: unknown): value is ChartType {
	return value === "bar" || value === "line";
}

/** Reads persisted chart type preferences from localStorage. */
export function readStoredChartPreferences(
	storage: Pick<Storage, "getItem"> | undefined = globalThis.localStorage,
): DashboardChartPreferences {
	try {
		const raw = storage?.getItem(DASHBOARD_CHART_PREFS_STORAGE_KEY);
		if (!raw) return {};
		const parsed: unknown = JSON.parse(raw);
		if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
		const result: DashboardChartPreferences = {};
		for (const [key, val] of Object.entries(parsed)) {
			if (VALID_CHART_KEY_SET.has(key) && isChartType(val)) {
				result[key as DashboardChartKey] = val;
			}
		}
		return result;
	} catch {
		return {};
	}
}

/** Persists chart type preferences to localStorage. */
export function writeStoredChartPreferences(
	prefs: DashboardChartPreferences,
	storage: Pick<Storage, "setItem"> | undefined = globalThis.localStorage,
): void {
	try {
		storage?.setItem(DASHBOARD_CHART_PREFS_STORAGE_KEY, JSON.stringify(prefs));
	} catch {
		// localStorage unavailable — preference won't persist.
	}
}

/**
 * Resolves the effective chart type from URL query state and persisted localStorage preference.
 * Explicit URL values override stored preferences; otherwise defaults to `"bar"`.
 */
export function resolveChartType(urlValue: string | null | undefined, storedValue?: ChartType): ChartType {
	if (isChartType(urlValue)) return urlValue;
	if (isChartType(storedValue)) return storedValue;
	return "bar";
}

/**
 * Hook that persists Dashboard chart type selections (`bar` | `line`) in localStorage.
 * Reads localStorage in a mount effect to avoid SSR/client hydration mismatches.
 */
export function useDashboardChartPreferences(): [
	DashboardChartPreferences,
	(key: DashboardChartKey, type: ChartType) => void,
] {
	const [prefs, setPrefs] = useState<DashboardChartPreferences>({});

	useEffect(() => {
		setPrefs(readStoredChartPreferences());
	}, []);

	const setChartPreference = useCallback((key: DashboardChartKey, type: ChartType) => {
		setPrefs((prev) => {
			const next: DashboardChartPreferences = { ...prev, [key]: type };
			writeStoredChartPreferences(next);
			return next;
		});
	}, []);

	return [prefs, setChartPreference];
}
