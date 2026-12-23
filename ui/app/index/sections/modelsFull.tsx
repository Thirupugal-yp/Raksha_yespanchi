import { Key, RefreshCw, Code2 } from "lucide-react";
import { useMemo, useState } from "react";
import { SUPPORTED_MODELS } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

const BENEFITS = [
	{
		icon: Key,
		title: "One virtual key",
		text: "Access every AI provider using one key instead of juggling separate consoles.",
	},
	{
		icon: RefreshCw,
		title: "Automatic failover",
		text: "Traffic automatically shifts to a backup provider if one experiences an outage.",
	},
	{
		icon: Code2,
		title: "Same SDK",
		text: "Keep using your OpenAI client library—just update the base URL.",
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
				wave="models"
				eyebrow="Models"
				title="One gateway. Every model."
				subtitle="Reach all major AI providers through a single API key and unified control plane."
			/>

			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto max-w-[1440px]">
					<div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
						<div className="max-w-2xl">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Providers</p>
							<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
								Supported model families
							</h2>
						</div>
						<div className="flex flex-wrap gap-2" role="group" aria-label="Filter models by provider">
							{FILTERS.map((f) => (
								<button
									key={f}
									type="button"
									onClick={() => setFilter(f)}
									aria-pressed={filter === f}
									className="yp-model-filter rounded-full px-3.5 py-1.5 text-xs font-semibold"
								>
									{f}
								</button>
							))}
						</div>
					</div>

					<div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
						{models.map((m) => (
							<article
								key={m.name}
								className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-5"
							>
								<div className="flex items-center justify-between gap-2">
									<h3 className="text-base font-semibold text-[#0b1b3a]">{m.name}</h3>
									<span className="rounded-md border border-[#e3ebf8] bg-white px-2 py-0.5 text-[10px] font-semibold tracking-wide text-slate-500 uppercase">
										{m.provider}
									</span>
								</div>
								<p className="mt-1.5 text-xs font-semibold text-[#2f6bff]">{m.modality}</p>
								<p className="mt-2 text-sm leading-relaxed text-slate-600">{m.note}</p>
							</article>
						))}
					</div>

					<div className="mt-8 grid gap-4 border-t border-[#e4ebf5] pt-6 md:grid-cols-3">
						{BENEFITS.map((item) => (
							<div key={item.title} className="flex items-start gap-3">
								<div className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-[#eaf0ff] text-[#2f6bff]">
									<item.icon className="h-4 w-4" />
								</div>
								<div className="min-w-0">
									<p className="text-sm font-semibold text-[#0b1b3a]">{item.title}</p>
									<p className="mt-0.5 text-xs leading-relaxed text-slate-600">{item.text}</p>
								</div>
							</div>
						))}
					</div>
				</div>
			</section>

			<FinalCta />
		</>
	);
}
