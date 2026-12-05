import { TRUST_LOGOS } from "../landingData";

export function LogoStrip() {
	return (
		<section className="border-b border-[#e4ebf5] bg-white px-5 py-8 sm:px-6 lg:px-10">
			<div className="mx-auto max-w-[1440px]">
				<p className="text-center text-[11px] font-semibold tracking-[0.16em] text-slate-400 uppercase">
					Trusted by security and platform teams
				</p>
				<div className="mt-5 flex flex-wrap items-center justify-center gap-x-8 gap-y-3 sm:gap-x-12">
					{TRUST_LOGOS.map((name) => (
						<span key={name} className="yp-display text-sm font-semibold tracking-tight text-slate-300 sm:text-[15px]">
							{name}
						</span>
					))}
				</div>
			</div>
		</section>
	);
}
