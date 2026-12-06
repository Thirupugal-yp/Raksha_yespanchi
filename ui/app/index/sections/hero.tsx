import { ArrowRight, Shield, Zap } from "lucide-react";
import { Link, useNavigate } from "@tanstack/react-router";
import { LIVE_EVENTS, PROOF_STATS, TRUST_LOGOS } from "../landingData";
import { useLanding } from "../landingShell";

export function HeroSection() {
	const { isLoggedIn, openDemo, productName } = useLanding();
	const navigate = useNavigate();

	return (
		<section className="relative -mt-16 flex min-h-[100svh] flex-col overflow-hidden bg-white pt-16">
			<div className="pointer-events-none absolute inset-x-0 top-16 h-40 bg-[radial-gradient(ellipse_70%_80%_at_50%_0%,rgba(47,107,255,0.1),transparent_70%)]" />

			{/* Full-bleed bands — no floating inset box */}
			<div className="relative flex min-h-0 flex-1 flex-col">
				<div className="relative flex min-h-0 flex-1 flex-col border-b border-[#d8e0ec]">
					<div className="mx-auto grid min-h-0 w-full max-w-[1440px] flex-1 lg:grid-cols-12">
						<div className="flex flex-col justify-center px-5 py-7 sm:px-6 sm:py-8 lg:col-span-7 lg:border-r lg:border-[#d8e0ec] lg:px-10 lg:py-9">
							<p className="yp-rise yp-display text-[12px] font-semibold tracking-[0.18em] text-[#9a7b1a] uppercase sm:text-[13px]">
								{productName}
							</p>
							<h1 className="yp-rise-2 mt-3 text-[1.65rem] font-semibold tracking-[-0.045em] text-[#0f1724] sm:mt-3.5 sm:text-[2.2rem] lg:text-[2.55rem] lg:leading-[1.07]">
								Secure every AI session.
								<span className="mt-1 block text-[#2f6bff]">Govern every model call.</span>
							</h1>
							<p className="yp-rise-3 mt-3 max-w-lg text-[13px] leading-relaxed text-slate-600 sm:text-[14px]">
								Endpoint DLP for ChatGPT & Claude. OpenAI-compatible gateway for production LLMs. One control plane.
							</p>
							<div className="yp-rise-3 mt-5 flex flex-wrap items-center gap-2.5 sm:mt-6">
								<button
									type="button"
									onClick={openDemo}
									className="yp-btn-shine inline-flex h-11 items-center gap-2 rounded-lg bg-[#2f6bff] px-5 text-sm font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.32)] transition hover:bg-[#2457d6]"
								>
									Book a walkthrough
									<ArrowRight className="h-4 w-4" />
								</button>
								<button
									type="button"
									onClick={() => navigate({ to: isLoggedIn ? "/workspace" : "/signup" })}
									className="inline-flex h-11 items-center rounded-lg border border-[#d0dae9] bg-white px-5 text-sm font-semibold text-[#0f1724] transition hover:border-[#0f1724]"
								>
									{isLoggedIn ? "Open control plane" : "Start free trial"}
								</button>
							</div>
							<div className="yp-rise-3 mt-4 flex flex-wrap gap-x-5 gap-y-1 text-[10px] font-medium tracking-[0.14em] text-slate-400 uppercase">
								<span className="inline-flex items-center gap-1.5">
									<span className="size-1.5 rounded-full bg-emerald-500" />
									SOC 2 ready
								</span>
								<span>HIPAA · GDPR</span>
								<span>On-prem / VPC</span>
							</div>
						</div>

						<div className="flex min-h-[220px] flex-col border-t border-[#d8e0ec] bg-[#0f1724] px-5 py-5 text-white sm:px-6 lg:min-h-0 lg:col-span-5 lg:border-t-0 lg:px-8 lg:py-8">
							<div className="flex items-center justify-between">
								<span className="text-[10px] font-semibold tracking-[0.16em] text-white/40 uppercase">Live activity</span>
								<span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-emerald-400">
									<span className="yp-live-dot size-1.5 rounded-full bg-emerald-400" />
									edge online
								</span>
							</div>
							<ul className="mt-3 flex flex-1 flex-col justify-center lg:mt-4">
								{LIVE_EVENTS.slice(0, 4).map((ev, i) => (
									<li
										key={ev.t + ev.msg}
										className="yp-feed-row flex items-center gap-3 border-b border-white/10 py-2.5 last:border-0"
										style={{ animationDelay: `${140 + i * 50}ms` }}
									>
										<span className="w-[52px] shrink-0 font-mono text-[10px] text-white/35">{ev.t}</span>
										<span
											className={`size-1.5 shrink-0 rounded-full ${
												ev.tone === "block" ? "bg-rose-400" : ev.tone === "warn" ? "bg-amber-400" : "bg-emerald-400"
											}`}
										/>
										<span className="min-w-0 truncate text-[13px] text-white/80">{ev.msg}</span>
									</li>
								))}
							</ul>
						</div>
					</div>
				</div>

				<div className="shrink-0 border-b border-[#d8e0ec] bg-[#f7f9fc]">
					<div className="mx-auto grid max-w-[1440px] grid-cols-2 md:grid-cols-4">
						{PROOF_STATS.map((stat, i) => (
							<div
								key={stat.label}
								className={`px-4 py-3.5 sm:px-6 sm:py-4 ${
									i % 2 === 0 ? "border-r border-[#d8e0ec]" : ""
								} ${i < 2 ? "border-b border-[#d8e0ec] md:border-b-0" : ""} md:border-r md:last:border-r-0`}
							>
								<div className="font-mono text-lg font-semibold tracking-tight text-[#0f1724] sm:text-xl">{stat.value}</div>
								<div className="mt-0.5 text-[9px] font-medium tracking-[0.12em] text-slate-400 uppercase sm:text-[10px]">
									{stat.label}
								</div>
							</div>
						))}
					</div>
				</div>

				<div className="shrink-0 border-b border-[#d8e0ec] bg-white">
					<div className="mx-auto grid max-w-[1440px] lg:grid-cols-2">
						<Link
							to="/products"
							className="group flex items-start gap-3.5 border-b border-[#d8e0ec] px-5 py-4 transition hover:bg-[#f7f9fc] sm:px-6 sm:py-5 lg:border-r lg:border-b-0 lg:px-10"
						>
							<div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-[#2f6bff] text-white">
								<Shield className="h-4 w-4" />
							</div>
							<div className="min-w-0 flex-1">
								<p className="text-[10px] font-semibold tracking-[0.16em] text-[#2f6bff] uppercase">01 · Browser Guard</p>
								<p className="mt-1 text-sm font-semibold text-[#0f1724]">Endpoint DLP for consumer AI tools</p>
								<p className="mt-0.5 text-xs leading-relaxed text-slate-500">
									ChatGPT · Claude · Gemini · Grok — redact, block, audit before egress.
								</p>
							</div>
							<ArrowRight className="mt-0.5 h-4 w-4 shrink-0 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-[#2f6bff]" />
						</Link>
						<Link
							to="/products"
							className="group flex items-start gap-3.5 px-5 py-4 transition hover:bg-[#f7f9fc] sm:px-6 sm:py-5 lg:px-10"
						>
							<div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-[#0f1724] text-white">
								<Zap className="h-4 w-4" />
							</div>
							<div className="min-w-0 flex-1">
								<p className="text-[10px] font-semibold tracking-[0.16em] text-[#2f6bff] uppercase">02 · Universal Gateway</p>
								<p className="mt-1 text-sm font-semibold text-[#0f1724]">OpenAI-compatible production proxy</p>
								<p className="mt-0.5 font-mono text-[11px] text-slate-500">base_url → gateway · cache 86% · virtual keys</p>
							</div>
							<ArrowRight className="mt-0.5 h-4 w-4 shrink-0 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-[#2f6bff]" />
						</Link>
					</div>
				</div>

				<div className="mt-auto shrink-0 border-b border-[#d8e0ec] bg-white px-5 py-3.5 sm:px-6 lg:px-10">
					<div className="mx-auto flex max-w-[1440px] flex-col items-center gap-2.5 sm:flex-row sm:justify-between">
						<p className="shrink-0 text-[10px] font-semibold tracking-[0.16em] text-slate-400 uppercase">
							Security & platform teams
						</p>
						<div className="flex flex-wrap items-center justify-center gap-x-6 gap-y-1 sm:justify-end">
							{TRUST_LOGOS.map((name) => (
								<span key={name} className="yp-display text-[12px] font-semibold tracking-tight text-slate-300 sm:text-[13px]">
									{name}
								</span>
							))}
						</div>
					</div>
				</div>
			</div>
		</section>
	);
}
