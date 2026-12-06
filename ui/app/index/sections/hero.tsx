import { ArrowRight, Shield, Zap } from "lucide-react";
import { Link, useNavigate } from "@tanstack/react-router";
import { LIVE_EVENTS, PROOF_STATS } from "../landingData";
import { useLanding } from "../landingShell";

export function HeroSection() {
	const { isLoggedIn, openDemo, productName } = useLanding();
	const navigate = useNavigate();

	return (
		<section className="relative -mt-16 overflow-hidden bg-[#eef2f7] pt-16">
			<div className="pointer-events-none absolute inset-0">
				<div className="absolute inset-x-0 top-0 h-[280px] bg-[radial-gradient(ellipse_80%_60%_at_50%_0%,rgba(47,107,255,0.12),transparent_70%)]" />
			</div>
			<div
				aria-hidden
				className="pointer-events-none absolute -left-4 top-24 select-none overflow-hidden whitespace-nowrap yp-display text-[15vw] font-semibold leading-none tracking-[-0.06em] text-[#0f1724]/[0.035] sm:top-20"
			>
				{productName}
			</div>

			<div className="relative mx-auto max-w-[1440px] px-4 py-5 sm:px-6 lg:px-8 lg:py-7">
				<div className="yp-soft overflow-hidden border border-[#c5cfde] bg-white shadow-[0_28px_80px_rgba(15,23,36,0.1)]">
					{/* Top: copy + live */}
					<div className="grid lg:grid-cols-12">
						<div className="border-b border-[#c5cfde] p-6 sm:p-8 lg:col-span-7 lg:border-r lg:border-b-0 lg:p-9 xl:p-10">
							<p className="yp-rise yp-display text-[13px] font-semibold tracking-[0.18em] text-[#9a7b1a] uppercase sm:text-sm">
								{productName}
							</p>
							<h1 className="yp-rise-2 mt-4 text-[1.75rem] font-semibold tracking-[-0.045em] text-[#0f1724] sm:mt-5 sm:text-[2.35rem] lg:text-[2.65rem] lg:leading-[1.07] xl:text-[2.85rem]">
								Secure every AI session.
								<span className="mt-1 block text-[#2f6bff]">Govern every model call.</span>
							</h1>
							<p className="yp-rise-3 mt-3.5 max-w-lg text-[13px] leading-relaxed text-slate-600 sm:mt-4 sm:text-[14px]">
								Endpoint DLP for ChatGPT & Claude. OpenAI-compatible gateway for production LLMs. One control plane.
							</p>
							<div className="yp-rise-3 mt-6 flex flex-wrap items-center gap-2.5 sm:mt-7">
								<button
									type="button"
									onClick={openDemo}
									className="yp-btn-shine inline-flex h-11 items-center gap-2 bg-[#2f6bff] px-5 text-sm font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.35)] transition hover:bg-[#2457d6]"
								>
									Book a walkthrough
									<ArrowRight className="h-4 w-4" />
								</button>
								<button
									type="button"
									onClick={() => navigate({ to: isLoggedIn ? "/workspace" : "/signup" })}
									className="inline-flex h-11 items-center border border-[#c5cfde] bg-white px-5 text-sm font-semibold text-[#0f1724] transition hover:border-[#0f1724] hover:bg-[#f8fafc]"
								>
									{isLoggedIn ? "Open control plane" : "Start free trial"}
								</button>
							</div>
							<div className="yp-rise-3 mt-5 flex flex-wrap gap-x-5 gap-y-1.5 text-[10px] font-medium tracking-[0.14em] text-slate-400 uppercase">
								<span className="inline-flex items-center gap-1.5">
									<span className="size-1.5 rounded-full bg-emerald-500" />
									SOC 2 ready
								</span>
								<span>HIPAA · GDPR</span>
								<span>On-prem / VPC</span>
							</div>
						</div>

						<div className="flex flex-col bg-[#0f1724] p-5 text-white sm:p-6 lg:col-span-5 lg:p-7">
							<div className="flex items-center justify-between">
								<span className="text-[10px] font-semibold tracking-[0.16em] text-white/40 uppercase">Live activity</span>
								<span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-emerald-400">
									<span className="yp-live-dot size-1.5 rounded-full bg-emerald-400" />
									edge online
								</span>
							</div>
							<div className="mt-4 flex flex-1 flex-col justify-center gap-0">
								{LIVE_EVENTS.map((ev, i) => (
									<div
										key={ev.t + ev.msg}
										className="yp-feed-row flex items-center gap-2.5 border-b border-white/[0.08] py-2.5 last:border-0"
										style={{ animationDelay: `${160 + i * 55}ms` }}
									>
										<span className="w-[52px] shrink-0 font-mono text-[10px] text-white/35">{ev.t}</span>
										<span
											className={`size-1.5 shrink-0 rounded-full ${
												ev.tone === "block" ? "bg-rose-400" : ev.tone === "warn" ? "bg-amber-400" : "bg-emerald-400"
											}`}
										/>
										<span className="min-w-0 truncate text-[12px] text-white/80 sm:text-[13px]">{ev.msg}</span>
									</div>
								))}
							</div>
						</div>
					</div>

					{/* Metrics row */}
					<div className="grid grid-cols-2 border-t border-[#c5cfde] md:grid-cols-4">
						{PROOF_STATS.map((stat, i) => (
							<div
								key={stat.label}
								className={`border-[#c5cfde] px-4 py-4 sm:px-5 sm:py-5 ${i % 2 === 0 ? "border-r" : ""} ${
									i < 2 ? "border-b md:border-b-0" : ""
								} md:border-r md:last:border-r-0`}
							>
								<div className="font-mono text-xl font-semibold tracking-tight text-[#0f1724] sm:text-2xl">
									{stat.value}
								</div>
								<div className="mt-1 text-[9px] font-medium tracking-[0.12em] text-slate-400 uppercase sm:text-[10px]">
									{stat.label}
								</div>
							</div>
						))}
					</div>

					{/* Product strip */}
					<div className="grid border-t border-[#c5cfde] lg:grid-cols-2">
						<Link
							to="/products"
							className="group flex gap-4 border-b border-[#c5cfde] p-5 transition hover:bg-[#f7f9fc] sm:p-6 lg:border-r lg:border-b-0"
						>
							<div className="flex size-10 shrink-0 items-center justify-center bg-[#2f6bff] text-white">
								<Shield className="h-4 w-4" />
							</div>
							<div className="min-w-0 flex-1">
								<p className="text-[10px] font-semibold tracking-[0.16em] text-[#2f6bff] uppercase">01 · Browser Guard</p>
								<p className="mt-1.5 text-sm font-semibold text-[#0f1724]">Endpoint DLP for consumer AI tools</p>
								<p className="mt-1 text-xs leading-relaxed text-slate-500">
									ChatGPT · Claude · Gemini · Grok — redact, block, audit before egress.
								</p>
							</div>
							<ArrowRight className="mt-1 h-4 w-4 shrink-0 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-[#2f6bff]" />
						</Link>
						<Link
							to="/products"
							className="group flex gap-4 p-5 transition hover:bg-[#f7f9fc] sm:p-6"
						>
							<div className="flex size-10 shrink-0 items-center justify-center bg-[#0f1724] text-white">
								<Zap className="h-4 w-4" />
							</div>
							<div className="min-w-0 flex-1">
								<p className="text-[10px] font-semibold tracking-[0.16em] text-[#2f6bff] uppercase">02 · Universal Gateway</p>
								<p className="mt-1.5 text-sm font-semibold text-[#0f1724]">OpenAI-compatible production proxy</p>
								<p className="mt-1 font-mono text-[11px] text-slate-500">
									base_url → gateway · cache 86% · virtual keys
								</p>
							</div>
							<ArrowRight className="mt-1 h-4 w-4 shrink-0 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-[#2f6bff]" />
						</Link>
					</div>
				</div>
			</div>
		</section>
	);
}
