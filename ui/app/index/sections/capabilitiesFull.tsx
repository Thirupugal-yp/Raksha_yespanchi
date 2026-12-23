import { Activity, Cpu, Key, Laptop, Layers, Lock } from "lucide-react";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

const FEATURES = [
	{
		icon: Lock,
		title: "Real-time redaction",
		desc: "Automatically mask API keys, passwords, customer details, and source code before requests leave your network.",
	},
	{
		icon: Layers,
		title: "Semantic caching",
		desc: "Serve repeat and similar prompts in under 10 ms without paying for duplicate model calls.",
	},
	{
		icon: Key,
		title: "Virtual keys & quotas",
		desc: "Create scoped API keys for each team or app with strict monthly spending caps.",
	},
	{
		icon: Activity,
		title: "Audit & tracing",
		desc: "View prompt metadata, token usage, latency, and security alerts in one searchable log.",
	},
	{
		icon: Laptop,
		title: "Cross-platform agents",
		desc: "Roll out lightweight macOS and Windows agents silently using your existing device management tools.",
	},
	{
		icon: Cpu,
		title: "Model fallbacks",
		desc: "Automatically switch to backup providers when a model experiences downtime or rate limits.",
	},
];

export function CapabilitiesFull() {
	return (
		<>
			<PageHero
				wave="capabilities"
				eyebrow="Capabilities"
				title="Enterprise-ready from day one"
				subtitle="Strong security, predictable AI spending, and fast developer workflows in one platform."
			/>
			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto max-w-[1440px]">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Platform</p>
						<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
							Built for security and engineering teams
						</h2>
					</div>
					<div className="mt-6 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
						{FEATURES.map((feature) => (
							<article
								key={feature.title}
								className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-6"
							>
								<div className="flex size-10 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
									<feature.icon className="h-5 w-5" />
								</div>
								<h3 className="mt-4 text-base font-semibold text-[#0b1b3a]">{feature.title}</h3>
								<p className="mt-2 text-sm leading-relaxed text-slate-600">{feature.desc}</p>
							</article>
						))}
					</div>
				</div>
			</section>
			<FinalCta />
		</>
	);
}
