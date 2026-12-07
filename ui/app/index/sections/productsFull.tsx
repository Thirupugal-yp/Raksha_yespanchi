import { CheckCircle2, Shield, Zap } from "lucide-react";
import { useLanding } from "../landingShell";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function ProductsFull() {
	const { openDemo } = useLanding();

	return (
		<>
			<PageHero
				wave="products"
				eyebrow="Products"
				title="Browser Guard and Universal Gateway"
				subtitle="Endpoint protection for employee AI tools, plus a production LLM reverse proxy — one control plane for both."
			/>

			{/* Denser suite so cards + buttons fully clear the fold (no mid-card cut) */}
			<section className="bg-white px-5 py-8 sm:px-6 lg:px-10 lg:py-10">
				<div className="mx-auto max-w-[1440px]">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Suite</p>
						<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
							Two products. One control plane.
						</h2>
					</div>

					<div className="mt-5 grid gap-4 md:grid-cols-2">
						<article className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-5">
							<div className="flex items-center justify-between">
								<div className="flex size-9 items-center justify-center rounded-lg bg-[#2f6bff] text-white">
									<Shield className="h-4 w-4" />
								</div>
								<span className="text-[11px] font-semibold tracking-wide text-slate-400">01</span>
							</div>
							<h3 className="mt-3 text-base font-semibold text-[#0b1b3a]">Browser Guard</h3>
							<p className="mt-1.5 text-sm leading-relaxed text-slate-600">
								Endpoint DLP for macOS and Windows — ChatGPT, Claude, Grok, Gemini, and custom AI portals.
							</p>
							<ul className="mt-3 space-y-1.5">
								{[
									"Prompt redaction and policy blocking",
									"Document and source-code upload inspection",
									"Coverage across major consumer AI sites",
									"Silent fleet rollout via Jamf, Intune, or GPO",
								].map((item) => (
									<li key={item} className="flex items-start gap-2 text-[13px] text-slate-700">
										<CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#2f6bff]" />
										{item}
									</li>
								))}
							</ul>
							<button type="button" onClick={openDemo} className="yp-btn yp-btn-primary mt-4 self-start">
								Book a Browser Guard demo
							</button>
						</article>

						<article className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-5">
							<div className="flex items-center justify-between">
								<div className="flex size-9 items-center justify-center rounded-lg bg-[#0b1b3a] text-white">
									<Zap className="h-4 w-4" />
								</div>
								<span className="text-[11px] font-semibold tracking-wide text-slate-400">02</span>
							</div>
							<h3 className="mt-3 text-base font-semibold text-[#0b1b3a]">Universal Gateway</h3>
							<p className="mt-1.5 text-sm leading-relaxed text-slate-600">
								Production LLM reverse proxy — routing, cache, rate limits, and virtual keys on one OpenAI-compatible API.
							</p>
							<ul className="mt-3 space-y-1.5">
								{[
									"One-line SDK drop-in across languages",
									"Semantic caching cuts token cost up to 85%",
									"Virtual keys with team and user spend caps",
									"Automatic cross-provider failover",
								].map((item) => (
									<li key={item} className="flex items-start gap-2 text-[13px] text-slate-700">
										<CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#2f6bff]" />
										{item}
									</li>
								))}
							</ul>
							<button type="button" onClick={openDemo} className="yp-btn yp-btn-primary mt-4 self-start">
								Book a Gateway demo
							</button>
						</article>
					</div>
				</div>
			</section>

			<div className="h-8 bg-white sm:h-10" aria-hidden />
			<FinalCta />
		</>
	);
}
