import { ArrowRight } from "lucide-react";
import { useNavigate } from "@tanstack/react-router";
import { useLanding } from "../landingShell";

export function HeroSection() {
	const { isLoggedIn, openDemo, productName } = useLanding();
	const navigate = useNavigate();

	return (
		<section className="yp-home-hero relative -mt-16 border-b border-[#e8eef6] bg-white pt-16">
			<div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden>
				<div className="absolute inset-0 bg-[radial-gradient(ellipse_55%_40%_at_50%_20%,rgba(47,107,255,0.08),transparent_60%)]" />
				<div className="absolute top-[20%] left-1/2 w-full max-w-[1200px] -translate-x-1/2 select-none text-center opacity-[0.045]">
					<span className="yp-display text-[clamp(5rem,14vw,11rem)] font-semibold tracking-[-0.04em] text-[#0a1628] uppercase">
						{productName}
					</span>
				</div>
			</div>

			{/* Centered main copy */}
			<div className="relative z-10 mx-auto max-w-[1100px] px-5 pt-16 pb-12 text-center sm:px-6 sm:pt-20 sm:pb-14 lg:pt-24">
				<p className="yp-rise text-[14px] font-semibold tracking-[0.22em] text-[#b8922a] uppercase sm:text-[15px]">
					{productName}
				</p>
				<h1 className="yp-rise-2 mx-auto mt-5 max-w-[18ch] text-[2.85rem] font-semibold tracking-[-0.05em] text-[#0a1628] sm:text-[3.5rem] lg:text-[4.1rem] lg:leading-[1.04]">
					Secure AI.
					<span className="mt-2 block text-[#2f6bff]">Govern every model call.</span>
				</h1>
				<p className="yp-rise-3 mx-auto mt-5 max-w-2xl text-[17px] leading-relaxed text-slate-500 sm:text-[18px]">
					Endpoint DLP for ChatGPT & Claude. OpenAI-compatible gateway for production LLMs. One control plane.
				</p>
				<div className="yp-rise-3 mt-9 flex flex-wrap items-center justify-center gap-3.5">
					<button
						type="button"
						onClick={() => navigate({ to: isLoggedIn ? "/workspace" : "/signup" })}
						className="yp-btn yp-btn-primary yp-btn-shine !h-12 !px-6 !text-[15px]"
					>
						Start Free Trial
						<ArrowRight className="h-4 w-4" />
					</button>
					<button type="button" onClick={openDemo} className="yp-btn yp-btn-secondary !h-12 !px-6 !text-[15px]">
						Book Demo
					</button>
				</div>
			</div>

			{/* Full-bleed main line through the middle */}
			<div className="relative z-10 w-full bg-[#0a1628]">
				{/* Gold accent line across center top */}
				<div className="h-px w-full bg-gradient-to-r from-transparent via-[#d4af37]/70 to-transparent" />
				<div className="mx-auto grid max-w-[1440px] sm:grid-cols-3">
					{[
						{ label: "Browser Guard", value: "12.4k", detail: "Endpoints protected", accent: "bg-[#2f6bff]" },
						{ label: "Gateway cache", value: "86%", detail: "Average hit rate", accent: "bg-emerald-400" },
						{ label: "Policy engine", value: "148", detail: "Rules enforced live", accent: "bg-[#d4af37]" },
					].map((cell, i) => (
						<div
							key={cell.label}
							className={`px-6 py-10 text-center sm:px-8 sm:py-12 ${
								i < 2 ? "border-b border-white/10 sm:border-r sm:border-b-0" : ""
							}`}
						>
							<div className={`mx-auto mb-4 h-1 w-10 rounded-full ${cell.accent}`} />
							<div className="text-[12px] font-semibold tracking-[0.16em] text-white/45 uppercase">
								{cell.label}
							</div>
							<div className="yp-display mt-3 text-3xl font-semibold tracking-tight text-white sm:text-[2.4rem]">
								{cell.value}
							</div>
							<div className="mt-2 text-[15px] text-white/45">{cell.detail}</div>
						</div>
					))}
				</div>
				<div className="h-px w-full bg-gradient-to-r from-transparent via-[#2f6bff]/40 to-transparent" />
			</div>
		</section>
	);
}
