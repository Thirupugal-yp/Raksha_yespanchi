import { Link } from "@tanstack/react-router";
import { ArrowRight } from "lucide-react";
import { useLanding } from "../landingShell";

export function PageHero({
	eyebrow,
	title,
	subtitle,
	showCta = true,
}: {
	eyebrow: string;
	title: string;
	subtitle: string;
	showCta?: boolean;
}) {
	const { openDemo } = useLanding();

	return (
		<section className="relative overflow-hidden border-b border-[#e4ebf5] bg-white">
			<div className="pointer-events-none absolute inset-0">
				<div className="absolute inset-x-0 top-0 h-[300px] bg-[radial-gradient(ellipse_85%_70%_at_50%_-8%,#c5d8ff_0%,rgba(255,255,255,0)_72%)]" />
				<div className="absolute right-[-6%] top-10 h-48 w-48 rounded-full bg-[#b9d4ff]/25 blur-3xl" />
			</div>
			<div className="relative mx-auto max-w-[1440px] px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<p className="yp-rise text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">{eyebrow}</p>
				<h1 className="yp-rise-2 mt-3 max-w-3xl text-[1.85rem] font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.35rem] lg:text-[2.6rem]">
					{title}
				</h1>
				<p className="yp-rise-3 mt-3 max-w-2xl text-sm leading-relaxed text-slate-600 sm:text-[15px]">{subtitle}</p>
				{showCta ? (
					<div className="yp-rise-3 mt-6 flex flex-wrap gap-2.5">
						<button
							type="button"
							onClick={openDemo}
							className="yp-btn-shine inline-flex h-10 items-center gap-2 rounded-xl bg-[#2f6bff] px-5 text-sm font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.28)] transition hover:bg-[#2457d6]"
						>
							Schedule Demo
							<ArrowRight className="h-4 w-4" />
						</button>
						<Link
							to="/book-demo"
							className="inline-flex h-10 items-center rounded-xl border border-[#d5deed] bg-white px-4 text-sm font-semibold text-[#0b1b3a] hover:border-[#2f6bff]/40"
						>
							Full demo form
						</Link>
					</div>
				) : null}
			</div>
		</section>
	);
}
