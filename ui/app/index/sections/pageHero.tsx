import { Link } from "@tanstack/react-router";
import { ArrowRight } from "lucide-react";
import { useLanding } from "../landingShell";

export type HeroWave =
	| "products"
	| "pricing"
	| "models"
	| "capabilities"
	| "developers"
	| "faq"
	| "security"
	| "default";

type WaveLine = {
	d: string;
	base: string;
	beam: string;
	baseW: number;
	beamW: number;
	beamClass: string;
};

const WAVE_SETS: Record<HeroWave, WaveLine[]> = {
	products: [
		{
			d: "M-40 280 C 180 120, 320 360, 520 220 S 820 80, 980 240 S 1280 380, 1520 180",
			base: "rgba(212,175,55,0.22)",
			beam: "rgba(212,175,55,0.55)",
			baseW: 1.25,
			beamW: 1.75,
			beamClass: "yp-wave-beam",
		},
		{
			d: "M-20 320 C 200 160, 360 400, 560 260 S 860 100, 1040 280 S 1320 400, 1500 220",
			base: "rgba(148,163,184,0.18)",
			beam: "rgba(148,163,184,0.45)",
			baseW: 1,
			beamW: 1.5,
			beamClass: "yp-wave-beam yp-wave-beam-2",
		},
		{
			d: "M40 180 C 260 40, 420 300, 640 160 S 920 40, 1100 200 S 1360 340, 1480 120",
			base: "rgba(212,175,55,0.12)",
			beam: "rgba(212,175,55,0.28)",
			baseW: 1,
			beamW: 1.5,
			beamClass: "yp-wave-beam yp-wave-beam-3",
		},
	],
	pricing: [
		{
			d: "M-60 80 C 200 300, 400 40, 640 260 S 960 380, 1180 140 S 1400 60, 1560 280",
			base: "rgba(148,163,184,0.16)",
			beam: "rgba(148,163,184,0.5)",
			baseW: 1.1,
			beamW: 1.6,
			beamClass: "yp-wave-beam yp-wave-beam-2",
		},
		{
			d: "M-30 200 C 220 40, 480 340, 720 160 S 1040 60, 1260 300 S 1480 360, 1580 120",
			base: "rgba(212,175,55,0.18)",
			beam: "rgba(212,175,55,0.5)",
			baseW: 1.2,
			beamW: 1.7,
			beamClass: "yp-wave-beam",
		},
		{
			d: "M20 360 C 260 200, 520 400, 780 220 S 1100 80, 1340 260 S 1500 400, 1600 180",
			base: "rgba(148,163,184,0.12)",
			beam: "rgba(148,163,184,0.4)",
			baseW: 1,
			beamW: 1.5,
			beamClass: "yp-wave-beam yp-wave-beam-4",
		},
	],
	models: [
		{
			d: "M-50 140 C 160 300, 340 60, 560 240 S 860 360, 1080 120 S 1320 40, 1540 220",
			base: "rgba(148,163,184,0.14)",
			beam: "rgba(212,175,55,0.45)",
			baseW: 1,
			beamW: 1.8,
			beamClass: "yp-wave-beam yp-wave-beam-fast",
		},
		{
			d: "M-20 260 C 200 80, 420 380, 680 200 S 980 40, 1200 280 S 1420 380, 1560 160",
			base: "rgba(212,175,55,0.14)",
			beam: "rgba(212,175,55,0.55)",
			baseW: 1.1,
			beamW: 1.6,
			beamClass: "yp-wave-beam yp-wave-beam-3",
		},
		{
			d: "M60 340 C 280 180, 500 400, 760 260 S 1060 100, 1280 300 S 1480 420, 1600 200",
			base: "rgba(148,163,184,0.14)",
			beam: "rgba(148,163,184,0.38)",
			baseW: 1,
			beamW: 1.5,
			beamClass: "yp-wave-beam yp-wave-beam-2",
		},
		{
			d: "M100 100 C 320 240, 540 20, 800 180 S 1100 320, 1340 80 S 1500 40, 1620 200",
			base: "rgba(212,175,55,0.1)",
			beam: "rgba(212,175,55,0.28)",
			baseW: 0.9,
			beamW: 1.4,
			beamClass: "yp-wave-beam yp-wave-beam-4",
		},
	],
	capabilities: [
		{
			d: "M-80 210 C 240 210, 360 60, 600 210 S 900 360, 1140 210 S 1380 60, 1600 210",
			base: "rgba(212,175,55,0.16)",
			beam: "rgba(212,175,55,0.5)",
			baseW: 1.3,
			beamW: 1.8,
			beamClass: "yp-wave-beam yp-wave-beam-slow",
		},
		{
			d: "M-60 300 C 260 300, 400 140, 660 300 S 980 460, 1220 300 S 1460 140, 1620 300",
			base: "rgba(148,163,184,0.14)",
			beam: "rgba(148,163,184,0.4)",
			baseW: 1,
			beamW: 1.5,
			beamClass: "yp-wave-beam yp-wave-beam-2",
		},
	],
	developers: [
		{
			d: "M-40 120 L 180 280 C 300 360, 420 80, 560 200 S 780 340, 940 140 S 1180 40, 1360 260 L 1560 180",
			base: "rgba(148,163,184,0.14)",
			beam: "rgba(212,175,55,0.42)",
			baseW: 1.1,
			beamW: 1.7,
			beamClass: "yp-wave-beam yp-wave-beam-fast",
		},
		{
			d: "M-20 300 L 200 140 C 340 40, 500 320, 680 180 S 920 60, 1120 280 S 1340 380, 1540 160",
			base: "rgba(212,175,55,0.14)",
			beam: "rgba(212,175,55,0.5)",
			baseW: 1,
			beamW: 1.5,
			beamClass: "yp-wave-beam",
		},
		{
			d: "M80 360 C 260 200, 440 400, 640 240 S 920 80, 1140 300 S 1380 400, 1580 200",
			base: "rgba(148,163,184,0.12)",
			beam: "rgba(148,163,184,0.4)",
			baseW: 0.9,
			beamW: 1.4,
			beamClass: "yp-wave-beam yp-wave-beam-3",
		},
	],
	faq: [
		{
			d: "M-50 240 C 220 100, 420 340, 700 200 S 1040 80, 1280 260 S 1480 340, 1560 180",
			base: "rgba(212,175,55,0.14)",
			beam: "rgba(212,175,55,0.45)",
			baseW: 1.2,
			beamW: 1.6,
			beamClass: "yp-wave-beam yp-wave-beam-slow",
		},
		{
			d: "M0 320 C 280 200, 520 380, 820 260 S 1160 140, 1400 300 S 1540 360, 1620 220",
			base: "rgba(148,163,184,0.12)",
			beam: "rgba(148,163,184,0.35)",
			baseW: 1,
			beamW: 1.4,
			beamClass: "yp-wave-beam yp-wave-beam-2",
		},
	],
	security: [
		{
			d: "M-40 200 C 160 80, 280 320, 480 160 S 760 40, 960 240 S 1200 380, 1440 160 S 1560 80, 1620 200",
			base: "rgba(212,175,55,0.18)",
			beam: "rgba(212,175,55,0.55)",
			baseW: 1.25,
			beamW: 1.75,
			beamClass: "yp-wave-beam",
		},
		{
			d: "M-20 340 C 200 220, 360 420, 580 280 S 880 120, 1100 320 S 1340 400, 1560 240",
			base: "rgba(148,163,184,0.12)",
			beam: "rgba(148,163,184,0.42)",
			baseW: 1,
			beamW: 1.55,
			beamClass: "yp-wave-beam yp-wave-beam-4",
		},
		{
			d: "M60 100 C 280 240, 460 20, 700 160 S 1000 300, 1240 100 S 1460 40, 1600 180",
			base: "rgba(148,163,184,0.12)",
			beam: "rgba(148,163,184,0.4)",
			baseW: 1,
			beamW: 1.45,
			beamClass: "yp-wave-beam yp-wave-beam-2",
		},
	],
	default: [
		{
			d: "M-40 280 C 180 120, 320 360, 520 220 S 820 80, 980 240 S 1280 380, 1520 180",
			base: "rgba(212,175,55,0.22)",
			beam: "rgba(212,175,55,0.55)",
			baseW: 1.25,
			beamW: 1.75,
			beamClass: "yp-wave-beam",
		},
		{
			d: "M-20 320 C 200 160, 360 400, 560 260 S 860 100, 1040 280 S 1320 400, 1500 220",
			base: "rgba(148,163,184,0.18)",
			beam: "rgba(148,163,184,0.45)",
			baseW: 1,
			beamW: 1.5,
			beamClass: "yp-wave-beam yp-wave-beam-2",
		},
	],
};

export function PageHero({
	eyebrow,
	title,
	subtitle,
	showCta = true,
	flush = false,
	wave = "default",
}: {
	eyebrow: string;
	title: string;
	subtitle: string;
	showCta?: boolean;
	flush?: boolean;
	wave?: HeroWave;
}) {
	const { openDemo, productName } = useLanding();
	const lines = WAVE_SETS[wave] ?? WAVE_SETS.default;

	return (
		<section
			className={`yp-page-hero relative overflow-hidden border-b border-white/10 bg-[#070f1f] text-white ${
				flush ? "" : "-mt-16 pt-16"
			}`}
		>
			<div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden>
				<div className="absolute inset-0 bg-[radial-gradient(ellipse_70%_55%_at_75%_15%,rgba(148,163,184,0.12),transparent_60%)]" />
				<div className="absolute inset-0 bg-[radial-gradient(ellipse_40%_35%_at_10%_90%,rgba(212,175,55,0.1),transparent_55%)]" />
				<svg
					className="absolute inset-0 h-full w-full"
					viewBox="0 0 1440 420"
					fill="none"
					xmlns="http://www.w3.org/2000/svg"
					preserveAspectRatio="xMidYMid slice"
				>
					{lines.map((line, i) => (
						<path
							key={`b-${wave}-${i}`}
							className="yp-wave-base"
							d={line.d}
							stroke={line.base}
							strokeWidth={line.baseW}
						/>
					))}
					{lines.map((line, i) => (
						<path
							key={`m-${wave}-${i}`}
							className={line.beamClass}
							d={line.d}
							stroke={line.beam}
							strokeWidth={line.beamW}
						/>
					))}
				</svg>
			</div>
			<div className="relative mx-auto max-w-[1440px] px-5 py-10 sm:px-6 lg:px-10 lg:py-12">
				<p className="yp-rise yp-display text-sm font-semibold tracking-[0.08em] text-[#d4af37]">{productName}</p>
				<p className="yp-rise mt-3 text-[11px] font-semibold tracking-[0.18em] text-white/50 uppercase">{eyebrow}</p>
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
