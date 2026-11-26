import { describe, expect, it, vi } from "vitest";
import { executePrompt, type ExecutionCallbacks, type ExecutionConfig } from "./executor";
import { Message } from "@/lib/message";

describe("Prompt Repository Streaming Lifecycle & Stop Button Reset", () => {
	function createMockSSEStream(chunks: string[]): ReadableStream<Uint8Array> {
		const encoder = new TextEncoder();
		return new ReadableStream({
			start(controller) {
				for (const chunk of chunks) {
					controller.enqueue(encoder.encode(chunk));
				}
				controller.close();
			},
		});
	}

	it("calls onFinally and resets isStreaming when SSE stream finishes successfully", async () => {
		const chunks = [
			'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n',
			'data: {"choices":[{"delta":{"content":" world! Here is your answer."}}]}\n\n',
			"data: [DONE]\n\n",
		];
		const mockStream = createMockSSEStream(chunks);

		const mockResponse = new Response(mockStream, {
			status: 200,
			headers: { "Content-Type": "text/event-stream" },
		});

		const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(mockResponse);

		let isStreaming = true;
		const streamChunks: string[] = [];
		let completedContent = "";
		let finallyCalled = false;

		const callbacks: ExecutionCallbacks = {
			onStreamingStart: vi.fn(),
			onStreamChunk: vi.fn((content) => {
				streamChunks.push(content);
			}),
			onComplete: vi.fn((content) => {
				completedContent = content;
				isStreaming = false; // reset state
			}),
			onToolCallComplete: vi.fn(),
			onEmptyResponse: vi.fn(),
			onError: vi.fn(),
			onFinally: vi.fn(() => {
				isStreaming = false; // guaranteed reset
				finallyCalled = true;
			}),
		};

		const config: ExecutionConfig = {
			provider: "openai",
			model: "gpt-4o",
			apiKeyId: "test-key",
			modelParams: {},
		};

		await executePrompt([Message.request("Hello")], undefined, config, callbacks);

		expect(callbacks.onStreamingStart).toHaveBeenCalled();
		expect(callbacks.onStreamChunk).toHaveBeenCalledTimes(2);
		expect(completedContent).toBe("Hello world! Here is your answer.");
		expect(callbacks.onComplete).toHaveBeenCalledWith("Hello world! Here is your answer.", undefined);
		expect(callbacks.onFinally).toHaveBeenCalled();
		expect(finallyCalled).toBe(true);
		expect(isStreaming).toBe(false); // Stop button replaced with Run button!

		fetchSpy.mockRestore();
	});

	it("calls onFinally and resets isStreaming on non-streaming JSON response", async () => {
		const mockResponse = new Response(
			JSON.stringify({
				choices: [{ message: { content: "Here is your non-streamed answer." } }],
				usage: { total_tokens: 42 },
			}),
			{
				status: 200,
				headers: { "Content-Type": "application/json" },
			}
		);

		const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(mockResponse);

		let isStreaming = true;
		let finallyCalled = false;

		const callbacks: ExecutionCallbacks = {
			onStreamingStart: vi.fn(),
			onStreamChunk: vi.fn(),
			onComplete: vi.fn(() => {
				isStreaming = false;
			}),
			onToolCallComplete: vi.fn(),
			onEmptyResponse: vi.fn(),
			onError: vi.fn(),
			onFinally: vi.fn(() => {
				isStreaming = false;
				finallyCalled = true;
			}),
		};

		const config: ExecutionConfig = {
			provider: "anthropic",
			model: "claude-3-5-sonnet-20241022",
			apiKeyId: "test-key",
			modelParams: { stream: false },
		};

		await executePrompt([Message.request("Test non-stream")], undefined, config, callbacks);

		expect(callbacks.onComplete).toHaveBeenCalled();
		expect(callbacks.onFinally).toHaveBeenCalled();
		expect(finallyCalled).toBe(true);
		expect(isStreaming).toBe(false);

		fetchSpy.mockRestore();
	});

	it("calls onFinally and resets isStreaming when an error occurs during generation", async () => {
		const mockResponse = new Response(
			JSON.stringify({
				error: { message: "Model overloaded or rate limit exceeded" },
			}),
			{
				status: 429,
				headers: { "Content-Type": "application/json" },
			}
		);

		const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(mockResponse);

		let isStreaming = true;
		let finallyCalled = false;

		const callbacks: ExecutionCallbacks = {
			onStreamingStart: vi.fn(),
			onStreamChunk: vi.fn(),
			onComplete: vi.fn(),
			onToolCallComplete: vi.fn(),
			onEmptyResponse: vi.fn(),
			onError: vi.fn(() => {
				isStreaming = false;
			}),
			onFinally: vi.fn(() => {
				isStreaming = false;
				finallyCalled = true;
			}),
		};

		const config: ExecutionConfig = {
			provider: "openai",
			model: "gpt-4o",
			apiKeyId: "test-key",
			modelParams: {},
		};

		await executePrompt([Message.request("Error test")], undefined, config, callbacks);

		expect(callbacks.onError).toHaveBeenCalled();
		expect(callbacks.onFinally).toHaveBeenCalled();
		expect(finallyCalled).toBe(true);
		expect(isStreaming).toBe(false);

		fetchSpy.mockRestore();
	});

	it("calls onFinally and resets isStreaming when user aborts streaming using Stop button", async () => {
		const abortController = new AbortController();

		const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((_url, init) => {
			const signal = init?.signal;
			const abortError = new Error("The operation was aborted");
			abortError.name = "AbortError";
			if (signal?.aborted) {
				return Promise.reject(abortError);
			}
			return new Promise((_resolve, reject) => {
				signal?.addEventListener("abort", () => {
					reject(abortError);
				});
			});
		});

		let isStreaming = true;
		let finallyCalled = false;

		const callbacks: ExecutionCallbacks = {
			onStreamingStart: vi.fn(),
			onStreamChunk: vi.fn(),
			onComplete: vi.fn(),
			onToolCallComplete: vi.fn(),
			onEmptyResponse: vi.fn(),
			onError: vi.fn(),
			onFinally: vi.fn(() => {
				isStreaming = false;
				finallyCalled = true;
			}),
		};

		const config: ExecutionConfig = {
			provider: "openai",
			model: "gpt-4o",
			apiKeyId: "test-key",
			modelParams: {},
		};

		const promptPromise = executePrompt([Message.request("Abort test")], undefined, config, callbacks, abortController.signal);
		abortController.abort();
		await promptPromise;

		expect(callbacks.onFinally).toHaveBeenCalled();
		expect(finallyCalled).toBe(true);
		expect(isStreaming).toBe(false);

		fetchSpy.mockRestore();
	});

	it("calls onFinally and resets isStreaming when tool calls are returned", async () => {
		const mockResponse = new Response(
			JSON.stringify({
				choices: [
					{
						message: {
							content: "Calling tool",
							tool_calls: [
								{
									id: "call_123",
									type: "function",
									function: { name: "get_weather", arguments: '{"location":"Tokyo"}' },
								},
							],
						},
					},
				],
			}),
			{
				status: 200,
				headers: { "Content-Type": "application/json" },
			}
		);

		const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(mockResponse);

		let isStreaming = true;
		let finallyCalled = false;

		const callbacks: ExecutionCallbacks = {
			onStreamingStart: vi.fn(),
			onStreamChunk: vi.fn(),
			onComplete: vi.fn(),
			onToolCallComplete: vi.fn(() => {
				isStreaming = false;
			}),
			onEmptyResponse: vi.fn(),
			onError: vi.fn(),
			onFinally: vi.fn(() => {
				isStreaming = false;
				finallyCalled = true;
			}),
		};

		const config: ExecutionConfig = {
			provider: "openai",
			model: "gpt-4o",
			apiKeyId: "test-key",
			modelParams: { stream: false },
		};

		await executePrompt([Message.request("Weather in Tokyo")], undefined, config, callbacks);

		expect(callbacks.onToolCallComplete).toHaveBeenCalled();
		expect(callbacks.onFinally).toHaveBeenCalled();
		expect(finallyCalled).toBe(true);
		expect(isStreaming).toBe(false);

		fetchSpy.mockRestore();
	});
});
