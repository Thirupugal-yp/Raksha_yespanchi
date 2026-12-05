import { Button } from "@/components/ui/button";
import { ArrowRight, Shield, Zap } from "lucide-react";
import { useNavigate } from "@tanstack/react-router";
import { LIVE_EVENTS } from "../landingData";
import { useLanding } from "../landingShell";

export function HeroSection() {
	const { isLoggedIn, openDemo, productName } = useLanding();
	const navigate = useNavigate();

	return (
		<section className="relative overflow-hidden">
			<div className="pointer-events-none absolute inset-0">
				<div className="absolute inset-x-0 top-0 h-[420px] bg-[radial-gradient(ellipse_90%_75%_at_50%_-12%,#c5d8ff_0%,rgba(243,246,251,0)_70%)]" />
				<div className="absolute left-[-10%] top-16 h-56 w-56 rounded-full bg-[#9ec0ff]/25 blur-3xl" />
				<div className="absolute right-[-8%] top-24 h-64 w-64 rounded-full bg-[#b9d4ff]/30 blur-3xl" />
			</div>

			<div className="relative mx-auto max-w-[1440px] px-5 pt-5 pb-0 sm:px-6 sm:pt-6 lg:px-10 lg:pt-7">
				<div className="mx-auto max-w-3xl text-center">
					<p className="yp-rise yp-display text-[11px] font-semibold tracking-[0.22em] text-[#2f6bff] uppercase sm:text-[12px]">
						{productName}
					</p>
					<h1 className="yp-rise-2 mt-2 text-[1.85rem] font-semibold tracking-[-0.045em] text-[#0b1b3a] sm:mt-2.5 sm:text-[2.45rem] lg:text-[3.05rem] lg:leading-[1.05]">
						Secure <span className="text-[#2f6bff]">every AI session.</span>
						<br />
						Govern <span className="text-[#2f6bff]">every model call.</span>
					</h1>
					<p className="yp-rise-3 mx-auto mt-2.5 max-w-xl text-[13px] leading-relaxed text-slate-600 sm:mt-3 sm:text-[15px]">
						Endpoint protection for employee AI tools, and a drop-in gateway for production LLMs — one control plane for both.
					</p>
					<div className="yp-rise-3 mt-4 flex flex-col items-center justify-center gap-2 sm:mt-5 sm:flex-row sm:gap-2.5">
						<button
							type="button"
							onClick={openDemo}
							className="yp-btn-shine inline-flex h-10 min-w-[160px] items-center justify-center gap-2 rounded-xl bg-[#2f6bff] px-5 text-sm font-semibold text-white shadow-[0_14px_34px_rgba(47,107,255,0.32)] transition hover:bg-[#2457d6] sm:h-11 sm:min-w-[172px] sm:px-6"
						>
							Schedule Demo
							<ArrowRight className="h-4 w-4" />
						</button>
						{isLoggedIn ? (
							<Button
								onClick={() => navigate({ to: "/workspace" })}
								className="h-10 min-w-[160px] rounded-xl border border-[#d0dae9] bg-white/90 px-5 text-sm font-semibold text-[#0b1b3a] shadow-sm backdrop-blur hover:bg-white sm:h-11 sm:min-w-[172px] sm:px-6"
							>
								Open Control Plane
							</Button>
						) : (
							<Button
								onClick={() => navigate({ to: "/signup" })}
								className="h-10 min-w-[160px] rounded-xl border border-[#d0dae9] bg-white/90 px-5 text-sm font-semibold text-[#0b1b3a] shadow-sm backdrop-blur hover:bg-white sm:h-11 sm:min-w-[172px] sm:px-6"
							>
								Start Free Trial
							</Button>
						)}
					</div>
					<div className="yp-rise-3 mt-3.5 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[10px] font-medium tracking-wide text-slate-500 uppercase sm:mt-4 sm:gap-x-4">
						<span className="inline-flex items-center gap-1.5">
							<span className="size-1.5 rounded-full bg-emerald-500" />
							SOC 2 ready
						</span>
						<span className="hidden h-3 w-px bg-[#d0dae9] sm:block" />
						<span>HIPAA & GDPR</span>
						<span className="hidden h-3 w-px bg-[#d0dae9] sm:block" />
						<span>On-prem or cloud</span>
					</div>
				</div>
			</div>

			{/* Product stage — pulled up so it lands in the first viewport */}
			<div className="yp-soft relative mt-5 px-3 sm:mt-6 sm:px-4 lg:px-6">
				<div className="yp-float yp-glass pointer-events-none absolute -top-1 left-2 z-20 hidden max-w-[180px] rounded-2xl px-3 py-2.5 md:block xl:left-8">
					<div className="text-[10px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Overhead</div>
					<div className="mt-0.5 font-mono text-base font-semibold text-[#0b1b3a]">&lt;0.8ms</div>
					<p className="mt-0.5 text-[10px] leading-snug text-slate-500">Invisible to end users</p>
				</div>
				<div className="yp-float-delay yp-glass pointer-events-none absolute top-6 right-2 z-20 hidden max-w-[190px] rounded-2xl px-3 py-2.5 md:block xl:right-8">
					<div className="text-[10px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Cache hit</div>
					<div className="mt-0.5 font-mono text-base font-semibold text-[#2f6bff]">86.4%</div>
					<p className="mt-0.5 text-[10px] leading-snug text-slate-500">0 tokens on repeats</p>
				</div>
				<div className="yp-float yp-glass pointer-events-none absolute bottom-24 left-1/2 z-20 hidden -translate-x-1/2 rounded-2xl px-3.5 py-2 md:flex md:items-center md:gap-2 xl:bottom-28">
					<span className="yp-live-dot size-1.5 rounded-full bg-rose-500" />
					<span className="text-[11px] font-semibold text-[#0b1b3a]">14.2k blocked</span>
					<span className="text-[10px] text-slate-500">· last 24h</span>
				</div>

				<div className="relative mx-auto max-w-[1500px] overflow-hidden rounded-t-[1.15rem] border border-b-0 border-[#b8c7de] bg-[#071225] shadow-[0_36px_90px_rgba(7,18,37,0.34)]">
					<div className="absolute inset-0 bg-[radial-gradient(ellipse_90%_70%_at_15%_0%,rgba(47,107,255,0.36),transparent_55%)]" />
					<div
						className="absolute inset-0 opacity-[0.1]"
						style={{ backgroundImage: "radial-gradient(circle at 1px 1px, #fff 1px, transparent 0)", backgroundSize: "22px 22px" }}
					/>

					<div className="relative flex items-center justify-between border-b border-white/10 bg-white/[0.03] px-3 py-1.5 sm:px-5 sm:py-2">
						<div className="flex items-center gap-1.5">
							<span className="size-2.5 rounded-full bg-[#ff5f57]" />
							<span className="size-2.5 rounded-full bg-[#febc2e]" />
							<span className="size-2.5 rounded-full bg-[#28c840]" />
						</div>
						<div className="hidden items-center gap-2 rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1 font-mono text-[11px] text-white/45 sm:flex">
							<span className="yp-live-dot size-1.5 rounded-full bg-emerald-400" />
							control.yourcompany.com
						</div>
						<span className="font-mono text-[10px] tracking-wide text-white/35 uppercase">v2.4 · edge</span>
					</div>

					<div className="relative grid lg:grid-cols-[1.2fr_0.8fr]">
						<div className="border-b border-white/10 p-3.5 sm:p-5 lg:border-r lg:border-b-0">
							<div className="flex items-center justify-between gap-3">
								<div className="flex items-center gap-2 text-xs text-white/60">
									<span className="yp-live-dot size-2 rounded-full bg-emerald-400" />
									Control plane · live
								</div>
								<span className="rounded-md border border-white/10 bg-white/[0.04] px-2 py-0.5 font-mono text-[10px] text-white/40">
									us-east
								</span>
							</div>

							<div className="mt-3 grid grid-cols-2 gap-2 sm:mt-4 sm:grid-cols-4">
								{[
									{ label: "Overhead", value: "<0.8ms" },
									{ label: "Cache", value: "86.4%" },
									{ label: "Blocked", value: "14.2k" },
									{ label: "Compat", value: "100%" },
								].map((m) => (
									<div key={m.label} className="rounded-xl border border-white/10 bg-white/[0.045] px-2.5 py-2 sm:px-3 sm:py-2.5">
										<div className="text-[10px] font-medium tracking-[0.12em] text-white/40 uppercase">{m.label}</div>
										<div className="mt-0.5 font-mono text-[0.95rem] font-semibold tracking-tight text-white sm:text-[1rem]">{m.value}</div>
									</div>
								))}
							</div>

							<div className="mt-2.5 grid gap-2 sm:mt-3 sm:grid-cols-2">
								<div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2.5">
									<div className="flex items-center gap-2.5">
										<div className="flex size-8 items-center justify-center rounded-lg bg-[#2f6bff] text-white">
											<Shield className="h-3.5 w-3.5" />
										</div>
										<div className="min-w-0">
											<div className="text-sm font-semibold text-white">Browser Guard</div>
											<div className="truncate text-[11px] text-white/45">ChatGPT · Claude · Gemini · Grok</div>
										</div>
									</div>
								</div>
								<div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2.5">
									<div className="flex items-center gap-2.5">
										<div className="flex size-8 items-center justify-center rounded-lg bg-[#1d4ed8] text-white">
											<Zap className="h-3.5 w-3.5" />
										</div>
										<div className="min-w-0">
											<div className="text-sm font-semibold text-white">Universal Gateway</div>
											<div className="truncate text-[11px] text-white/45">100+ models · cache · virtual keys</div>
										</div>
									</div>
								</div>
							</div>
						</div>

						<div className="flex flex-col p-3.5 sm:p-5">
							<div className="flex items-center justify-between">
								<p className="text-[11px] font-semibold tracking-[0.14em] text-[#9cbcff] uppercase">Live activity</p>
								<span className="text-[11px] text-white/35">last 60s</span>
							</div>
							<div className="mt-2.5 space-y-1.5 sm:mt-3">
								{LIVE_EVENTS.slice(0, 4).map((ev) => (
									<div
										key={ev.t + ev.msg}
										className="flex items-center gap-3 rounded-lg border border-white/8 bg-white/[0.03] px-3 py-2"
									>
										<span className="shrink-0 font-mono text-[10px] text-white/35">{ev.t}</span>
										<span
											className={`size-1.5 shrink-0 rounded-full ${
												ev.tone === "block" ? "bg-rose-400" : ev.tone === "warn" ? "bg-amber-400" : "bg-emerald-400"
											}`}
										/>
										<span className="min-w-0 truncate text-xs text-white/75">{ev.msg}</span>
									</div>
								))}
							</div>
						</div>
					</div>
				</div>
				<div className="pointer-events-none absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t from-[#f3f6fb] to-transparent" />
			</div>
		</section>
	);
}
