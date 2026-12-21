import type { ModelParams } from "@/lib/types/prompts";

export const temperaturePresets = ["auto", "low", "medium", "high"] as const;
export type TemperaturePreset = (typeof temperaturePresets)[number];

export const temperatureValues: Record<Exclude<TemperaturePreset, "auto">, number> = {
	low: 0.2,
	medium: 0.7,
	high: 1,
};

// These models reject the temperature parameter in chat completions.
export function supportsTemperature(model: string): boolean {
	return !/(^|\/)(o1|o3|o4)(-|$)/i.test(model);
}

export function applyTemperaturePreset(params: ModelParams, preset: TemperaturePreset, model: string): ModelParams {
	if (preset === "auto" || !supportsTemperature(model)) return params;
	return { ...params, temperature: temperatureValues[preset] };
}
