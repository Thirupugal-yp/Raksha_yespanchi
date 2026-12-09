import { Link } from "@tanstack/react-router";
import { CheckCircle2, FileText, Network, Server } from "lucide-react";
import { SECURITY_CONTACT_EMAIL } from "@/lib/constants/config";
import { COMPLIANCE_ITEMS } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function SecurityFull() {
	return (
		<>
			<PageHero
				wave="security"
				eyebrow="Security"
				title="Controls built for enterprise reviews"
				subtitle="Redaction, audit, residency options, and private deployment — ready for security and compliance stakeholders."
			/>

			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto grid max-w-[1440px] gap-4 sm:grid-cols-2">
					{COMPLIANCE_ITEMS.map((item) => (
						<div key={item.title} className="rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-6">
							<h2 className="text-base font-semibold text-[#0b1b3a]">{item.title}</h2>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{item.text}</p>
						</div>
					))}
				</div>
			</section>

			<section className="border-t border-[#e4ebf5] bg-[#eef3fb] px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto grid max-w-[1440px] gap-8 lg:grid-cols-2 lg:items-center">
					<div>
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Architecture</p>
						<h2 className="mt-2 text-2xl font-semibold text-[#0b1b3a]">How data stays in your perimeter</h2>
						<ul className="mt-5 space-y-3">
							{[
								"Browser Guard inspects AI destinations on the endpoint before egress",
								"Gateway terminates model traffic in your VPC or on-prem cluster",
								"Policies, virtual keys, and audit logs live in the control plane",
								"Optional air-gapped installs with no outbound telemetry",
							].map((line) => (
								<li key={line} className="flex items-start gap-2 text-sm text-slate-700">
									<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
									{line}
								</li>
							))}
						</ul>
					</div>
					<div className="rounded-2xl border border-[#d5deed] bg-white p-6 shadow-sm">
						<div className="flex items-center gap-3 rounded-xl border border-[#e4ebf5] bg-[#f8fafc] px-4 py-3">
							<Network className="h-5 w-5 text-[#2f6bff]" />
							<div>
								<div className="text-sm font-semibold text-[#0b1b3a]">Employee devices</div>
								<div className="text-xs text-slate-500">Browser Guard agents</div>
							</div>
						</div>
						<div className="my-3 flex justify-center text-xs font-semibold tracking-wide text-slate-400 uppercase">↓ inspected</div>
						<div className="flex items-center gap-3 rounded-xl border border-[#e4ebf5] bg-[#f8fafc] px-4 py-3">
							<Server className="h-5 w-5 text-[#2f6bff]" />
							<div>
								<div className="text-sm font-semibold text-[#0b1b3a]">Control plane / Gateway</div>
								<div className="text-xs text-slate-500">Policy, cache, virtual keys, audit</div>
							</div>
						</div>
						<div className="my-3 flex justify-center text-xs font-semibold tracking-wide text-slate-400 uppercase">↓ governed</div>
						<div className="rounded-xl border border-[#d5deed] bg-[#0b1b3a] px-4 py-3 text-sm font-semibold text-white">
							LLM providers & internal models
						</div>
					</div>
				</div>
			</section>

			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto flex max-w-[1440px] flex-col gap-4 rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-6 sm:flex-row sm:items-center sm:justify-between">
					<div>
						<div className="text-sm font-semibold text-[#0b1b3a]">Request the security pack</div>
						<p className="mt-1 text-sm text-slate-600">Architecture diagram, control mapping, and deployment checklist.</p>
					</div>
					<div className="flex flex-wrap gap-2.5">
						{SECURITY_CONTACT_EMAIL ? (
							<a
								href={`mailto:${SECURITY_CONTACT_EMAIL}?subject=Security%20pack%20request`}
								className="yp-btn yp-btn-secondary"
							>
								<FileText className="h-4 w-4 text-[#2f6bff]" />
								Email security
							</a>
						) : null}
						<Link to="/book-demo" className="yp-btn yp-btn-primary">
							Book review call
						</Link>
					</div>
				</div>
			</section>

			<div className="h-8 bg-white sm:h-10" aria-hidden />
			<FinalCta />
		</>
	);
}
