import { TRUST_LOGOS } from "../landingData";

export function LogoStrip() {
	return (
		<section className="border-b border-[#d5dce8] bg-white px-5 py-5 sm:px-6 lg:px-10">
			<div className="mx-auto flex max-w-[1440px] flex-col items-center gap-3 sm:flex-row sm:justify-between">
				<p className="shrink-0 text-[10px] font-semibold tracking-[0.16em] text-slate-400 uppercase">
					Security & platform teams
				</p>
				<div className="flex flex-wrap items-center justify-center gap-x-7 gap-y-2 sm:justify-end">
					{TRUST_LOGOS.map((name) => (
						<span key={name} className="yp-display text-[13px] font-semibold tracking-tight text-slate-300">
							{name}
						</span>
					))}
				</div>
			</div>
		</section>
	);
}
