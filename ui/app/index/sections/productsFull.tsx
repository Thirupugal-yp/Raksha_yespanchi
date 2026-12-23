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
				subtitle="Endpoint protection for employee AI tools, plus a production LLM gateway — managed together from one control plane."
			/>

			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto max-w-[1440px]">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Suite</p>
						<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
							Two products. One control plane.
						</h2>
					</div>

					<div className="mt-6 grid gap-5 md:grid-cols-2">
						<article className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-6 sm:p-7">
							<div className="flex items-center justify-between">
								<div className="flex size-10 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
									<Shield className="h-5 w-5" />
								</div>
								<span className="font-mono text-xs font-semibold tracking-wide text-slate-400">01</span>
							</div>
							<h3 className="mt-4 text-lg font-semibold text-[#0b1b3a]">Browser Guard</h3>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">
								Endpoint data protection for macOS and Windows covering ChatGPT, Claude, Grok, Gemini, and internal AI portals.
							</p>
							<ul className="mt-4 space-y-2">
								{[
									"Automatically mask secrets or block risky prompts",
									"Scan uploaded documents and source code before sharing",
									"Works across major consumer and custom AI websites",
									"Silent deployment via Jamf, Intune, or Group Policy",
								].map((item) => (
									<li key={item} className="flex items-start gap-2.5 text-sm text-slate-700">
										<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
										{item}
									</li>
								))}
							</ul>
							<div className="mt-auto pt-6">
								<button type="button" onClick={openDemo} className="yp-btn yp-btn-primary">
									Book a Browser Guard demo
								</button>
							</div>
						</article>

						<article className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-6 sm:p-7">
							<div className="flex items-center justify-between">
								<div className="flex size-10 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
									<Zap className="h-5 w-5" />
								</div>
								<span className="font-mono text-xs font-semibold tracking-wide text-slate-400">02</span>
							</div>
							<h3 className="mt-4 text-lg font-semibold text-[#0b1b3a]">Universal Gateway</h3>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">
								Production LLM proxy offering smart routing, caching, rate limits, and virtual keys through one OpenAI-compatible API.
							</p>
							<ul className="mt-4 space-y-2">
								{[
									"One-line SDK setup across Python, Node.js, and Go",
									"Semantic caching cuts repeat token costs by up to 85%",
									"Virtual keys with clear team and user budget caps",
									"Automatic failover across providers during outages",
								].map((item) => (
									<li key={item} className="flex items-start gap-2.5 text-sm text-slate-700">
										<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
										{item}
									</li>
								))}
							</ul>
							<div className="mt-auto pt-6">
								<button type="button" onClick={openDemo} className="yp-btn yp-btn-primary">
									Book a Gateway demo
								</button>
							</div>
						</article>
					</div>
				</div>
			</section>

			<FinalCta />
		</>
	);
}
