import { PROOF_STATS } from "../landingData";

export function ProofStrip() {
	return (
		<section className="relative z-10 border-b border-[#d7e0ee] bg-white">
			<div className="mx-auto grid max-w-[1440px] grid-cols-2 gap-6 px-5 py-7 sm:px-6 md:grid-cols-4 md:gap-0 md:divide-x md:divide-[#d7e0ee] md:py-8 lg:px-10">
				{PROOF_STATS.map((item) => (
					<div key={item.label} className="text-center md:px-4">
						<div className="yp-display font-mono text-2xl font-semibold tracking-tight text-[#0b1b3a] sm:text-[1.85rem]">
							{item.value}
						</div>
						<div className="mt-1 text-[10px] font-medium tracking-wide text-slate-500 uppercase sm:text-[11px]">
							{item.label}
						</div>
					</div>
				))}
			</div>
		</section>
	);
}
