import { KeyRound, ShieldCheck, Waypoints } from "lucide-react";

const STEPS = [
	{
		n: "01",
		icon: ShieldCheck,
		title: "Install Browser Guard",
		text: "Roll out silent agents across macOS and Windows fleets. Employee AI tools stay usable — secrets and PII do not leave the perimeter.",
	},
	{
		n: "02",
		icon: Waypoints,
		title: "Route via Universal Gateway",
		text: "Point SDKs at one OpenAI-compatible base URL. Caching, quotas, and failover activate without rewriting application code.",
	},
	{
		n: "03",
		icon: KeyRound,
		title: "Govern in Control Plane",
		text: "Virtual keys, policies, and live audit trails give security and platform teams one place to run the AI estate.",
	},
];

export function HowItWorks() {
	return (
		<section className="border-y border-[#e4ebf5] bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="max-w-3xl">
					<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">How it works</p>
					<h2 className="mt-2.5 text-[1.75rem] font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.2rem]">
						Secure endpoints. Govern model calls.
					</h2>
					<p className="mt-2.5 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
						Three steps from unprotected AI usage to a single enterprise control plane.
					</p>
				</div>

				<div className="mt-8 grid gap-4 lg:grid-cols-3 lg:gap-5">
					{STEPS.map((step, i) => (
						<div
							key={step.n}
							className="relative overflow-hidden rounded-2xl border border-[#e4ebf5] bg-[#f8fafc] p-6 transition-shadow hover:shadow-[0_16px_40px_rgba(15,23,42,0.05)]"
						>
							{i < STEPS.length - 1 ? (
								<div className="pointer-events-none absolute top-10 right-[-12px] z-10 hidden h-px w-6 bg-[#d5deed] lg:block" />
							) : null}
							<div className="flex items-center justify-between">
								<div className="flex size-11 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
									<step.icon className="h-5 w-5" />
								</div>
								<span className="yp-display text-sm font-semibold text-slate-300">{step.n}</span>
							</div>
							<h3 className="mt-5 text-[15px] font-semibold text-[#0b1b3a]">{step.title}</h3>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{step.text}</p>
						</div>
					))}
				</div>
			</div>
		</section>
	);
}
