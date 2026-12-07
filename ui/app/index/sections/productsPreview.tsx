import { Link } from "@tanstack/react-router";
import { ArrowRight } from "lucide-react";

export function ProductsPreview() {
	return (
		<section className="bg-white px-5 py-20 sm:px-6 lg:px-10 lg:py-24">
			<div className="mx-auto max-w-[1200px]">
				<div className="mx-auto max-w-2xl text-center">
					<p className="text-[13px] font-semibold tracking-[0.16em] text-[#2f6bff] uppercase">Products</p>
					<h2 className="mt-4 text-[2rem] font-semibold tracking-[-0.035em] text-[#0a1628] sm:text-[2.45rem]">
						One perimeter. Two products.
					</h2>
				</div>

				<div className="mt-14 grid gap-px overflow-hidden rounded-2xl border border-[#e2e8f0] bg-[#e2e8f0] lg:grid-cols-2">
					<Link to="/products" className="group bg-white p-9 transition hover:bg-[#f8fafc] sm:p-12">
						<p className="font-mono text-[13px] font-semibold tracking-wide text-slate-300">01</p>
						<h3 className="mt-4 text-2xl font-semibold text-[#0a1628]">Browser Guard</h3>
						<p className="mt-3 text-[16px] leading-relaxed text-slate-500">
							Endpoint DLP for employee AI tools — ChatGPT, Claude, Gemini, Grok.
						</p>
						<span className="mt-7 inline-flex items-center gap-1.5 text-[15px] font-semibold text-[#2f6bff] transition group-hover:gap-2.5">
							Explore <ArrowRight className="h-4 w-4" />
						</span>
					</Link>
					<Link to="/products" className="group bg-white p-9 transition hover:bg-[#f8fafc] sm:p-12">
						<p className="font-mono text-[13px] font-semibold tracking-wide text-slate-300">02</p>
						<h3 className="mt-4 text-2xl font-semibold text-[#0a1628]">Universal Gateway</h3>
						<p className="mt-3 text-[16px] leading-relaxed text-slate-500">
							OpenAI-compatible proxy with caching, virtual keys, and failover.
						</p>
						<span className="mt-7 inline-flex items-center gap-1.5 text-[15px] font-semibold text-[#2f6bff] transition group-hover:gap-2.5">
							Explore <ArrowRight className="h-4 w-4" />
						</span>
					</Link>
				</div>
			</div>
		</section>
	);
}
