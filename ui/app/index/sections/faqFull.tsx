import { ArrowRight, ChevronDown } from "lucide-react";
import { useState } from "react";
import { FAQS } from "../landingData";
import { useLanding } from "../landingShell";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function FaqFull() {
	const { openDemo } = useLanding();
	const [openFaq, setOpenFaq] = useState<number | null>(0);

	return (
		<>
			<PageHero
				wave="faq"
				eyebrow="FAQ"
				title="Questions teams ask first"
				subtitle="Clear answers about Browser Guard, AI spend savings, and company-wide rollout."
			/>

			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto max-w-[1440px]">
					<div className="grid gap-8 lg:grid-cols-[minmax(240px,0.75fr)_1.45fr] lg:items-start lg:gap-12">
						<div className="lg:sticky lg:top-24">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Answers</p>
							<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
								Everything you need to know
							</h2>
							<p className="mt-2.5 max-w-sm text-sm leading-relaxed text-slate-600">
								Common questions from security and engineering teams evaluating YP-RAKSHA.
							</p>
							<button type="button" onClick={openDemo} className="yp-btn yp-btn-primary mt-5">
								Still have questions? Book a demo
								<ArrowRight className="h-3.5 w-3.5" />
							</button>
						</div>

						<div className="space-y-3">
							{FAQS.map((faq, idx) => {
								const isOpen = openFaq === idx;
								return (
									<div
										key={faq.q}
										className={`overflow-hidden rounded-2xl border transition-all duration-200 ${
											isOpen
												? "border-[#2f6bff]/45 bg-[#f7faff] shadow-[0_10px_28px_rgba(47,107,255,0.08)]"
												: "border-[#d5deed] bg-[#f8fafc] hover:border-[#b9c9e2] hover:bg-white"
										}`}
									>
										<button
											type="button"
											onClick={() => setOpenFaq(isOpen ? null : idx)}
											aria-expanded={isOpen}
											aria-controls={`faq-answer-${idx}`}
											className="flex w-full cursor-pointer items-center justify-between gap-4 px-5 py-4 text-left text-sm font-semibold text-[#0b1b3a] sm:px-6 sm:py-5 sm:text-[15px]"
										>
											<span className="pr-2 leading-snug">{faq.q}</span>
											<span
												className={`flex size-8 shrink-0 items-center justify-center rounded-lg border transition-colors duration-200 ${
													isOpen
														? "border-[#2f6bff]/30 bg-[#eaf0ff] text-[#2f6bff]"
														: "border-[#d5deed] bg-white text-slate-500"
												}`}
											>
												<ChevronDown
													className={`h-4 w-4 transition-transform duration-200 ${isOpen ? "rotate-180" : ""}`}
												/>
											</span>
										</button>
										<div
											id={`faq-answer-${idx}`}
											role="region"
											aria-hidden={!isOpen}
											className={`grid transition-[grid-template-rows] duration-200 ease-out ${
												isOpen ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
											}`}
										>
											<div className="min-h-0 overflow-hidden">
												<div className="border-t border-[#e2e9f6] px-5 pt-3.5 pb-5 text-sm leading-relaxed text-slate-600 sm:px-6 sm:pt-4 sm:pb-6">
													{faq.a}
												</div>
											</div>
										</div>
									</div>
								);
							})}
						</div>
					</div>
				</div>
			</section>

			<FinalCta />
		</>
	);
}
