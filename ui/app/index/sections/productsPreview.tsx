import { Link } from "@tanstack/react-router";
import { ArrowRight, CheckCircle2, Shield, Zap } from "lucide-react";

export function ProductsPreview() {
	return (
		<section className="px-5 py-12 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
					<div className="max-w-3xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Platform</p>
						<h2 className="mt-2.5 text-[1.75rem] font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.2rem]">
							Two products. One architecture.
						</h2>
						<p className="mt-2.5 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
							Protect consumer AI on endpoints, and route production LLM traffic through a governed gateway.
						</p>
					</div>
					<Link
						to="/products"
						className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
					>
						View all products <ArrowRight className="h-3.5 w-3.5" />
					</Link>
				</div>

				<div className="mt-8 grid gap-5 md:grid-cols-2">
					<article className="group relative overflow-hidden rounded-2xl border border-[#d5deed] bg-white p-7 shadow-[0_16px_40px_rgba(15,23,42,0.04)] transition-all hover:-translate-y-0.5 hover:shadow-[0_24px_60px_rgba(15,23,42,0.1)] sm:p-8">
						<div className="pointer-events-none absolute -right-8 -top-8 h-28 w-28 rounded-full bg-[#2f6bff]/10 blur-2xl" />
						<div className="relative flex items-center justify-between">
							<div className="flex size-11 items-center justify-center rounded-xl bg-[#2f6bff] text-white shadow-[0_10px_24px_rgba(47,107,255,0.28)]">
								<Shield className="h-5 w-5" />
							</div>
							<span className="text-[11px] font-semibold tracking-wide text-slate-400">01</span>
						</div>
						<h3 className="relative mt-5 text-xl font-semibold text-[#0b1b3a]">Browser Guard</h3>
						<p className="relative mt-2 text-sm leading-relaxed text-slate-600">
							Endpoint DLP for macOS and Windows. Protects confidential IP when employees use ChatGPT, Claude, Grok, Gemini, and custom AI portals.
						</p>
						<ul className="relative mt-5 flex-1 space-y-2.5">
							{[
								"Prompt redaction and policy blocking",
								"Document and source-code upload inspection",
								"Silent fleet rollout via Jamf, Intune, or GPO",
							].map((item) => (
								<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
									<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
									{item}
								</li>
							))}
						</ul>
						<Link
							to="/products"
							className="relative mt-6 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
						>
							Explore Browser Guard <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
						</Link>
					</article>

					<article className="group relative overflow-hidden rounded-2xl border border-[#d5deed] bg-white p-7 shadow-[0_16px_40px_rgba(15,23,42,0.04)] transition-all hover:-translate-y-0.5 hover:shadow-[0_24px_60px_rgba(15,23,42,0.1)] sm:p-8">
						<div className="pointer-events-none absolute -right-8 -top-8 h-28 w-28 rounded-full bg-[#0b1b3a]/10 blur-2xl" />
						<div className="relative flex items-center justify-between">
							<div className="flex size-11 items-center justify-center rounded-xl bg-[#0b1b3a] text-white">
								<Zap className="h-5 w-5" />
							</div>
							<span className="text-[11px] font-semibold tracking-wide text-slate-400">02</span>
						</div>
						<h3 className="relative mt-5 text-xl font-semibold text-[#0b1b3a]">Universal Gateway</h3>
						<p className="relative mt-2 text-sm leading-relaxed text-slate-600">
							Production LLM reverse proxy. Unifies routing, semantic caching, rate limits, and team virtual keys behind one OpenAI-compatible API.
						</p>
						<ul className="relative mt-5 flex-1 space-y-2.5">
							{[
								"One-line SDK drop-in across languages",
								"Semantic caching cuts token cost up to 85%",
								"Automatic cross-provider failover",
							].map((item) => (
								<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
									<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
									{item}
								</li>
							))}
						</ul>
						<Link
							to="/products"
							className="relative mt-6 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
						>
							Explore Gateway <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
						</Link>
					</article>
				</div>
			</div>
		</section>
	);
}
