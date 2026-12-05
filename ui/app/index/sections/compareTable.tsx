import { Check, Minus } from "lucide-react";
import { Link } from "@tanstack/react-router";
import { COMPARE_ROWS } from "../landingData";

function Cell({ on }: { on: boolean }) {
	return on ? (
		<span className="inline-flex size-7 items-center justify-center rounded-full bg-[#eaf0ff] text-[#2f6bff]">
			<Check className="h-4 w-4" />
		</span>
	) : (
		<span className="inline-flex size-7 items-center justify-center rounded-full bg-slate-100 text-slate-300">
			<Minus className="h-4 w-4" />
		</span>
	);
}

export function CompareTable({ showCta = true }: { showCta?: boolean }) {
	return (
		<section className="border-b border-[#e4ebf5] bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="max-w-2xl">
					<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Compare</p>
					<h2 className="mt-2 text-2xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[1.85rem]">
						Choose Guard, Gateway, or both
					</h2>
					<p className="mt-2 text-sm leading-relaxed text-slate-600">
						Most enterprises deploy both — endpoints for consumer AI, gateway for production model traffic.
					</p>
				</div>

				<div className="mt-8 overflow-x-auto rounded-2xl border border-[#d5deed] bg-white shadow-sm">
					<table className="min-w-[640px] w-full text-left text-sm">
						<thead className="bg-[#f8fafc] text-[11px] font-semibold tracking-wide text-slate-500 uppercase">
							<tr>
								<th className="px-5 py-4 font-semibold">Capability</th>
								<th className="px-4 py-4 text-center font-semibold">Browser Guard</th>
								<th className="px-4 py-4 text-center font-semibold">Gateway</th>
								<th className="px-4 py-4 text-center font-semibold text-[#2f6bff]">Both</th>
							</tr>
						</thead>
						<tbody>
							{COMPARE_ROWS.map((row) => (
								<tr key={row.feature} className="border-t border-[#eef2f8]">
									<td className="px-5 py-3.5 font-medium text-[#0b1b3a]">{row.feature}</td>
									<td className="px-4 py-3.5 text-center">
										<Cell on={row.guard} />
									</td>
									<td className="px-4 py-3.5 text-center">
										<Cell on={row.gateway} />
									</td>
									<td className="px-4 py-3.5 text-center">
										<Cell on={row.both} />
									</td>
								</tr>
							))}
						</tbody>
					</table>
				</div>

				{showCta ? (
					<div className="mt-6 flex flex-wrap gap-3">
						<Link
							to="/products"
							className="inline-flex h-10 items-center rounded-xl border border-[#d5deed] bg-white px-4 text-sm font-semibold text-[#0b1b3a] hover:border-[#2f6bff]/40"
						>
							Explore products
						</Link>
						<Link
							to="/pricing"
							className="inline-flex h-10 items-center rounded-xl bg-[#2f6bff] px-4 text-sm font-semibold text-white hover:bg-[#2457d6]"
						>
							View pricing
						</Link>
					</div>
				) : null}
			</div>
		</section>
	);
}
