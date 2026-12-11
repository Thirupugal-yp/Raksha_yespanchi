import { describe, expect, it } from "vitest";
import { baseURLHasVersionSegment, normalizeOpenAICompatibleBaseURL, prepareProviderBaseURL, resolveProviderBaseURL } from "./strings";

describe("prepareProviderBaseURL", () => {
	it("trims, strips quotes, and adds https when scheme is missing", () => {
		expect(prepareProviderBaseURL("  llm.chutes.ai/v1  ")).toBe("https://llm.chutes.ai/v1");
		expect(prepareProviderBaseURL(`"https://llm.chutes.ai/v1"`)).toBe("https://llm.chutes.ai/v1");
		expect(prepareProviderBaseURL("http://localhost:1234/v1")).toBe("http://localhost:1234/v1");
	});
});

describe("normalizeOpenAICompatibleBaseURL", () => {
	const cases: [string, string][] = [
		["https://llm.chutes.ai", "https://llm.chutes.ai"],
		["https://llm.chutes.ai/", "https://llm.chutes.ai"],
		["https://llm.chutes.ai/v1", "https://llm.chutes.ai"],
		["https://llm.chutes.ai/v1/", "https://llm.chutes.ai"],
		["llm.chutes.ai/v1", "https://llm.chutes.ai"],
		[`"https://llm.chutes.ai/v1"`, "https://llm.chutes.ai"],
		["https://llm.chutes.ai/v1/models", "https://llm.chutes.ai"],
		["https://llm.chutes.ai/v1/chat/completions", "https://llm.chutes.ai"],
		["https://api.openai.com/v1", "https://api.openai.com"],
		["https://api.groq.com/openai/v1", "https://api.groq.com/openai"],
		["https://generativelanguage.googleapis.com/v1beta", "https://generativelanguage.googleapis.com/v1beta"],
		["https://api.deepinfra.com/v1/openai", "https://api.deepinfra.com/v1/openai"],
	];

	it.each(cases)("%s → %s", (input, want) => {
		expect(normalizeOpenAICompatibleBaseURL(input)).toBe(want);
	});
});

describe("resolveProviderBaseURL", () => {
	it("strips /v1 for openai-compat formats", () => {
		expect(resolveProviderBaseURL("https://llm.chutes.ai/v1", "openai")).toBe("https://llm.chutes.ai");
	});

	it("keeps gemini v1beta path", () => {
		expect(resolveProviderBaseURL("https://generativelanguage.googleapis.com/v1beta/", "gemini")).toBe(
			"https://generativelanguage.googleapis.com/v1beta",
		);
	});

	it("appends /v1beta for host-only gemini pastes and strips endpoint / openai mounts", () => {
		const want = "https://generativelanguage.googleapis.com/v1beta";
		expect(resolveProviderBaseURL("generativelanguage.googleapis.com", "gemini")).toBe(want);
		expect(resolveProviderBaseURL("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini")).toBe(want);
		expect(resolveProviderBaseURL("https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent", "gemini")).toBe(
			want,
		);
	});

	it("strips /v1 and /v2 for cohere", () => {
		expect(resolveProviderBaseURL("https://api.cohere.com/v2", "cohere")).toBe("https://api.cohere.com");
		expect(resolveProviderBaseURL("https://api.cohere.com/v2/chat", "cohere")).toBe("https://api.cohere.com");
		expect(resolveProviderBaseURL("https://api.cohere.ai/v1", "cohere")).toBe("https://api.cohere.ai");
	});

	it("keeps bedrock runtime host", () => {
		expect(resolveProviderBaseURL("https://bedrock-runtime.us-east-1.amazonaws.com/", "bedrock")).toBe(
			"https://bedrock-runtime.us-east-1.amazonaws.com",
		);
	});
});

describe("baseURLHasVersionSegment", () => {
	it("detects bases that already carry a version", () => {
		expect(baseURLHasVersionSegment("https://open.bigmodel.cn/api/paas/v4")).toBe(true);
		expect(baseURLHasVersionSegment("https://api.deepinfra.com/v1/openai")).toBe(true);
		expect(baseURLHasVersionSegment("https://openrouter.ai/api")).toBe(false);
		expect(baseURLHasVersionSegment("https://api.openai.com")).toBe(false);
	});
});
