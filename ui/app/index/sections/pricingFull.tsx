import { Link, useNavigate } from "@tanstack/react-router";
import { CheckCircle2 } from "lucide-react";
import { PRICING_PLANS } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function PricingFull() {
	const navigate = useNavigate();

	return (
		<>
			<PageHero
				wave="pricing"
				eyebrow="Pricing"
				title="Plans for sandbox, enterprise, and on-prem"
				subtitle="Start in the cloud, then scale to fleet agents and private deployments with the same control plane."
			/>

			{/* Denser plans so cards + CTAs fully clear the fold (no mid-card cut) */}
			<section className="bg-white px-5 py-8 sm:px-6 lg:px-10 lg:py-10">
				<div className="mx-auto max-w-[1440px]">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Plans</p>
						<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
							Choose sandbox, enterprise, or on-prem
						</h2>
					</div>

					<div className="mt-5 grid gap-4 lg:grid-cols-3">
						{PRICING_PLANS.map((plan) => (
							<article
								key={plan.id}
								className={`yp-card-lift flex h-full flex-col rounded-2xl border p-5 ${
									plan.featured
										? "border-[#2f6bff] bg-[#f7f9ff]"
										: "border-[#d5deed] bg-[#f8fafc]"
								}`}
							>
								<div>
									{plan.featured ? (
										<span className="mb-1.5 inline-block rounded-md bg-[#2f6bff] px-2 py-0.5 text-[10px] font-semibold tracking-wide text-white uppercase">
											Most chosen
										</span>
									) : null}
									<h3 className="text-sm font-semibold text-[#0b1b3a]">{plan.name}</h3>
									<p className="mt-0.5 text-[12px] font-medium text-[#2f6bff]">{plan.price}</p>
								</div>
								<p className="mt-2 text-[13px] leading-relaxed text-slate-600">{plan.blurb}</p>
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
										className={`yp-btn mt-4 self-start ${plan.featured ? "yp-btn-primary" : "yp-btn-secondary"}`}
									>
										{plan.cta}
									</button>
								) : (
									<Link
										to={plan.href}
										className={`yp-btn mt-4 self-start ${plan.featured ? "yp-btn-primary" : "yp-btn-secondary"}`}
									>
										{plan.cta}
									</Link>
								)}
							</article>
						))}
					</div>
				</div>
			</section>

			<div className="h-8 bg-white sm:h-10" aria-hidden />
			<FinalCta />
		</>
	);
}
