import { afterEach, describe, expect, it } from "vitest";
import {
	getMemoryStats,
	guardMemoryPressure,
	isMemoryPressureHigh,
	yieldToMainThread,
} from "./browserMemoryGuard";

describe("browserMemoryGuard", () => {
	const originalPerformance = globalThis.performance;
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	const originalWindowPerf = typeof window !== "undefined" ? (window as any).performance : undefined;

	afterEach(() => {
		globalThis.performance = originalPerformance;
		if (typeof window !== "undefined") {
			// eslint-disable-next-line @typescript-eslint/no-explicit-any
			(window as any).performance = originalWindowPerf;
		}
	});

	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	function mockPerformance(mem?: any) {
		// eslint-disable-next-line @typescript-eslint/no-explicit-any
		const p: any = { memory: mem };
		globalThis.performance = p;
		if (typeof window !== "undefined") {
			// eslint-disable-next-line @typescript-eslint/no-explicit-any
			(window as any).performance = p;
		}
	}

	it("returns safe stats when performance.memory is unavailable", () => {
		mockPerformance(undefined);
		const stats = getMemoryStats();
		expect(stats.supported).toBe(false);
		expect(stats.isHighPressure).toBe(false);
		expect(isMemoryPressureHigh()).toBe(false);
	});

	it("detects high memory pressure when V8 heap usage exceeds 80%", () => {
		mockPerformance({
			usedJSHeapSize: 1700 * 1024 * 1024, // 1.7 GB
			totalJSHeapSize: 1800 * 1024 * 1024,
			jsHeapSizeLimit: 2000 * 1024 * 1024, // 2.0 GB (85% usage)
		});

		const stats = getMemoryStats();
		expect(stats.supported).toBe(true);
		expect(stats.usedMB).toBe(1700);
		expect(stats.limitMB).toBe(2000);
		expect(stats.usageRatio).toBeGreaterThan(0.8);
		expect(stats.isHighPressure).toBe(true);
		expect(isMemoryPressureHigh()).toBe(true);
	});

	it("reports low pressure when memory usage is normal", () => {
		mockPerformance({
			usedJSHeapSize: 300 * 1024 * 1024, // 300 MB
			totalJSHeapSize: 500 * 1024 * 1024,
			jsHeapSizeLimit: 2000 * 1024 * 1024, // 15% usage
		});

		const stats = getMemoryStats();
		expect(stats.isHighPressure).toBe(false);
		expect(isMemoryPressureHigh()).toBe(false);
	});

	it("yieldToMainThread pauses execution to allow GC", async () => {
		let completed = false;
		await yieldToMainThread(10).then(() => {
			completed = true;
		});
		expect(completed).toBe(true);
	});

	it("guardMemoryPressure returns true under normal load", async () => {
		mockPerformance({
			usedJSHeapSize: 200 * 1024 * 1024,
			totalJSHeapSize: 400 * 1024 * 1024,
			jsHeapSizeLimit: 2000 * 1024 * 1024,
		});
		const ok = await guardMemoryPressure();
		expect(ok).toBe(true);
	});
});
