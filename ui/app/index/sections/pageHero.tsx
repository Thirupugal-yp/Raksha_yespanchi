import { Link } from "@tanstack/react-router";
import { ArrowRight } from "lucide-react";
import { useLanding } from "../landingShell";

export function PageHero({
	eyebrow,
	title,
	subtitle,
	showCta = true,
	flush = false,
}: {
	eyebrow: string;
	title: string;
	subtitle: string;
	showCta?: boolean;
	/** Parent already owns -mt-16 / pt-16 for viewport folds */
	flush?: boolean;
}) {
	const { openDemo, productName } = useLanding();

	return (
		<section
			className={`yp-page-hero relative overflow-hidden border-b border-white/10 bg-[#070f1f] text-white ${
				flush ? "" : "-mt-16 pt-16"
			}`}
		>
			<div className="pointer-events-none absolute inset-0 overflow-hidden">
				<div className="absolute inset-0 bg-[radial-gradient(ellipse_70%_60%_at_70%_20%,rgba(47,107,255,0.28),transparent_58%)]" />
				<div className="absolute inset-0 bg-[radial-gradient(ellipse_40%_35%_at_10%_90%,rgba(212,175,55,0.08),transparent_55%)]" />
				<div
					className="absolute inset-0 opacity-[0.04]"
					style={{
						backgroundImage:
							"linear-gradient(rgba(255,255,255,0.6) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.6) 1px, transparent 1px)",
						backgroundSize: "48px 48px",
						maskImage: "radial-gradient(ellipse 80% 70% at 60% 30%, #000 10%, transparent 70%)",
					}}
				/>
				{/* Curved flowing lines inside the blue field */}
				<svg
					className="absolute inset-0 h-full w-full"
					viewBox="0 0 1440 420"
					fill="none"
					xmlns="http://www.w3.org/2000/svg"
					preserveAspectRatio="xMidYMid slice"
					aria-hidden
				>
					{/* Soft static curves */}
					<path className="yp-wave-base" d="M-40 280 C 180 120, 320 360, 520 220 S 820 80, 980 240 S 1280 380, 1520 180" stroke="rgba(47,107,255,0.35)" strokeWidth="1.25" />
					<path className="yp-wave-base" d="M-20 320 C 200 160, 360 400, 560 260 S 860 100, 1040 280 S 1320 400, 1500 220" stroke="rgba(156,188,255,0.22)" strokeWidth="1" />
					<path className="yp-wave-base" d="M40 180 C 260 40, 420 300, 640 160 S 920 40, 1100 200 S 1360 340, 1480 120" stroke="rgba(47,107,255,0.18)" strokeWidth="1" />
					<path className="yp-wave-base" d="M100 360 C 300 220, 480 420, 700 300 S 980 180, 1180 320 S 1400 420, 1560 260" stroke="rgba(212,175,55,0.14)" strokeWidth="1" />
					{/* Bright streak traveling along the same curves */}
					<path className="yp-wave-beam" d="M-40 280 C 180 120, 320 360, 520 220 S 820 80, 980 240 S 1280 380, 1520 180" stroke="rgba(120,170,255,0.95)" strokeWidth="2" />
					<path className="yp-wave-beam yp-wave-beam-2" d="M-20 320 C 200 160, 360 400, 560 260 S 860 100, 1040 280 S 1320 400, 1500 220" stroke="rgba(180,205,255,0.85)" strokeWidth="1.75" />
					<path className="yp-wave-beam yp-wave-beam-3" d="M40 180 C 260 40, 420 300, 640 160 S 920 40, 1100 200 S 1360 340, 1480 120" stroke="rgba(212,175,55,0.55)" strokeWidth="1.5" />
					<path className="yp-wave-beam yp-wave-beam-4" d="M100 360 C 300 220, 480 420, 700 300 S 980 180, 1180 320 S 1400 420, 1560 260" stroke="rgba(100,155,255,0.75)" strokeWidth="1.75" />
				</svg>
			</div>
			<div className="relative mx-auto max-w-[1440px] px-5 py-10 sm:px-6 lg:px-10 lg:py-12">
				<p className="yp-rise yp-display text-sm font-semibold tracking-[0.08em] text-[#d4af37]">{productName}</p>
				<p className="yp-rise mt-3 text-[11px] font-semibold tracking-[0.18em] text-[#9cbcff] uppercase">{eyebrow}</p>
				<h1 className="yp-rise-2 mt-3 max-w-3xl text-[1.85rem] font-semibold tracking-[-0.035em] text-white sm:text-[2.35rem] lg:text-[2.6rem]">
					{title}
				</h1>
				<p className="yp-rise-3 mt-3 max-w-2xl text-sm leading-relaxed text-white/60 sm:text-[15px]">{subtitle}</p>
				{showCta ? (
					<div className="yp-rise-3 mt-6 flex flex-wrap gap-2.5">
						<button type="button" onClick={openDemo} className="yp-btn yp-btn-primary yp-btn-shine">
							Schedule Demo
							<ArrowRight className="h-4 w-4" />
						</button>
						<Link to="/book-demo" className="yp-btn yp-btn-ghost">
							Full demo form
						</Link>
					</div>
				) : null}
			</div>
		</section>
	);
}
