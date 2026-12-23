import { Link } from "@tanstack/react-router";
import { ArrowRight, Shield, Zap } from "lucide-react";

export function ProductsPreview() {
	return (
		<section className="bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="mx-auto max-w-2xl text-center">
					<p className="text-[12px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Products</p>
					<h2 className="mt-3 text-[1.85rem] font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[2.3rem]">
						One perimeter. Two products.
					</h2>
				</div>

				<div className="mt-10 grid gap-5 md:grid-cols-2">
					<Link
						to="/products"
						className="yp-card-lift group flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-7 sm:p-8"
					>
						<div className="flex items-center justify-between">
							<div className="flex size-10 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
								<Shield className="h-5 w-5" />
							</div>
							<span className="font-mono text-xs font-semibold tracking-wide text-slate-400">01</span>
						</div>
						<h3 className="mt-4 text-xl font-semibold text-[#0b1b3a]">Browser Guard</h3>
						<p className="mt-2 text-sm leading-relaxed text-slate-600">
							Endpoint data protection for employee AI tools including ChatGPT, Claude, Gemini, and Grok.
						</p>
						<span className="mt-auto inline-flex items-center gap-1.5 pt-6 text-sm font-semibold text-[#2f6bff] transition-all duration-200 group-hover:gap-2.5">
							Explore Browser Guard <ArrowRight className="h-4 w-4" />
						</span>
					</Link>
					<Link
						to="/products"
						className="yp-card-lift group flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-7 sm:p-8"
					>
						<div className="flex items-center justify-between">
							<div className="flex size-10 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
								<Zap className="h-5 w-5" />
							</div>
							<span className="font-mono text-xs font-semibold tracking-wide text-slate-400">02</span>
						</div>
						<h3 className="mt-4 text-xl font-semibold text-[#0b1b3a]">Universal Gateway</h3>
						<p className="mt-2 text-sm leading-relaxed text-slate-600">
							OpenAI-compatible proxy with semantic caching, virtual keys, and automatic model failover.
						</p>
						<span className="mt-auto inline-flex items-center gap-1.5 pt-6 text-sm font-semibold text-[#2f6bff] transition-all duration-200 group-hover:gap-2.5">
							Explore Universal Gateway <ArrowRight className="h-4 w-4" />
						</span>
					</Link>
				</div>
			</div>
		</section>
	);
}
