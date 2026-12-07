import { PROOF_STATS } from "../landingData";

export function ProofStrip() {
	return (
		<section className="border-y border-[#e8eef6] bg-[#f8fafc]">
			<div className="mx-auto grid max-w-[1200px] grid-cols-2 gap-6 px-5 py-10 sm:px-6 md:grid-cols-4 md:gap-4 lg:px-10 lg:py-12">
				{PROOF_STATS.map((item) => (
					<div key={item.label} className="text-center md:text-left">
						<div className="yp-display text-[1.85rem] font-semibold tracking-tight text-[#0a1628] sm:text-[2.15rem]">
							{item.value}
						</div>
						<div className="mt-1.5 text-[11px] font-medium tracking-[0.12em] text-slate-400 uppercase sm:text-[12px]">
							{item.label}
						</div>
					</div>
				))}
			</div>
		</section>
	);
}
