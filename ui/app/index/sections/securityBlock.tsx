import { Link } from "@tanstack/react-router";
import { ArrowRight, FileText, ShieldCheck } from "lucide-react";
import { COMPLIANCE_ITEMS } from "../landingData";

export function SecurityBlock({ compact = false }: { compact?: boolean }) {
	return (
		<section className={`border-b border-[#e4ebf5] ${compact ? "bg-white" : "bg-[#f8fafc]"} px-5 py-14 sm:px-6 lg:px-10 lg:py-16`}>
			<div className="mx-auto max-w-[1440px]">
				<div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
					<div className="max-w-2xl">
						<p className="inline-flex items-center gap-2 text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">
							<ShieldCheck className="h-3.5 w-3.5" />
							Security & compliance
						</p>
						<h2 className="mt-2 text-2xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[1.85rem]">
							Enterprise controls without slowing developers
						</h2>
						<p className="mt-2 text-sm leading-relaxed text-slate-600">
							Designed for security reviews, regulated data, and private deployment — with an OpenAI-compatible developer experience.
						</p>
					</div>
					<div className="flex flex-wrap gap-2">
						<a
							href="/yp-raksha-security-overview.pdf"
							className="inline-flex h-10 items-center gap-2 rounded-xl border border-[#d5deed] bg-white px-4 text-sm font-semibold text-[#0b1b3a]"
							onClick={(e) => e.preventDefault()}
							title="Ask sales for the security pack"
						>
							<FileText className="h-4 w-4 text-[#2f6bff]" />
							Security one-pager
						</a>
						<Link
							to="/security"
							className="inline-flex h-10 items-center gap-1.5 rounded-xl bg-[#0b1b3a] px-4 text-sm font-semibold text-white hover:bg-[#152a4d]"
						>
							Security details <ArrowRight className="h-3.5 w-3.5" />
						</Link>
					</div>
				</div>

				<div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
					{COMPLIANCE_ITEMS.map((item) => (
						<div key={item.title} className="yp-card-lift rounded-2xl border border-[#d5deed] bg-white p-5">
							<div className="text-sm font-semibold text-[#0b1b3a]">{item.title}</div>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{item.text}</p>
						</div>
					))}
				</div>

				<div className="mt-6 inline-flex items-center gap-2 rounded-full border border-[#d5deed] bg-white px-3 py-1.5 text-[11px] font-medium text-slate-500">
					<span className="size-1.5 rounded-full bg-emerald-500" />
					99.99% availability target · status available on request
				</div>
			</div>
		</section>
	);
}
