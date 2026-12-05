import { CheckCircle2, Shield, Zap } from "lucide-react";
import { useLanding } from "../landingShell";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function ProductsFull() {
	const { openDemo } = useLanding();

	return (
		<>
			<PageHero
				eyebrow="Products"
				title="Browser Guard and Universal Gateway"
				subtitle="Endpoint protection for employee AI tools, plus a production LLM reverse proxy — one control plane for both."
			/>
			<section className="border-b border-[#e4ebf5] bg-[#f8fafc] px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
				<div className="mx-auto grid max-w-[1440px] gap-5 md:grid-cols-2">
					<article className="group flex h-full flex-col rounded-2xl border border-[#d5deed] bg-white p-7 shadow-[0_16px_40px_rgba(15,23,42,0.04)] sm:p-8">
						<div className="flex items-center justify-between">
							<div className="flex size-11 items-center justify-center rounded-xl bg-[#2f6bff] text-white shadow-[0_10px_24px_rgba(47,107,255,0.28)]">
								<Shield className="h-5 w-5" />
							</div>
							<span className="text-[11px] font-semibold tracking-wide text-slate-400">01</span>
						</div>
						<h2 className="mt-5 text-xl font-semibold text-[#0b1b3a]">Browser Guard</h2>
						<p className="mt-2 text-sm leading-relaxed text-slate-600">
							Endpoint DLP for macOS and Windows. Protects confidential IP when employees use ChatGPT, Claude, Grok, Gemini, and custom AI portals.
						</p>
						<ul className="mt-5 flex-1 space-y-2.5">
							{[
								"Prompt redaction and policy blocking",
								"Document and source-code upload inspection",
								"Coverage across major consumer AI sites",
								"Silent fleet rollout via Jamf, Intune, or GPO",
							].map((item) => (
								<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
									<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
									{item}
								</li>
							))}
						</ul>
						<button
							type="button"
							onClick={openDemo}
							className="mt-6 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
						>
							Book a Browser Guard demo
						</button>
					</article>

					<article className="group flex h-full flex-col rounded-2xl border border-[#d5deed] bg-white p-7 shadow-[0_16px_40px_rgba(15,23,42,0.04)] sm:p-8">
						<div className="flex items-center justify-between">
							<div className="flex size-11 items-center justify-center rounded-xl bg-[#0b1b3a] text-white">
								<Zap className="h-5 w-5" />
							</div>
							<span className="text-[11px] font-semibold tracking-wide text-slate-400">02</span>
						</div>
						<h2 className="mt-5 text-xl font-semibold text-[#0b1b3a]">Universal Gateway</h2>
						<p className="mt-2 text-sm leading-relaxed text-slate-600">
							Production LLM reverse proxy. Unifies routing, semantic caching, rate limits, and team virtual keys behind one OpenAI-compatible API.
						</p>
						<ul className="mt-5 flex-1 space-y-2.5">
							{[
								"One-line SDK drop-in across languages",
								"Semantic caching cuts token cost up to 85%",
								"Virtual keys with team and user spend caps",
								"Automatic cross-provider failover",
							].map((item) => (
								<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
									<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
									{item}
								</li>
							))}
						</ul>
						<button
							type="button"
							onClick={openDemo}
							className="mt-6 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
						>
							Book a Gateway demo
						</button>
					</article>
				</div>
			</section>
			<FinalCta />
		</>
	);
}
