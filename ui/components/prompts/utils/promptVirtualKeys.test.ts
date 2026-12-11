import { afterEach, describe, expect, it, vi } from "vitest";
import { executePrompt } from "./executor";
import { isVkSelection, toPromptVirtualKey, vkIdHeader } from "./promptVirtualKeys";
import { Message } from "@/lib/message";

describe("promptVirtualKeys", () => {
	it("treats only real ids as a selection", () => {
		expect(isVkSelection("vk-123")).toBe(true);
		expect(isVkSelection("__auto__")).toBe(false);
		expect(isVkSelection("__none__")).toBe(false);
		expect(isVkSelection("")).toBe(false);
		// a legacy raw secret must never be reused as a selection
		expect(isVkSelection("sk-uf-abc123")).toBe(false);
	});

	it("sends only the id header", () => {
		expect(vkIdHeader("vk-1")).toEqual({ "x-uf-vk-id": "vk-1" });
		expect(vkIdHeader("sk-uf-secret")).toEqual({});
		expect(vkIdHeader(undefined)).toEqual({});
	});

	it("adapts the assignable payload without any secret", () => {
		const vk = toPromptVirtualKey({
			id: "vk-1",
			name: "Team key",
			source: "team",
			providers: [{ provider: "openai", allowed_models: ["gpt-4o"] }],
			mcp: [{ client_name: "docs", tools: ["search"] }],
			budgets: [{ max_limit: 10, current_usage: 2, reset_duration: "1M", exhausted: false }],
		});
		expect(vk.value).toBe("");
		expect(vk.provider_configs?.[0].allowed_models).toEqual(["gpt-4o"]);
		expect(vk.mcp_configs?.[0].mcp_client?.name).toBe("docs");
		expect(JSON.stringify(vk)).not.toContain("sk-uf-");
	});
});

describe("executePrompt headers", () => {
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("binds the key by id and never sends Authorization or a direct key id", async () => {
		const seen: Array<Record<string, string>> = [];
		vi.stubGlobal(
			"fetch",
			vi.fn(async (_url: string, init?: { headers?: Record<string, string> }) => {
				seen.push(init?.headers ?? {});
				return new Response(JSON.stringify({ choices: [{ message: { content: "ok" } }] }), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}),
		);
		await executePrompt(
			[],
			Message.request("hello"),
			{ provider: "openai", model: "gpt-4o", modelParams: { stream: false }, virtualKeyId: "vk-1" },
			{
				onStreamingStart: () => {},
				onStreamChunk: () => {},
				onComplete: () => {},
				onToolCallComplete: () => {},
				onEmptyResponse: () => {},
				onError: () => {},
				onFinally: () => {},
			},
		);
		const chat = seen.find((h) => h["x-uf-vk-id"]);
		expect(chat?.["x-uf-vk-id"]).toBe("vk-1");
		for (const headers of seen) {
			expect(headers["Authorization"]).toBeUndefined();
			expect(headers["x-uf-api-key-id"]).toBeUndefined();
		}
	});
});
