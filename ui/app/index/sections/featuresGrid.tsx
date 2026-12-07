import { BarChart3, Layers, Lock, Shield } from "lucide-react";

const FEATURES = [
	{
		icon: Shield,
		title: "Policy enforcement",
		text: "Block secrets and PII before prompts leave the perimeter.",
	},
	{
		icon: Lock,
		title: "Endpoint DLP",
		text: "Protect ChatGPT, Claude, Gemini, and custom AI portals.",
	},
	{
		icon: Layers,
		title: "Budget control",
		text: "Virtual keys, spend caps, and semantic caching.",
	},
	{
		icon: BarChart3,
		title: "Unified audit",
		text: "Prompts, tokens, latency, and policy events in one place.",
	},
];

export function FeaturesGrid() {
	return (
		<section className="bg-white px-5 py-20 sm:px-6 lg:px-10 lg:py-24">
			<div className="mx-auto max-w-[1200px]">
				<div className="mx-auto max-w-2xl text-center">
					<p className="text-[13px] font-semibold tracking-[0.16em] text-[#2f6bff] uppercase">Capabilities</p>
					<h2 className="mt-4 text-[2rem] font-semibold tracking-[-0.035em] text-[#0a1628] sm:text-[2.45rem]">
						Everything you need. Nothing extra.
					</h2>
				</div>

				<div className="mt-14 grid gap-10 sm:grid-cols-2 lg:grid-cols-4">
					{FEATURES.map((f) => (
						<div key={f.title} className="text-center sm:text-left">
							<div className="mx-auto inline-flex size-11 items-center justify-center rounded-xl bg-[#0a1628] text-white sm:mx-0">
								<f.icon className="h-5 w-5" />
							</div>
							<h3 className="mt-5 text-base font-semibold text-[#0a1628] sm:text-[17px]">{f.title}</h3>
							<p className="mt-2.5 text-[15px] leading-relaxed text-slate-500">{f.text}</p>
						</div>
					))}
				</div>
			</div>
		</section>
	);
}
