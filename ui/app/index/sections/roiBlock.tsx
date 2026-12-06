import { Link } from "@tanstack/react-router";
import { ArrowRight } from "lucide-react";
import { ROI_POINTS } from "../landingData";

export function RoiBlock() {
	return (
		<section className="border-b border-[#e4ebf5] bg-[#eef3fb] px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Outcomes</p>
						<h2 className="mt-2 text-2xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[1.85rem]">
							Measurable ROI for security and platform teams
						</h2>
						<p className="mt-2 text-sm leading-relaxed text-slate-600">
							Typical results after Browser Guard fleet rollout and gateway caching are enabled.
						</p>
					</div>
					<Link to="/book-demo" className="inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] hover:text-[#2457d6]">
						Request a ROI walkthrough <ArrowRight className="h-3.5 w-3.5" />
					</Link>
				</div>
				<div className="mt-8 grid gap-4 md:grid-cols-3">
					{ROI_POINTS.map((item) => (
						<article key={item.label} className="yp-card-lift rounded-2xl border border-[#d5deed] bg-white p-6 shadow-sm">
							<div className="yp-display font-mono text-3xl font-semibold tracking-tight text-[#0b1b3a]">{item.value}</div>
							<div className="mt-2 text-sm font-semibold text-[#0b1b3a]">{item.label}</div>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{item.detail}</p>
						</article>
					))}
				</div>
			</div>
		</section>
	);
}
