import { describe, expect, it } from "vitest";
import { withoutResponseTokenLimit } from "./responseTokenLimits";

describe("playground response token limits", () => {
	it("removes saved output limits while keeping other parameters", () => {
		const params = { max_tokens: 2048, max_completion_tokens: 4096, max_output_tokens: 1024, temperature: 0.7, stream: true };
		expect(withoutResponseTokenLimit(params)).toEqual({ temperature: 0.7, stream: true });
		expect(params.max_tokens).toBe(2048);
	});

	it("leaves parameters without output limits unchanged", () => {
		expect(withoutResponseTokenLimit({ temperature: 0.2 })).toEqual({ temperature: 0.2 });
	});
});
