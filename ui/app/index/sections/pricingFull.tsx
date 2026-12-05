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
				eyebrow="Pricing"
				title="Plans for sandbox, enterprise, and on-prem"
				subtitle="Start in the cloud, then scale to fleet agents and private deployments with the same control plane."
			/>
			<section className="border-b border-[#e4ebf5] bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
				<div className="mx-auto grid max-w-[1440px] gap-5 lg:grid-cols-3">
					{PRICING_PLANS.map((plan) => (
						<article
							key={plan.id}
							className={`flex h-full flex-col rounded-2xl border p-7 ${
								plan.featured
									? "border-[#2f6bff] bg-[#f7f9ff] shadow-[0_20px_50px_rgba(47,107,255,0.12)]"
									: "border-[#d5deed] bg-white shadow-sm"
							}`}
						>
							{plan.featured ? (
								<span className="w-fit rounded-full bg-[#2f6bff] px-2.5 py-0.5 text-[10px] font-semibold tracking-wide text-white uppercase">
									Most chosen
								</span>
							) : (
								<span className="h-5" />
							)}
							<h2 className="mt-3 text-xl font-semibold text-[#0b1b3a]">{plan.name}</h2>
							<div className="mt-2 yp-display text-2xl font-semibold text-[#0b1b3a]">{plan.price}</div>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{plan.blurb}</p>
							<ul className="mt-5 flex-1 space-y-2.5">
								{plan.items.map((item) => (
									<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
										<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
										{item}
									</li>
								))}
							</ul>
							{plan.href === "/signup" ? (
								<button
									type="button"
									onClick={() => navigate({ to: "/signup" })}
									className={`mt-6 inline-flex h-11 items-center justify-center rounded-xl text-sm font-semibold ${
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
									className={`mt-6 inline-flex h-11 items-center justify-center rounded-xl text-sm font-semibold ${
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
				<p className="mx-auto mt-8 max-w-2xl text-center text-sm text-slate-500">
					Need a formal quote or security pack? Email{" "}
					<a className="font-semibold text-[#2f6bff]" href="mailto:sales@yp-raksha.com">
						sales@yp-raksha.com
					</a>{" "}
					or{" "}
					<Link to="/book-demo" className="font-semibold text-[#2f6bff]">
						book a demo
					</Link>
					.
				</p>
			</section>
			<FinalCta />
		</>
	);
}
