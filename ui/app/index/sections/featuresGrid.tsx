import { BarChart3, Layers, Lock, Shield } from "lucide-react";

const FEATURES = [
	{
		icon: Shield,
		title: "Policy enforcement",
		text: "Block secrets and sensitive customer data before prompts leave your network.",
	},
	{
		icon: Lock,
		title: "Endpoint protection",
		text: "Safeguard ChatGPT, Claude, Gemini, and custom internal AI tools.",
	},
	{
		icon: Layers,
		title: "Budget control",
		text: "Manage virtual keys, team spending limits, and semantic caching.",
	},
	{
		icon: BarChart3,
		title: "Unified audit",
		text: "Track prompts, token usage, latency, and policy events in one dashboard.",
	},
];

export function FeaturesGrid() {
	return (
		<section className="bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="mx-auto max-w-2xl text-center">
					<p className="text-[12px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Capabilities</p>
					<h2 className="mt-3 text-[1.85rem] font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[2.3rem]">
						Everything you need. Nothing extra.
					</h2>
				</div>

				<div className="mt-10 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
					{FEATURES.map((f) => (
						<div
							key={f.title}
							className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-6 text-left"
						>
							<div className="inline-flex size-10 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
								<f.icon className="h-5 w-5" />
							</div>
							<h3 className="mt-4 text-base font-semibold text-[#0b1b3a]">{f.title}</h3>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{f.text}</p>
						</div>
					))}
				</div>
			</div>
		</section>
	);
}
