import { Link } from "@tanstack/react-router";
import { BookOpen, Check, Copy, Terminal } from "lucide-react";
import { Fragment, useState, type ReactNode } from "react";
import { CODE_EXAMPLES } from "../landingData";
import { PageHero } from "./pageHero";
import { FinalCta } from "./finalCta";

type CodeLang = "python" | "node" | "curl";

const KEYWORDS = new Set(["from", "import", "const", "await", "new", "true", "false"]);
const TOKEN_REGEX =
	/("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|https?:\/\/[^\s"'\\]+|\s-[A-Za-z]+\b|\b(?:from|import|const|await|new|true|false|curl)\b|\b[a-zA-Z_][a-zA-Z0-9_]*(?=\s*=)|\b[a-zA-Z_][a-zA-Z0-9_]*(?=\s*:)|\b(?:OpenAI|print|console)\b)/g;

function highlightLine(line: string): ReactNode {
	if (!line) return " ";
	const parts: ReactNode[] = [];
	let lastIndex = 0;
	let match: RegExpExecArray | null;
	TOKEN_REGEX.lastIndex = 0;

	while ((match = TOKEN_REGEX.exec(line)) !== null) {
		if (match.index > lastIndex) {
			parts.push(line.slice(lastIndex, match.index));
		}
		const token = match[0];
		let cls = "text-slate-200";
		if (token.startsWith('"') || token.startsWith("'")) {
			cls = "text-emerald-300";
		} else if (token.startsWith("http")) {
			cls = "text-sky-300 underline decoration-sky-400/30 underline-offset-2";
		} else if (token.trimStart().startsWith("-")) {
			cls = "text-amber-300";
		} else if (KEYWORDS.has(token) || token === "curl") {
			cls = "text-sky-400 font-medium";
		} else if (token === "OpenAI" || token === "print" || token === "console") {
			cls = "text-indigo-300";
		} else {
			cls = "text-amber-200";
		}
		parts.push(
			<span key={`${match.index}-${token}`} className={cls}>
				{token}
			</span>,
		);
		lastIndex = TOKEN_REGEX.lastIndex;
	}

	if (lastIndex < line.length) {
		parts.push(line.slice(lastIndex));
	}

	return <Fragment>{parts}</Fragment>;
}

export function DevelopersFull() {
	const [codeTab, setCodeTab] = useState<CodeLang>("python");
	const [copiedCode, setCopiedCode] = useState(false);

	const handleCopyCode = (text: string) => {
		navigator.clipboard?.writeText(text).catch(() => {});
		setCopiedCode(true);
		setTimeout(() => setCopiedCode(false), 2000);
	};

	const lines = CODE_EXAMPLES[codeTab].split("\n");

	return (
		<>
			<PageHero
				wave="developers"
				eyebrow="Developers"
				title="One line to route every model"
				subtitle="Keep your existing OpenAI SDK. Point your base URL at the gateway to turn on caching, spending limits, and automatic failover."
			/>
			<section className="bg-white px-5 py-12 sm:px-6 lg:px-10 lg:py-14">
				<div className="mx-auto grid max-w-[1440px] items-start gap-8 lg:grid-cols-[0.95fr_1.15fr] lg:items-center lg:gap-12">
					<div>
						<p className="inline-flex items-center gap-2 text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">
							<Terminal className="h-3.5 w-3.5" />
							Quickstart
						</p>
						<h2 className="mt-2 text-xl font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-2xl">
							Start routing in under two minutes
						</h2>
						<p className="mt-2.5 max-w-lg text-sm leading-relaxed text-slate-600">
							No new SDKs or code rewrites needed. Update your base URL and API key to route requests safely across any supported provider.
						</p>
						<ul className="mt-5 space-y-2.5">
							{[
								"Works out of the box with Python, Node.js, Go, LangChain, and cURL",
								"Keep your existing OpenAI client and request format",
								"Automatic failover across OpenAI, Anthropic, Gemini, and DeepSeek",
							].map((item) => (
								<li key={item} className="flex items-start gap-2.5 text-sm text-slate-700">
									<Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
									<span>{item}</span>
								</li>
							))}
						</ul>
						<div className="mt-6 flex flex-wrap gap-3">
							<a
								href="https://platform.openai.com/docs/api-reference"
								target="_blank"
								rel="noreferrer"
								className="yp-btn yp-btn-secondary"
							>
								<BookOpen className="h-4 w-4 text-[#2f6bff]" />
								OpenAPI reference
							</a>
							<Link to="/signup" className="yp-btn yp-btn-primary yp-btn-shine">
								Get API access
							</Link>
						</div>
					</div>

					<div className="yp-code-block min-w-0 overflow-hidden rounded-2xl border border-[#1e293b]">
						<div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 bg-[#162033] px-4 py-3">
							<div className="flex min-w-0 items-center gap-2">
								<div className="flex items-center gap-1.5" aria-hidden>
									<span className="size-2.5 rounded-full bg-rose-400/80" />
									<span className="size-2.5 rounded-full bg-amber-400/80" />
									<span className="size-2.5 rounded-full bg-emerald-400/80" />
								</div>
								<div className="ml-2 flex items-center gap-1 rounded-lg bg-[#0b1220]/70 p-1">
									{(["python", "node", "curl"] as const).map((tab) => {
										const active = codeTab === tab;
										return (
											<button
												key={tab}
												type="button"
												onClick={() => setCodeTab(tab)}
												aria-pressed={active}
												className={`cursor-pointer rounded-md px-2.5 py-1 text-xs font-semibold transition-all duration-150 ${
													active
														? "bg-[#2f6bff] text-white shadow-sm"
														: "text-slate-400 hover:bg-white/5 hover:text-slate-100"
												}`}
											>
												{tab === "node" ? "Node.js" : tab === "curl" ? "cURL" : "Python"}
											</button>
										);
									})}
								</div>
							</div>
							<button
								type="button"
								onClick={() => handleCopyCode(CODE_EXAMPLES[codeTab])}
								className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 font-mono text-xs font-medium transition-all duration-150 ${
									copiedCode
										? "border-emerald-400/40 bg-emerald-500/15 text-emerald-300"
										: "border-white/10 bg-white/[0.06] text-slate-300 hover:border-white/25 hover:bg-white/10 hover:text-white"
								}`}
							>
								{copiedCode ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
								{copiedCode ? "Copied!" : "Copy"}
							</button>
						</div>
						<div className="overflow-x-auto px-4 py-5 sm:px-5">
							<pre className="font-mono text-[13px] leading-6 text-slate-200">
								<code>
									{lines.map((line, idx) => (
										<div key={`${codeTab}-${idx}`} className="flex">
											<span className="mr-4 inline-block w-6 shrink-0 select-none text-right text-slate-600">
												{idx + 1}
											</span>
											<span className="min-w-0 whitespace-pre">{highlightLine(line)}</span>
										</div>
									))}
								</code>
							</pre>
						</div>
					</div>
				</div>
			</section>
			<FinalCta />
		</>
	);
}
