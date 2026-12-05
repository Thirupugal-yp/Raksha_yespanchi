import { ArrowRight, ChevronDown } from "lucide-react";
import { useState } from "react";
import { FAQS } from "../landingData";
import { useLanding } from "../landingShell";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function FaqFull() {
	const { openDemo } = useLanding();
	const [openFaq, setOpenFaq] = useState<number | null>(null);

	return (
		<>
			<PageHero
				eyebrow="FAQ"
				title="Questions teams ask first"
				subtitle="Straight answers on Browser Guard, gateway spend, and fleet rollout."
			/>

			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto max-w-[1440px]">
					<div className="grid gap-8 lg:grid-cols-[minmax(220px,0.8fr)_1.4fr] lg:items-start lg:gap-12">
						<div className="lg:sticky lg:top-28">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Answers</p>
							<p className="mt-3 max-w-sm text-sm leading-relaxed text-slate-600">
								Common questions from security and platform teams evaluating YP-RAKSHA.
							</p>
							<button
								type="button"
								onClick={openDemo}
								className="mt-5 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
							>
								Still have questions? Book a demo
								<ArrowRight className="h-3.5 w-3.5" />
							</button>
						</div>

						<div className="w-full rounded-2xl border border-[#d5deed] bg-white shadow-[0_12px_40px_rgba(15,23,42,0.04)]">
							{FAQS.map((faq, idx) => {
								const isOpen = openFaq === idx;
								const isLast = idx === FAQS.length - 1;
								return (
									<div
										key={faq.q}
										className={`${isOpen ? "bg-[#fafbfd]" : ""} ${isLast ? "" : "border-b border-[#e0e8f4]"}`}
									>
										<button
											type="button"
											onClick={() => setOpenFaq(isOpen ? null : idx)}
											className="flex w-full items-center justify-between gap-4 px-5 py-4 text-left text-sm font-semibold text-[#0b1b3a] transition-colors hover:bg-[#f7f9fc] sm:px-6 sm:py-5"
										>
											<span className="pr-2 leading-snug">{faq.q}</span>
											<span
												className={`flex size-8 shrink-0 items-center justify-center rounded-lg border transition-colors ${
													isOpen
														? "border-[#2f6bff]/30 bg-[#eef3ff] text-[#2f6bff]"
														: "border-[#e0e8f4] bg-[#f7f9fc] text-slate-400"
												}`}
											>
												<ChevronDown className={`h-4 w-4 transition-transform ${isOpen ? "rotate-180" : ""}`} />
											</span>
										</button>
										{isOpen ? (
											<div className="px-5 pb-5 text-sm leading-relaxed text-slate-600 sm:px-6 sm:pb-6">
												{faq.a}
											</div>
										) : null}
									</div>
								);
							})}
						</div>
					</div>
				</div>
			</section>

			{/* Clear spacer so last FAQ is never clipped by CTA */}
			<div className="h-8 bg-white sm:h-10" aria-hidden />

			<FinalCta />
		</>
	);
}
