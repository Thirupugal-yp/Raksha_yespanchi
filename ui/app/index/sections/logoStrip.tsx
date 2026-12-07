import { TRUST_LOGOS } from "../landingData";

export function LogoStrip() {
	return (
		<section className="border-b border-[#e4ebf4] bg-white px-5 py-7 sm:px-6 lg:px-10">
			<div className="mx-auto flex max-w-[1440px] flex-col items-center gap-4 sm:flex-row sm:justify-between">
				<p className="shrink-0 text-[10px] font-semibold tracking-[0.18em] text-slate-400 uppercase">
					Security & platform teams
				</p>
				<div className="flex flex-wrap items-center justify-center gap-x-9 gap-y-2 sm:justify-end">
					{TRUST_LOGOS.map((name) => (
						<span key={name} className="yp-display text-[13px] font-semibold tracking-tight text-[#c5cedc]">
							{name}
						</span>
					))}
				</div>
			</div>
		</section>
	);
}
