import { Key, RefreshCw, Code2 } from "lucide-react";
import { useMemo, useState } from "react";
import { SUPPORTED_MODELS } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

const BENEFITS = [
	{
		icon: Key,
		title: "One virtual key",
		text: "Every provider on the same key — no per-model consoles.",
	},
	{
		icon: RefreshCw,
		title: "Automatic failover",
		text: "Traffic moves to the next provider if one goes down.",
	},
	{
		icon: Code2,
		title: "Same SDK",
		text: "Keep your OpenAI client. Change only the base URL.",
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
				subtitle="The same API key reaches each provider — no separate console per model."
			/>

			<section className="bg-white px-5 py-8 sm:px-6 lg:px-10 lg:py-10">
				<div className="mx-auto max-w-[1440px]">
					<div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
						<div className="max-w-2xl">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Providers</p>
							<h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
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

					<div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
						{models.map((m) => (
							<div
								key={m.name}
								className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-4"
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

					{/* Compact row inside same white section — no mid-cut colored band */}
					<div className="mt-6 grid gap-3 border-t border-[#e4ebf5] pt-5 md:grid-cols-3">
						{BENEFITS.map((item) => (
							<div key={item.title} className="flex items-start gap-2.5">
								<div className="flex size-7 shrink-0 items-center justify-center rounded-md bg-[#eaf0ff] text-[#2f6bff]">
									<item.icon className="h-3.5 w-3.5" />
								</div>
								<div className="min-w-0">
									<p className="text-[13px] font-semibold text-[#0b1b3a]">{item.title}</p>
									<p className="mt-0.5 text-[12px] leading-snug text-slate-500">{item.text}</p>
								</div>
							</div>
						))}
					</div>
				</div>
			</section>

			<div className="h-8 bg-white sm:h-10" aria-hidden />
			<FinalCta />
		</>
	);
}
