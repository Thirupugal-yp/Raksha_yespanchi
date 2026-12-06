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
		<section className="border-b border-[#e4ebf5] bg-[#f8fafc] px-5 py-12 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="max-w-3xl">
					<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">How it works</p>
					<h2 className="mt-2.5 text-[1.75rem] font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.2rem]">
						Three steps to one control plane
					</h2>
					<p className="mt-2.5 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
						From unprotected AI usage to governed endpoints and production model traffic.
					</p>
				</div>

				<div className="mt-8 grid gap-px overflow-hidden border border-[#d5deed] bg-[#d5deed] lg:grid-cols-3">
					{STEPS.map((step) => (
						<div key={step.n} className="bg-white p-6 sm:p-7">
							<div className="flex items-center justify-between">
								<div className="flex size-10 items-center justify-center bg-[#eaf0ff] text-[#2f6bff]">
									<step.icon className="h-4 w-4" />
								</div>
								<span className="font-mono text-sm font-semibold text-slate-300">{step.n}</span>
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
