import { Activity, Cpu, Key, Laptop, Layers, Lock } from "lucide-react";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

const FEATURES = [
	{ icon: Lock, title: "In-flight redaction", desc: "Credentials, PII, and source code sanitized before requests leave your perimeter." },
	{ icon: Layers, title: "Semantic caching", desc: "Equivalent prompts answered in under 10 ms at zero token cost." },
	{ icon: Key, title: "Virtual keys & quotas", desc: "Scoped keys for teams and services with hard spend limits." },
	{ icon: Activity, title: "Audit & tracing", desc: "Prompt metadata, tokens, latency, and policy events in one place." },
	{ icon: Laptop, title: "Cross-platform agents", desc: "Silent macOS and Windows installers for existing MDM fleets." },
	{ icon: Cpu, title: "Model fallbacks", desc: "Automatic failover chains keep apps online during provider outages." },
];

export function CapabilitiesFull() {
	return (
		<>
			<PageHero
				wave="capabilities"
				eyebrow="Capabilities"
				title="Enterprise-ready from day one"
				subtitle="Security, spend control, and developer velocity in a single platform."
			/>
			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto grid max-w-[1440px] gap-4 sm:grid-cols-2 lg:grid-cols-3">
					{FEATURES.map((feature) => (
						<div
							key={feature.title}
							className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-5"
						>
							<div className="flex size-10 items-center justify-center rounded-lg bg-[#eaf0ff] text-[#2f6bff]">
								<feature.icon className="h-5 w-5" />
							</div>
							<h2 className="mt-4 text-[15px] font-semibold text-[#0b1b3a]">{feature.title}</h2>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{feature.desc}</p>
						</div>
					))}
				</div>
			</section>
			<div className="h-8 bg-white sm:h-10" aria-hidden />
			<FinalCta />
		</>
	);
}
