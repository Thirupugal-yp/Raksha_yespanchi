import { describe, expect, it } from "vitest";
import { modelProviderKeySchema } from "./schemas";

describe("modelProviderKeySchema", () => {
	it("rejects empty or whitespace-only key name", () => {
		const res = modelProviderKeySchema.safeParse({
			id: "k1",
			name: "   ",
			weight: 1.0,
			value: { value: "sk-123" },
		});
		expect(res.success).toBe(false);
		if (!res.success) {
			expect(res.error.issues.some((i) => i.path.join(".") === "name")).toBe(true);
		}
	});

	it("requires API key for replicate even when use_deployments_endpoint is enabled", () => {
		const missingKey = modelProviderKeySchema.safeParse({
			id: "rep1",
			name: "rep-no-key",
			weight: 1.0,
			replicate_key_config: { use_deployments_endpoint: true },
		});
		expect(missingKey.success).toBe(false);
		if (!missingKey.success) {
			expect(missingKey.error.issues.some((i) => i.path.join(".") === "value")).toBe(true);
		}

		const withKey = modelProviderKeySchema.safeParse({
			id: "rep2",
			name: "rep-with-key",
			weight: 1.0,
			value: { value: "r8_test" },
			replicate_key_config: { use_deployments_endpoint: true },
		});
		expect(withKey.success).toBe(true);
	});

	it("allows ollama and vllm keys without top-level API key", () => {
		expect(
			modelProviderKeySchema.safeParse({
				id: "ol1",
				name: "local-ollama",
				weight: 1.0,
				ollama_key_config: { url: { value: "http://localhost:11434" } },
			}).success,
		).toBe(true);

		expect(
			modelProviderKeySchema.safeParse({
				id: "v1",
				name: "local-vllm",
				weight: 1.0,
				vllm_key_config: { url: { value: "http://localhost:8000" }, model_name: "llama3" },
			}).success,
		).toBe(true);
	});
});
