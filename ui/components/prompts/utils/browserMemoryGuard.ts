/**
 * Browser V8 Heap Limit & Memory Guard utilities.
 * Protects Chrome/Edge tabs from crashing (Aw, Snap! / Out of Memory)
 * when parsing massive files (500MB Excel, million-row CSVs, huge archives).
 */

export interface MemoryStats {
	supported: boolean;
	usedMB: number;
	totalMB: number;
	limitMB: number;
	usageRatio: number;
	isHighPressure: boolean;
}

export const MEMORY_BUDGETS = {
	/** Safe row cap for standard spreadsheets to avoid generating millions of cell AST nodes */
	MAX_SPREADSHEET_ROWS_DEFAULT: 5000,
	/** Safe row cap for large spreadsheets (>15MB) */
	MAX_SPREADSHEET_ROWS_LARGE: 2500,
	/** Safe row cap for huge spreadsheets (>40MB) */
	MAX_SPREADSHEET_ROWS_HUGE: 1000,
	/** Files at or above this size (e.g. 8 MB) stream via ReadableStream to avoid allocating full in-memory buffers */
	STREAMING_TEXT_THRESHOLD_BYTES: 8 * 1024 * 1024,
	/** Maximum inner files unpacked from a single zip/archive to prevent heap exhaustion */
	MAX_SAFE_ARCHIVE_ENTRIES: 500,
	/** Maximum total uncompressed bytes allowed per archive */
	MAX_SAFE_ARCHIVE_TOTAL_BYTES: 250 * 1024 * 1024,
	/** Threshold to classify spreadsheet as large (15 MB) */
	LARGE_SPREADSHEET_BYTES: 15 * 1024 * 1024,
	/** Threshold to classify spreadsheet as huge (40 MB) */
	HUGE_SPREADSHEET_BYTES: 40 * 1024 * 1024,
	/** High memory pressure threshold ratio (80% of V8 heap limit) */
	HIGH_PRESSURE_RATIO: 0.8,
};

/**
 * Yields control to the browser event loop so V8 Garbage Collection can run
 * and microtasks/DOM paints can occur without freezing the browser UI.
 */
export async function yieldToMainThread(delayMs = 0): Promise<void> {
	return new Promise((resolve) => {
		if (delayMs > 0) {
			setTimeout(resolve, delayMs);
		} else if (typeof window !== "undefined" && typeof requestAnimationFrame === "function") {
			requestAnimationFrame(() => setTimeout(resolve, 0));
		} else {
			setTimeout(resolve, 0);
		}
	});
}

/**
 * Reads browser memory usage from performance.memory (available in Chromium-based browsers: Chrome, Edge, Brave, Opera).
 */
export function getMemoryStats(): MemoryStats {
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	const perf: any =
		typeof window !== "undefined" && window.performance
			? window.performance
			: typeof performance !== "undefined"
			? performance
			: undefined;

	if (!perf || !perf.memory || !perf.memory.jsHeapSizeLimit) {
		return {
			supported: false,
			usedMB: 0,
			totalMB: 0,
			limitMB: 0,
			usageRatio: 0,
			isHighPressure: false,
		};
	}

	const used = Number(perf.memory.usedJSHeapSize) || 0;
	const total = Number(perf.memory.totalJSHeapSize) || 0;
	const limit = Number(perf.memory.jsHeapSizeLimit) || 1;
	const ratio = used / limit;

	return {
		supported: true,
		usedMB: Math.round(used / (1024 * 1024)),
		totalMB: Math.round(total / (1024 * 1024)),
		limitMB: Math.round(limit / (1024 * 1024)),
		usageRatio: ratio,
		isHighPressure: ratio >= MEMORY_BUDGETS.HIGH_PRESSURE_RATIO,
	};
}

/**
 * Returns true if V8 heap usage is dangerously close to the browser limit (>80%).
 */
export function isMemoryPressureHigh(): boolean {
	const stats = getMemoryStats();
	return stats.supported && stats.isHighPressure;
}

/**
 * If heap pressure is high, automatically yields to allow V8 GC to reclaim memory.
 * Returns true if pressure was relieved.
 */
export async function guardMemoryPressure(): Promise<boolean> {
	if (!isMemoryPressureHigh()) return true;
	// Memory pressure is high: yield to event loop to give GC a chance
	await yieldToMainThread(60);
	return !isMemoryPressureHigh();
}
