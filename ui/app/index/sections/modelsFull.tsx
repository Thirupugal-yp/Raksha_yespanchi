import { Key, RefreshCw, Code2, CheckCircle2 } from "lucide-react";
import { useMemo, useState } from "react";
import { SUPPORTED_MODELS } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

const BENEFITS = [
	{
		icon: Key,
		title: "One virtual key",
		text: "Every provider on the same key. No per-model consoles to manage or rotate.",
		points: ["Team and service scoped keys", "Hard spend limits per key"],
	},
	{
		icon: RefreshCw,
		title: "Automatic failover",
		text: "If a model is unavailable, traffic moves to the next provider in your chain.",
		points: ["Cross-provider chains", "Keep apps online during outages"],
	},
	{
		icon: Code2,
		title: "Same SDK",
		text: "Keep the OpenAI client you already use. Change only the base URL.",
		points: ["Python, Node, Go, cURL", "No application rewrite"],
	},
];

const FILTERS = ["All", "OpenAI", "Anthropic", "Google", "DeepSeek", "Meta", "Mistral"] as const;

export function ModelsFull() {
	const [filter, setFilter] = useState<(typeof FILTERS)[number]>("All");
	const models = useMemo(
		() => (filter === "All" ? SUPPORTED_MODELS : SUPPORTED_MODELS.filter((m) => m.provider === filter)),
		[filter],
	);

	return (
		<>
			<PageHero
				eyebrow="Models"
				title="One gateway. Every model."
				subtitle="The same API key reaches each provider — no separate console per model."
			/>

			<section className="border-b border-[#e4ebf5] bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto max-w-[1440px]">
					<div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
						<div className="max-w-2xl">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Providers</p>
							<h2 className="mt-2 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
								Supported model families
							</h2>
						</div>
						<div className="flex flex-wrap gap-1.5">
							{FILTERS.map((f) => (
								<button
									key={f}
									type="button"
									onClick={() => setFilter(f)}
									className={`rounded-full px-3 py-1.5 text-xs font-semibold transition-colors ${
										filter === f ? "bg-[#2f6bff] text-white" : "bg-[#eef3fb] text-slate-600 hover:bg-[#e4ebf5]"
									}`}
								>
									{f}
								</button>
							))}
						</div>
					</div>
					<div className="mt-7 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
						{models.map((m) => (
							<div
								key={m.name}
								className="yp-card-lift flex h-full flex-col rounded-xl border border-[#e4ebf5] bg-[#f8fafc] px-5 py-5"
							>
								<div className="flex items-center justify-between gap-2">
									<h3 className="text-sm font-semibold text-[#0b1b3a]">{m.name}</h3>
									<span className="rounded-md bg-white px-2 py-0.5 text-[10px] font-semibold tracking-wide text-slate-400 uppercase">
										{m.provider}
									</span>
								</div>
								<p className="mt-1 text-[11px] font-medium text-[#2f6bff]">{m.modality}</p>
								<p className="mt-1.5 text-sm leading-relaxed text-slate-600">{m.note}</p>
							</div>
						))}
					</div>
				</div>
			</section>

			<section className="border-b border-[#e4ebf5] bg-[#eef3fb] px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
				<div className="mx-auto max-w-[1440px]">
					<div className="max-w-2xl">
						<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Why it matters</p>
						<h2 className="mt-2 text-2xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[1.85rem]">
							One API surface for every provider
						</h2>
						<p className="mt-3 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
							Stop juggling provider consoles. Govern models, spend, and failover from a single control plane.
						</p>
					</div>
					<div className="mt-8 grid gap-5 md:grid-cols-3">
						{BENEFITS.map((item) => (
							<article
								key={item.title}
								className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-white p-6 shadow-[0_14px_36px_rgba(15,23,42,0.05)]"
							>
								<div className="flex size-11 items-center justify-center rounded-xl bg-[#eaf0ff] text-[#2f6bff]">
									<item.icon className="h-5 w-5" />
								</div>
								<h3 className="mt-4 text-base font-semibold text-[#0b1b3a]">{item.title}</h3>
								<p className="mt-2 text-sm leading-relaxed text-slate-600">{item.text}</p>
								<ul className="mt-4 space-y-2 border-t border-[#eef2f8] pt-4">
									{item.points.map((point) => (
										<li key={point} className="flex items-start gap-2 text-sm text-slate-700">
											<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
											{point}
										</li>
									))}
								</ul>
							</article>
						))}
					</div>
				</div>
			</section>

			<FinalCta />
		</>
	);
}
