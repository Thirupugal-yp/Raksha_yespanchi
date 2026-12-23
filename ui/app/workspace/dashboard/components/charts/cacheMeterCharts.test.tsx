import { TooltipProvider } from "@/components/ui/tooltip";
import type { LogStats, TokenHistogramResponse } from "@/lib/types/logs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ChartCard } from "./chartCard";
import ExternalCacheTokenMeterChart from "./externalCacheTokenMeterChart";
import { getGaugeGeometry } from "./gaugeUtils";
import LocalCacheTokenMeterChart from "./localCacheTokenMeterChart";

describe("Cache Hit Rate Meter Charts (TC_011)", () => {
	it("computes gauge geometry that fits within compact laptop and desktop heights", () => {
		for (const [width, height] of [
			[280, 84],
			[340, 120],
			[420, 160],
		]) {
			const geom = getGaugeGeometry(width, height);
			expect(geom).not.toBeNull();
			expect(geom!.outerRadius).toBeGreaterThan(0);
			expect(geom!.innerRadius).toBeLessThan(geom!.outerRadius);
			expect(geom!.cy).toBeLessThanOrEqual(height);
			expect(geom!.cy - geom!.outerRadius).toBeGreaterThanOrEqual(0);
		}
	});

	it("renders ExternalCacheTokenMeterChart percentage and legend without clipping classes for non-zero token data", () => {
		const data: TokenHistogramResponse = {
			bucket_size_seconds: 3600,
			buckets: [
				{
					timestamp: "2026-12-15T00:00:00Z",
					prompt_tokens: 1000,
					completion_tokens: 200,
					cached_read_tokens: 250,
					total_tokens: 1200,
				},
			],
		};

		const html = renderToStaticMarkup(
			<TooltipProvider>
				<ChartCard title="External Cache Hit Rate" testId="chart-cache-external">
					<ExternalCacheTokenMeterChart data={data} />
				</ChartCard>
			</TooltipProvider>,
		);

		expect(html).toContain("25.0%");
		expect(html).toContain("of input tokens cached by provider");
		expect(html).toContain("Cached: 250");
		expect(html).toContain("Input: 1K");
		expect(html).not.toContain("pt-8");
		expect(html).not.toContain("overflow-hidden");
		expect(html).not.toContain("grid-rows-[104px_auto]");
		expect(html).toContain("gap-2");
		expect(html).toContain("min-h-0 grow");
	});

	it("renders 'No data available' instead of 0.0% when ExternalCacheTokenMeterChart has zero prompt tokens", () => {
		const zeroData: TokenHistogramResponse = {
			bucket_size_seconds: 3600,
			buckets: [
				{
					timestamp: "2026-12-15T00:00:00Z",
					prompt_tokens: 0,
					completion_tokens: 0,
					cached_read_tokens: 0,
					total_tokens: 0,
				},
			],
		};

		const htmlZero = renderToStaticMarkup(
			<TooltipProvider>
				<ExternalCacheTokenMeterChart data={zeroData} />
			</TooltipProvider>,
		);
		expect(htmlZero).toContain("No data available");
		expect(htmlZero).not.toContain("0.0%");

		const htmlNull = renderToStaticMarkup(
			<TooltipProvider>
				<ExternalCacheTokenMeterChart data={null} />
			</TooltipProvider>,
		);
		expect(htmlNull).toContain("No data available");
		expect(htmlNull).not.toContain("0.0%");
	});

	it("renders LocalCacheTokenMeterChart percentage and legend without clipping classes for non-zero request data", () => {
		const stats: LogStats = {
			total_requests: 10,
			user_facing_total_requests: 10,
			success_rate: 100,
			user_facing_success_rate: 100,
			average_latency: 120,
			total_tokens: 5000,
			total_cost: 0.05,
			direct_cache_hits: 3,
			semantic_cache_hits: 2,
			cache_hit_rate_total_requests: 10,
		};

		const html = renderToStaticMarkup(
			<ChartCard title="Local Cache Hit Rate" testId="chart-cache-local">
				<LocalCacheTokenMeterChart data={stats} />
			</ChartCard>,
		);

		expect(html).toContain("50.0%");
		expect(html).toContain("of requests served from local cache");
		expect(html).toContain("Direct: 3");
		expect(html).toContain("Semantic: 2");
		expect(html).not.toContain("pt-8");
		expect(html).not.toContain("overflow-hidden");
		expect(html).not.toContain("h-[104px]");
		expect(html).not.toContain("grid-rows-[104px_auto]");
	});

	it("renders 'No data available' instead of 0.0% when LocalCacheTokenMeterChart has zero requests", () => {
		const zeroStats: LogStats = {
			total_requests: 0,
			user_facing_total_requests: 0,
			success_rate: 0,
			user_facing_success_rate: 0,
			average_latency: 0,
			total_tokens: 0,
			total_cost: 0,
			direct_cache_hits: 0,
			semantic_cache_hits: 0,
			cache_hit_rate_total_requests: 0,
		};

		const htmlZero = renderToStaticMarkup(<LocalCacheTokenMeterChart data={zeroStats} />);
		expect(htmlZero).toContain("No data available");
		expect(htmlZero).not.toContain("0.0%");

		const htmlNull = renderToStaticMarkup(<LocalCacheTokenMeterChart data={null} />);
		expect(htmlNull).toContain("No data available");
		expect(htmlNull).not.toContain("0.0%");
	});
});
