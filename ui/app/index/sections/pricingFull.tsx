import { Link, useNavigate } from "@tanstack/react-router";
import { CheckCircle2 } from "lucide-react";
import { PRICING_PLANS } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function PricingFull() {
	const navigate = useNavigate();

	return (
		<>
			{/* Same PageHero pattern as Models */}
			<PageHero
				compact
				eyebrow="Pricing"
				title="Plans for sandbox, enterprise, and on-prem"
				subtitle="Start in the cloud, then scale to fleet agents and private deployments with the same control plane."
			/>

			{/* Models-page rhythm: plans fully in view, no mid-card cut */}
			<section className="border-b border-[#e4ebf5] bg-white px-5 py-8 sm:px-6 lg:px-10 lg:py-10">
				<div className="mx-auto max-w-[1440px]">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Plans</p>
						<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
							Choose sandbox, enterprise, or on-prem
						</h2>
					</div>

					<div className="mt-5 grid gap-3 lg:grid-cols-3">
						{PRICING_PLANS.map((plan) => (
							<article
								key={plan.id}
								className={`yp-card-lift flex h-full flex-col rounded-xl border px-5 py-5 ${
									plan.featured
										? "border-[#2f6bff] bg-[#f7f9ff]"
										: "border-[#e4ebf5] bg-[#f8fafc]"
								}`}
							>
								<div className="flex items-start justify-between gap-2">
									<div>
										{plan.featured ? (
											<span className="mb-2 inline-block rounded-md bg-[#2f6bff] px-2 py-0.5 text-[10px] font-semibold tracking-wide text-white uppercase">
												Most chosen
											</span>
										) : null}
										<h3 className="text-sm font-semibold text-[#0b1b3a]">{plan.name}</h3>
										<p className="mt-0.5 text-[11px] font-medium text-[#2f6bff]">{plan.price}</p>
									</div>
								</div>
								<p className="mt-1.5 text-sm leading-relaxed text-slate-600">{plan.blurb}</p>
								<ul className="mt-3 space-y-1.5">
									{plan.items.map((item) => (
										<li key={item} className="flex items-start gap-2 text-[13px] text-slate-700">
											<CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#2f6bff]" />
											{item}
										</li>
									))}
								</ul>
								{plan.href === "/signup" ? (
									<button
										type="button"
										onClick={() => navigate({ to: "/signup" })}
										className={`mt-4 inline-flex h-9 items-center justify-center rounded-lg text-sm font-semibold ${
											plan.featured
												? "bg-[#2f6bff] text-white hover:bg-[#2457d6]"
												: "border border-[#d5deed] bg-white text-[#0b1b3a] hover:border-[#2f6bff]/40"
										}`}
									>
										{plan.cta}
									</button>
								) : (
									<Link
										to={plan.href}
										className={`mt-4 inline-flex h-9 items-center justify-center rounded-lg text-sm font-semibold ${
											plan.featured
												? "bg-[#2f6bff] text-white hover:bg-[#2457d6]"
												: "border border-[#d5deed] bg-white text-[#0b1b3a] hover:border-[#2f6bff]/40"
										}`}
									>
										{plan.cta}
									</Link>
								)}
							</article>
						))}
					</div>

				</div>
			</section>

			<FinalCta />
		</>
	);
}
