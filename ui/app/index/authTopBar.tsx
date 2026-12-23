import { useBranding } from "@/lib/hooks/useBranding";
import { Link } from "@tanstack/react-router";
import { CheckCircle2, Menu, Shield, X, Zap } from "lucide-react";
import { useState } from "react";
import { LANDING_STYLE, NAV_ITEMS } from "./landingData";

type AuthTopBarProps = {
	/** Which auth CTA to emphasize in the header */
	activeAuth: "login" | "signup";
};

/** Fixed brand watermark — stays put while page content scrolls */
export function AuthBrandBackdrop({ name }: { name: string }) {
	return (
		<div className="pointer-events-none fixed inset-0 z-0 overflow-hidden" aria-hidden>
			<div className="absolute inset-0 bg-[radial-gradient(ellipse_55%_40%_at_50%_50%,rgba(47,107,255,0.08),transparent_60%)]" />
			<div className="absolute inset-0 flex items-center justify-center select-none opacity-[0.045]">
				<span className="yp-display text-[clamp(5rem,14vw,11rem)] font-semibold tracking-[-0.04em] text-[#0a1628] uppercase">
					{name}
				</span>
			</div>
		</div>
	);
}

export function AuthTopBar({ activeAuth }: AuthTopBarProps) {
	const branding = useBranding();
	const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
	const productName = branding.brandName || branding.productName || "YP-RAKSHA";
	const companyLogoSrc = branding.companyLogo;
	const companyFullName = branding.companyName || productName;

	return (
		<>
			<style>{LANDING_STYLE}</style>
			<header className="relative z-20 shrink-0 border-b border-[#e8eef6] bg-white/95 shadow-[0_8px_30px_rgba(15,23,42,0.04)] backdrop-blur-xl">
				<div className="mx-auto grid h-16 w-full max-w-[1440px] grid-cols-[1fr_auto] items-center gap-3 px-5 sm:px-6 lg:grid-cols-[auto_1fr_auto] lg:gap-4 lg:px-10">
					<Link to="/" className="flex shrink-0 items-center justify-self-start" aria-label={productName}>
						<img
							src={companyLogoSrc}
							alt={companyFullName}
							className="h-8 w-auto max-w-[160px] object-contain sm:h-9 sm:max-w-[200px]"
							onError={(e) => {
								const target = e.currentTarget;
								if (!target.src.endsWith("/yp-raksha-logo.png")) target.src = "/yp-raksha-logo.png";
							}}
						/>
					</Link>

					<nav className="hidden items-center justify-center gap-1 lg:flex" aria-label="Product">
						{NAV_ITEMS.map((item) => (
							<Link
								key={item.id}
								to={item.to}
								className="yp-nav-link rounded-lg px-3 py-2 text-[13px] font-medium text-slate-600 transition-colors hover:bg-[#f4f7fc] hover:text-[#0b1b3a]"
							>
								{item.label}
							</Link>
						))}
					</nav>

					<div className="hidden items-center justify-self-end gap-2 lg:flex">
						<Link to="/book-demo" className="yp-btn yp-btn-sm yp-glass">
							Book Demo
						</Link>
						{activeAuth === "login" ? (
							<>
								<span className="yp-btn yp-btn-sm border-transparent bg-[#eef3ff] text-[#2f6bff]">Sign In</span>
								<Link to="/signup" className="yp-btn yp-btn-sm yp-btn-primary yp-btn-shine">
									Get Started
								</Link>
							</>
						) : (
							<>
								<Link
									to="/login"
									className="yp-btn yp-btn-sm border-transparent bg-transparent text-slate-600 hover:bg-[#f4f7fc] hover:text-[#0b1b3a]"
								>
									Sign In
								</Link>
								<span className="yp-btn yp-btn-sm yp-btn-primary yp-btn-shine">Get Started</span>
							</>
						)}
					</div>

					<button
						type="button"
						onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
						className="inline-flex size-10 items-center justify-center justify-self-end rounded-xl border border-[#dbe4f5] bg-white text-[#0b1b3a] shadow-sm transition-colors hover:bg-[#f4f7fc] lg:hidden"
						aria-label="Toggle menu"
						aria-expanded={mobileMenuOpen}
					>
						{mobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
					</button>
				</div>

				{mobileMenuOpen ? (
					<div className="border-t border-[#e3ebf8] bg-white px-5 py-3 shadow-lg lg:hidden sm:px-6">
						<div className="mx-auto flex max-w-[1440px] flex-col gap-0.5">
							{NAV_ITEMS.map((item) => (
								<Link
									key={item.id}
									to={item.to}
									onClick={() => setMobileMenuOpen(false)}
									className="rounded-xl px-3.5 py-3 text-left text-sm font-medium text-[#0b1b3a] transition-colors hover:bg-[#f4f7fc]"
								>
									{item.label}
								</Link>
							))}
						</div>
						<div className="mx-auto mt-2 grid max-w-[1440px] gap-2 border-t border-[#e8eef8] pt-3">
							<Link
								to="/book-demo"
								onClick={() => setMobileMenuOpen(false)}
								className="yp-btn yp-glass yp-btn-block"
							>
								Book Demo
							</Link>
							<div className="grid grid-cols-2 gap-2">
								<Link
									to="/login"
									onClick={() => setMobileMenuOpen(false)}
									className={`yp-btn ${activeAuth === "login" ? "yp-btn-primary" : "yp-btn-secondary"}`}
								>
									Sign In
								</Link>
								<Link
									to="/signup"
									onClick={() => setMobileMenuOpen(false)}
									className={`yp-btn ${activeAuth === "signup" ? "yp-btn-primary" : "yp-btn-secondary"}`}
								>
									Get Started
								</Link>
							</div>
						</div>
					</div>
				) : null}
			</header>
		</>
	);
}

/** Login: return-to-workspace cues — not the same product blurb as signup */
export function AuthLoginAside() {
	return (
		<div className="mt-9 max-w-md space-y-6">
			<div className="grid grid-cols-2 gap-3">
				<div className="rounded-xl border border-[#d7e0ee] bg-white/55 px-4 py-3.5 backdrop-blur-[2px]">
					<div className="flex items-center gap-2 text-[#2f6bff]">
						<Shield className="h-3.5 w-3.5" />
						<span className="text-[11px] font-semibold tracking-wide uppercase">Guard</span>
					</div>
					<p className="mt-2 text-sm font-semibold text-[#0b1b3a]">Endpoint DLP live</p>
					<p className="mt-1 text-[12px] leading-relaxed text-slate-500">Policies on ChatGPT, Claude & more</p>
				</div>
				<div className="rounded-xl border border-[#d7e0ee] bg-white/55 px-4 py-3.5 backdrop-blur-[2px]">
					<div className="flex items-center gap-2 text-[#0b1b3a]">
						<Zap className="h-3.5 w-3.5" />
						<span className="text-[11px] font-semibold tracking-wide uppercase">Gateway</span>
					</div>
					<p className="mt-2 text-sm font-semibold text-[#0b1b3a]">Keys & routing</p>
					<p className="mt-1 text-[12px] leading-relaxed text-slate-500">Spend caps, cache, failover</p>
				</div>
			</div>
			<ul className="space-y-2.5">
				{["Audit every model call", "Team budgets in one place", "SSO-ready org controls"].map((line) => (
					<li key={line} className="flex items-center gap-2.5 text-[13px] text-slate-600">
						<CheckCircle2 className="h-4 w-4 shrink-0 text-[#2f6bff]" />
						{line}
					</li>
				))}
			</ul>
			<Link to="/products" className="inline-flex text-[13px] font-semibold text-[#2f6bff] hover:underline">
				View product suite →
			</Link>
		</div>
	);
}

/** Signup: product path — steps live only in the form rail on the right */
export function AuthSignupAside() {
	return (
		<div className="mt-9 max-w-md space-y-6">
			<div className="grid grid-cols-2 gap-3">
				<div className="rounded-xl border border-[#d7e0ee] bg-white/55 px-4 py-3.5 backdrop-blur-[2px]">
					<div className="flex items-center gap-2 text-[#2f6bff]">
						<Shield className="h-3.5 w-3.5" />
						<span className="text-[11px] font-semibold tracking-wide uppercase">Browser Guard</span>
					</div>
					<p className="mt-2 text-sm font-semibold text-[#0b1b3a]">AI chat DLP</p>
					<p className="mt-1 text-[12px] leading-relaxed text-slate-500">Screen prompts before they leave the browser</p>
				</div>
				<div className="rounded-xl border border-[#d7e0ee] bg-white/55 px-4 py-3.5 backdrop-blur-[2px]">
					<div className="flex items-center gap-2 text-[#0b1b3a]">
						<Zap className="h-3.5 w-3.5" />
						<span className="text-[11px] font-semibold tracking-wide uppercase">Gateway</span>
					</div>
					<p className="mt-2 text-sm font-semibold text-[#0b1b3a]">Unified AI control</p>
					<p className="mt-1 text-[12px] leading-relaxed text-slate-500">Keys, budgets, routing, audit in one plane</p>
				</div>
			</div>
			<ul className="space-y-2.5">
				{[
					"Protect ChatGPT, Claude, Gemini & more",
					"Org-wide policies and spend caps",
					"One workspace after admin approval",
				].map((line) => (
					<li key={line} className="flex items-center gap-2.5 text-[13px] text-slate-600">
						<CheckCircle2 className="h-4 w-4 shrink-0 text-[#2f6bff]" />
						{line}
					</li>
				))}
			</ul>
			<div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px]">
				<Link to="/products" className="font-semibold text-[#2f6bff] hover:underline">
					View product suite →
				</Link>
				<span className="text-slate-400">·</span>
				<p className="text-slate-500">
					Already approved?{" "}
					<Link to="/login" className="font-semibold text-[#2f6bff] hover:underline">
						Sign in
					</Link>
				</p>
			</div>
		</div>
	);
}

