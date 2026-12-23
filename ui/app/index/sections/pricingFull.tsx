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
				subtitle="Start free in the cloud sandbox, then expand to company-wide protection and private deployments using the same control plane."
			/>

			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto max-w-[1440px]">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Plans</p>
						<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
							Choose sandbox, enterprise, or on-prem
						</h2>
					</div>

					<div className="mt-6 grid gap-5 lg:grid-cols-3">
						{PRICING_PLANS.map((plan) => (
							<article
								key={plan.id}
								className={`flex h-full flex-col rounded-2xl border p-6 ${
									plan.featured
										? "yp-card-featured"
										: "yp-card-lift border-[#d5deed] bg-[#f8fafc]"
								}`}
							>
								<div className="flex items-start justify-between gap-2">
									<div>
										<h3 className="text-base font-semibold text-[#0b1b3a]">{plan.name}</h3>
										<p className="mt-1 text-sm font-semibold text-[#2f6bff]">{plan.price}</p>
									</div>
									{plan.featured ? (
										<span className="inline-flex shrink-0 rounded-full bg-[#2f6bff] px-2.5 py-1 text-[10px] font-semibold tracking-wide text-white uppercase">
											Most chosen
										</span>
									) : null}
								</div>
								<p className="mt-3 text-sm leading-relaxed text-slate-600">{plan.blurb}</p>
								<ul className="mt-4 space-y-2">
									{plan.items.map((item) => (
										<li key={item} className="flex items-start gap-2.5 text-sm text-slate-700">
											<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
											{item}
										</li>
									))}
								</ul>
								<div className="mt-auto pt-6">
									{plan.href === "/signup" ? (
										<button
											type="button"
											onClick={() => navigate({ to: "/signup" })}
											className={`yp-btn w-full sm:w-auto ${plan.featured ? "yp-btn-primary" : "yp-btn-secondary"}`}
										>
											{plan.cta}
										</button>
									) : (
										<Link
											to={plan.href}
											className={`yp-btn w-full sm:w-auto ${plan.featured ? "yp-btn-primary" : "yp-btn-secondary"}`}
										>
											{plan.cta}
										</Link>
									)}
								</div>
							</article>
						))}
					</div>
				</div>
			</section>

			<FinalCta />
		</>
	);
}
