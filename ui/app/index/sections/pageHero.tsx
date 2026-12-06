import { Link } from "@tanstack/react-router";
import { ArrowRight } from "lucide-react";
import { useLanding } from "../landingShell";

export function PageHero({
	eyebrow,
	title,
	subtitle,
	showCta = true,
	compact = false,
}: {
	eyebrow: string;
	title: string;
	subtitle: string;
	showCta?: boolean;
	compact?: boolean;
}) {
	const { openDemo, productName } = useLanding();

	return (
		<section className="yp-page-hero relative -mt-16 overflow-hidden border-b border-white/10 bg-[#070f1f] pt-16 text-white">
			<div className="pointer-events-none absolute inset-0">
				<div className="absolute inset-0 bg-[radial-gradient(ellipse_70%_60%_at_70%_20%,rgba(47,107,255,0.28),transparent_58%)]" />
				<div className="absolute inset-0 bg-[radial-gradient(ellipse_40%_35%_at_10%_90%,rgba(212,175,55,0.08),transparent_55%)]" />
				<div
					className="absolute inset-0 opacity-[0.05]"
					style={{
						backgroundImage:
							"linear-gradient(rgba(255,255,255,0.6) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.6) 1px, transparent 1px)",
						backgroundSize: "48px 48px",
						maskImage: "radial-gradient(ellipse 80% 70% at 60% 30%, #000 10%, transparent 70%)",
					}}
				/>
			</div>
			<div
				className={`relative mx-auto max-w-[1440px] px-5 sm:px-6 lg:px-10 ${
					compact ? "py-7 lg:py-8" : "py-12 lg:py-16"
				}`}
			>
				<p className="yp-rise yp-display text-sm font-semibold tracking-[0.08em] text-[#d4af37]">{productName}</p>
				<p className={`yp-rise text-[11px] font-semibold tracking-[0.18em] text-[#9cbcff] uppercase ${compact ? "mt-2" : "mt-3"}`}>
					{eyebrow}
				</p>
				<h1
					className={`yp-rise-2 max-w-3xl font-semibold tracking-[-0.035em] text-white ${
						compact
							? "mt-2 text-[1.65rem] sm:text-[2rem] lg:text-[2.15rem]"
							: "mt-3 text-[1.85rem] sm:text-[2.35rem] lg:text-[2.6rem]"
					}`}
				>
					{title}
				</h1>
				<p className={`yp-rise-3 max-w-2xl text-sm leading-relaxed text-white/60 sm:text-[15px] ${compact ? "mt-2" : "mt-3"}`}>
					{subtitle}
				</p>
				{showCta ? (
					<div className={`yp-rise-3 flex flex-wrap gap-2.5 ${compact ? "mt-4" : "mt-6"}`}>
						<button
							type="button"
							onClick={openDemo}
							className="yp-btn-shine inline-flex h-10 items-center gap-2 rounded-xl bg-[#2f6bff] px-5 text-sm font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.35)] transition hover:bg-[#2457d6]"
						>
							Schedule Demo
							<ArrowRight className="h-4 w-4" />
						</button>
						<Link
							to="/book-demo"
							className="inline-flex h-10 items-center rounded-xl border border-white/20 bg-white/5 px-4 text-sm font-semibold text-white hover:bg-white/10"
						>
							Full demo form
						</Link>
					</div>
				) : null}
			</div>
		</section>
	);
}
