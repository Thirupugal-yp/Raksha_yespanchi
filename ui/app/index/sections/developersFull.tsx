import { Link } from "@tanstack/react-router";
import { BookOpen, Check, Copy, Terminal } from "lucide-react";
import { useState } from "react";
import { CODE_EXAMPLES } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

export function DevelopersFull() {
	const [codeTab, setCodeTab] = useState<"python" | "curl" | "node">("python");
	const [copiedCode, setCopiedCode] = useState(false);

	const handleCopyCode = (text: string) => {
		navigator.clipboard.writeText(text);
		setCopiedCode(true);
		setTimeout(() => setCopiedCode(false), 2000);
	};

	return (
		<>
			<PageHero
				eyebrow="Developers"
				title="One line to route every model"
				subtitle="OpenAI-compatible. Point your base URL at the gateway to unlock caching, quotas, and multi-model failover — without SDK rewrites."
			/>
			<section className="border-b border-[#e4ebf5] bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
				<div className="mx-auto grid max-w-[1440px] items-start gap-8 lg:grid-cols-2 lg:items-center lg:gap-12">
					<div>
						<p className="inline-flex items-center gap-2 text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">
							<Terminal className="h-3.5 w-3.5" />
							Quickstart
						</p>
						<ul className="mt-6 space-y-2.5">
							{[
								"Works with Python, Node.js, Go, LangChain, and cURL",
								"No SDK changes required",
								"Failover across OpenAI, Anthropic, Gemini, and DeepSeek",
							].map((item) => (
								<li key={item} className="flex items-center gap-2 text-sm text-slate-700">
									<Check className="h-4 w-4 shrink-0 text-emerald-600" />
									{item}
								</li>
							))}
						</ul>
						<div className="mt-6 flex flex-wrap gap-2">
							<a
								href="https://platform.openai.com/docs/api-reference"
								target="_blank"
								rel="noreferrer"
								className="inline-flex h-10 items-center gap-2 rounded-xl border border-[#d5deed] bg-white px-4 text-sm font-semibold text-[#0b1b3a] hover:border-[#2f6bff]/40"
							>
								<BookOpen className="h-4 w-4 text-[#2f6bff]" />
								OpenAPI-compatible reference
							</a>
							<Link
								to="/signup"
								className="inline-flex h-10 items-center rounded-xl bg-[#2f6bff] px-4 text-sm font-semibold text-white hover:bg-[#2457d6]"
							>
								Get API access
							</Link>
						</div>
					</div>

					<div className="min-w-0 overflow-hidden rounded-2xl border border-[#152033] bg-[#070d18] shadow-[0_28px_60px_rgba(7,13,24,0.28)]">
						<div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-[#0e1728] px-4 py-3">
							<div className="flex min-w-0 items-center gap-1.5">
								<div className="size-2.5 shrink-0 rounded-full bg-red-400/80" />
								<div className="size-2.5 shrink-0 rounded-full bg-amber-400/80" />
								<div className="size-2.5 shrink-0 rounded-full bg-emerald-400/80" />
								<div className="ml-3 flex gap-1">
									{(["python", "node", "curl"] as const).map((tab) => (
										<button
											key={tab}
											type="button"
											onClick={() => setCodeTab(tab)}
											className={`rounded-md px-2.5 py-1 text-xs font-semibold transition-colors ${
												codeTab === tab ? "bg-white/12 text-white" : "text-slate-400 hover:text-white"
											}`}
										>
											{tab === "node" ? "Node.js" : tab === "curl" ? "cURL" : "Python"}
										</button>
									))}
								</div>
							</div>
							<button
								type="button"
								onClick={() => handleCopyCode(CODE_EXAMPLES[codeTab])}
								className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 font-mono text-xs text-slate-300 hover:bg-white/8 hover:text-white"
							>
								{copiedCode ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
								{copiedCode ? "Copied" : "Copy"}
							</button>
						</div>
						<pre className="max-h-[280px] overflow-auto bg-[#05080f] p-5 font-mono text-xs leading-relaxed whitespace-pre text-slate-300">
							{CODE_EXAMPLES[codeTab]}
						</pre>
					</div>
				</div>
			</section>
			<FinalCta />
		</>
	);
}
