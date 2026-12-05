import { Cloud, Lock, Server } from "lucide-react";

const CHIPS = [
	{ icon: Lock, title: "SOC 2 ready", text: "Controls designed for enterprise security reviews." },
	{ icon: Cloud, title: "HIPAA & GDPR", text: "Data-handling patterns for regulated workloads." },
	{ icon: Server, title: "On-prem or cloud", text: "Deploy in your VPC, Kubernetes, or air-gapped metal." },
];

export function TrustSection() {
	return (
		<section className="border-b border-[#e4ebf5] bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
			<div className="mx-auto max-w-[1440px]">
				<div className="yp-glass relative overflow-hidden rounded-[1.35rem] px-6 py-10 sm:px-10 sm:py-12">
					<div className="pointer-events-none absolute -right-10 -top-10 h-40 w-40 rounded-full bg-[#9ec0ff]/30 blur-3xl" />
					<div className="relative grid gap-8 lg:grid-cols-[1fr_1.2fr] lg:items-center">
						<div>
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Trust</p>
							<h2 className="mt-3 text-2xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[2rem]">
								Built for security and platform teams
							</h2>
							<p className="mt-3 max-w-md text-sm leading-relaxed text-slate-600">
								YP-RAKSHA ships the compliance posture and deployment flexibility enterprises expect — without slowing developers.
							</p>
						</div>
						<div className="grid gap-3 sm:grid-cols-3">
							{CHIPS.map((chip) => (
								<div key={chip.title} className="rounded-2xl border border-[#e4ebf5] bg-white/80 px-4 py-4">
									<div className="flex size-9 items-center justify-center rounded-lg bg-[#eaf0ff] text-[#2f6bff]">
										<chip.icon className="h-4 w-4" />
									</div>
									<div className="mt-3 text-sm font-semibold text-[#0b1b3a]">{chip.title}</div>
									<p className="mt-1 text-xs leading-relaxed text-slate-500">{chip.text}</p>
								</div>
							))}
						</div>
					</div>
				</div>
			</div>
		</section>
	);
}
