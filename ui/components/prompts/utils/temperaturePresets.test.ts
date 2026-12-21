import { describe, expect, it } from "vitest";
import { applyTemperaturePreset, supportsTemperature, temperaturePresets } from "./temperaturePresets";

describe("temperature presets", () => {
	it("keeps the configured default for Auto", () => {
		const params = { temperature: 0.45, max_tokens: 100 };
		expect(applyTemperaturePreset(params, "auto", "gpt-4o")).toBe(params);
		expect(temperaturePresets).toEqual(["auto", "low", "medium", "high"]);
	});

	it.each([["low", 0.2], ["medium", 0.7], ["high", 1]] as const)("applies %s", (preset, temperature) => {
		expect(applyTemperaturePreset({ max_tokens: 100 }, preset, "gpt-4o")).toEqual({ max_tokens: 100, temperature });
	});

	it("leaves unsupported reasoning models unchanged", () => {
		const params = { temperature: 0.7 };
		expect(supportsTemperature("openai/o3-mini")).toBe(false);
		expect(applyTemperaturePreset(params, "high", "o3-mini")).toBe(params);
	});
});
