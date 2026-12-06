import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogHeader,
	DialogTitle,
} from "@/components/ui/dialog";
import { Link, useNavigate } from "@tanstack/react-router";
import { Calendar, CheckCircle2, Loader2, Menu, X } from "lucide-react";
import { createContext, useContext, useEffect, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { getApiBaseUrl } from "@/lib/utils/port";
import { useBranding } from "@/lib/hooks/useBranding";
import { LANDING_STYLE, NAV_ITEMS, PAGE_META, type LandingNavId } from "./landingData";

type LandingCtx = {
	isLoggedIn: boolean;
	openDemo: () => void;
	productName: string;
};

const LandingContext = createContext<LandingCtx | null>(null);

export function useLanding() {
	const ctx = useContext(LandingContext);
	if (!ctx) throw new Error("useLanding must be used inside LandingShell");
	return ctx;
}

export function LandingShell({
	activeNav,
	children,
}: {
	activeNav: LandingNavId;
	children: ReactNode;
}) {
	const branding = useBranding();
	const navigate = useNavigate();
	const [isLoggedIn, setIsLoggedIn] = useState(false);
	const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
	const [scrolled, setScrolled] = useState(false);
	const [showStickyDemo, setShowStickyDemo] = useState(false);
	const [isDemoModalOpen, setIsDemoModalOpen] = useState(false);
	const [demoSubmitted, setDemoSubmitted] = useState(false);
	const [isSubmittingDemo, setIsSubmittingDemo] = useState(false);
	const [demoError, setDemoError] = useState("");
	const [demoForm, setDemoForm] = useState({
		fullName: "",
		email: "",
		company: "",
		teamSize: "50-250",
		interest: "both",
		notes: "",
	});

	const companyLogoSrc = branding.companyLogo;
	const productName = branding.brandName;
	const companyFullName = branding.companyName;

	useEffect(() => {
		const id = "yp-landing-fonts";
		if (!document.getElementById(id)) {
			const link = document.createElement("link");
			link.id = id;
			link.rel = "stylesheet";
			link.href =
				"https://fonts.googleapis.com/css2?family=DM+Sans:ital,opsz,wght@0,9..40,400;0,9..40,500;0,9..40,600;0,9..40,700&family=Sora:wght@500;600;700&display=swap";
			document.head.appendChild(link);
		}
	}, []);

	useEffect(() => {
		const onScroll = () => {
			const y = window.scrollY;
			setScrolled(y > 8);
			setShowStickyDemo(y > 520 && activeNav !== "book-demo");
		};
		onScroll();
		window.addEventListener("scroll", onScroll, { passive: true });
		return () => window.removeEventListener("scroll", onScroll);
	}, [activeNav]);

	useEffect(() => {
		window.scrollTo({ top: 0, left: 0, behavior: "auto" });
		setMobileMenuOpen(false);
		const meta = PAGE_META[activeNav];
		if (meta) {
			document.title = meta.title;
			const desc = document.querySelector('meta[name="description"]');
			if (desc) desc.setAttribute("content", meta.description);
			else {
				const el = document.createElement("meta");
				el.name = "description";
				el.content = meta.description;
				document.head.appendChild(el);
			}
		}
	}, [activeNav]);

	useEffect(() => {
		fetch(`${getApiBaseUrl()}/session/is-auth-enabled`, { credentials: "include" })
			.then((res) => (res.ok ? res.json() : null))
			.then((data) => {
				if (data && (!data.is_auth_enabled || data.has_valid_token)) {
					setIsLoggedIn(true);
				}
			})
			.catch(() => {});
	}, []);

	const openDemo = () => setIsDemoModalOpen(true);
	/** Dark translucent nav over navy PageHero on inner routes — not on light home */
	const darkNav = activeNav !== "home" && !scrolled && !mobileMenuOpen;

	const ctx = useMemo(
		() => ({ isLoggedIn, openDemo, productName }),
		[isLoggedIn, productName],
	);

	const handleDemoSubmit = async (e: React.FormEvent) => {
		e.preventDefault();
		if (!demoForm.fullName || !demoForm.email) return;
		setIsSubmittingDemo(true);
		setDemoError("");
		try {
			const res = await fetch(`${getApiBaseUrl()}/session/schedule-demo`, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					full_name: demoForm.fullName.trim(),
					email: demoForm.email.trim(),
					company: demoForm.company.trim(),
					team_size: demoForm.teamSize,
					interest: demoForm.interest,
					notes: demoForm.notes.trim(),
				}),
			});
			const raw = await res.text();
			let data: { error?: { message?: string }; message?: string } = {};
			if (raw) {
				try {
					data = JSON.parse(raw);
				} catch {
					throw new Error("The server sent an unexpected reply. Please try again.");
				}
			}
			if (!res.ok || !raw) {
				throw new Error(data?.error?.message || data?.message || "Could not reach the server. Please try again.");
			}
			setDemoSubmitted(true);
		} catch (err: unknown) {
			const message = String((err as { message?: unknown })?.message || "");
			setDemoError(
				message.includes("Failed to execute 'json'") || message.includes("Unexpected end of JSON")
					? "Could not reach the server. Please try again."
					: message || "Unable to send demo schedule. Please check your network and try again.",
			);
		} finally {
			setIsSubmittingDemo(false);
		}
	};

	const resetDemoModal = () => {
		setDemoSubmitted(false);
		setIsDemoModalOpen(false);
		setIsSubmittingDemo(false);
		setDemoError("");
		setDemoForm({
			fullName: "",
			email: "",
			company: "",
			teamSize: "50-250",
			interest: "both",
			notes: "",
		});
	};

	return (
		<LandingContext.Provider value={ctx}>
			<div
				className="yp-landing relative min-h-screen w-full overflow-x-hidden text-slate-600 antialiased selection:bg-[#2f6bff]/20 selection:text-[#0b1b3a]"
				style={
					{
						fontFamily: '"DM Sans", ui-sans-serif, system-ui, sans-serif',
						background: "#f3f6fb",
					} as CSSProperties
				}
			>
				<style>{LANDING_STYLE}</style>

				<header
					className={`yp-bar-in fixed inset-x-0 top-0 z-50 transition-all duration-300 ${
						scrolled
							? "border-b border-[#d5deec] bg-white/92 shadow-[0_8px_30px_rgba(15,23,42,0.06)] backdrop-blur-xl"
							: darkNav
								? "border-b border-white/10 bg-[#070f1f]/55 backdrop-blur-md"
								: "border-b border-transparent bg-white/55 backdrop-blur-md"
					}`}
					data-dark-nav={darkNav ? "true" : undefined}
				>
					<div className="mx-auto grid h-16 w-full max-w-[1440px] grid-cols-[1fr_auto] items-center gap-3 px-5 sm:px-6 md:grid-cols-[auto_1fr_auto] lg:gap-4 lg:px-10">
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

						<nav className="hidden items-center justify-center gap-0.5 md:flex">
							{NAV_ITEMS.map((item) => (
								<Link
									key={item.id}
									to={item.to}
									data-active={activeNav === item.id}
									className={`yp-nav-link px-2.5 py-2 text-[12px] font-medium lg:px-3.5 lg:text-[13px] ${
										darkNav ? "" : "text-slate-500 hover:text-[#0b1b3a]"
									}`}
									style={
										darkNav
											? { color: activeNav === item.id ? "#ffffff" : "rgba(255,255,255,0.75)" }
											: undefined
									}
								>
									{item.label}
								</Link>
							))}
						</nav>

						<div className="hidden items-center justify-self-end gap-2 md:flex">
							<button
								type="button"
								onClick={openDemo}
								className={`inline-flex h-9 items-center rounded-xl px-3 text-xs font-semibold transition lg:px-3.5 ${
									darkNav
										? "border border-white/20 bg-white/5 text-white hover:bg-white/10"
										: "border border-[#d5e0f2] bg-white text-[#0b1b3a] hover:border-[#2f6bff]/45 hover:text-[#2f6bff]"
								}`}
							>
								Book Demo
							</button>
							{isLoggedIn ? (
								<Button
									onClick={() => navigate({ to: "/workspace" })}
									className="yp-btn-shine h-9 rounded-xl bg-[#2f6bff] px-4 text-xs font-semibold text-white shadow-[0_8px_20px_rgba(47,107,255,0.28)] hover:bg-[#2457d6]"
								>
									Dashboard
								</Button>
							) : (
								<>
									<Link
										to="/login"
										className={`inline-flex h-9 items-center rounded-xl px-2.5 text-xs font-semibold transition-colors lg:px-3.5 ${
											darkNav
												? "text-white/70 hover:bg-white/10 hover:text-white"
												: "text-slate-600 hover:bg-white hover:text-[#0b1b3a]"
										}`}
									>
										Sign In
									</Link>
									<Button
										onClick={() => navigate({ to: "/signup" })}
										className="yp-btn-shine h-9 rounded-xl bg-[#2f6bff] px-3.5 text-xs font-semibold text-white shadow-[0_8px_20px_rgba(47,107,255,0.28)] hover:bg-[#2457d6] lg:px-4"
									>
										Get Started
									</Button>
								</>
							)}
						</div>

						<button
							type="button"
							onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
							className={`inline-flex size-10 items-center justify-center justify-self-end rounded-xl shadow-sm md:hidden ${
								darkNav
									? "border border-white/20 bg-white/10 text-white"
									: "border border-[#dbe4f5] bg-white text-[#0b1b3a]"
							}`}
							aria-label="Toggle menu"
							aria-expanded={mobileMenuOpen}
						>
							{mobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
						</button>
					</div>

					{mobileMenuOpen ? (
						<div className="border-t border-[#e3ebf8] bg-white px-5 py-3 md:hidden sm:px-6">
							<div className="mx-auto flex max-w-[1440px] flex-col gap-0.5">
								{NAV_ITEMS.map((item) => (
									<Link
										key={item.id}
										to={item.to}
										onClick={() => setMobileMenuOpen(false)}
										className={`rounded-xl px-3.5 py-3 text-left text-sm font-medium transition-colors ${
											activeNav === item.id
												? "bg-[#eef3ff] text-[#2f6bff]"
												: "text-[#0b1b3a] hover:bg-[#f4f7fc]"
										}`}
									>
										{item.label}
									</Link>
								))}
							</div>
							<div className="mx-auto mt-2 grid max-w-[1440px] gap-2 border-t border-[#e8eef8] pt-3">
								<button
									type="button"
									onClick={() => {
										setMobileMenuOpen(false);
										openDemo();
									}}
									className="h-11 rounded-xl border border-[#d5e0f2] text-sm font-semibold text-[#0b1b3a]"
								>
									Book Demo
								</button>
								{isLoggedIn ? (
									<Button
										onClick={() => {
											setMobileMenuOpen(false);
											navigate({ to: "/workspace" });
										}}
										className="h-11 rounded-xl bg-[#2f6bff] text-sm font-semibold text-white"
									>
										Dashboard
									</Button>
								) : (
									<div className="grid grid-cols-2 gap-2">
										<Link
											to="/login"
											onClick={() => setMobileMenuOpen(false)}
											className="flex h-11 items-center justify-center rounded-xl border border-[#d5e0f2] text-sm font-semibold text-[#0b1b3a]"
										>
											Sign In
										</Link>
										<Button
											onClick={() => {
												setMobileMenuOpen(false);
												navigate({ to: "/signup" });
											}}
											className="h-11 rounded-xl bg-[#2f6bff] text-sm font-semibold text-white"
										>
											Get Started
										</Button>
									</div>
								)}
							</div>
						</div>
					) : null}
				</header>

				<main className="relative z-10 pt-16">{children}</main>

				<footer className="border-t border-[#d7e0ee] bg-white">
					<div className="mx-auto max-w-[1440px] px-5 py-10 sm:px-6 lg:px-10">
						<div className="flex flex-col gap-8 lg:flex-row lg:items-start lg:justify-between">
							<div className="max-w-sm">
								<img src={companyLogoSrc} alt={companyFullName} className="h-8 w-auto object-contain" />
								<p className="mt-3 text-sm leading-relaxed text-slate-500">
									AI security for endpoints and production model traffic — built for security and platform teams.
								</p>
							</div>
							<div className="grid grid-cols-2 gap-8 sm:grid-cols-4 sm:gap-10">
								<div>
									<div className="text-[11px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Product</div>
									<div className="mt-3 flex flex-col gap-2 text-sm text-slate-600">
										<Link to="/" className="hover:text-[#2f6bff]">
											Home
										</Link>
										<Link to="/products" className="hover:text-[#2f6bff]">
											Products
										</Link>
										<Link to="/capabilities" className="hover:text-[#2f6bff]">
											Capabilities
										</Link>
										<Link to="/models" className="hover:text-[#2f6bff]">
											Models
										</Link>
									</div>
								</div>
								<div>
									<div className="text-[11px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Developers</div>
									<div className="mt-3 flex flex-col gap-2 text-sm text-slate-600">
										<Link to="/developers" className="hover:text-[#2f6bff]">
											Quickstart
										</Link>
										<a
											href="https://platform.openai.com/docs/api-reference"
											target="_blank"
											rel="noreferrer"
											className="hover:text-[#2f6bff]"
										>
											API reference
										</a>
										<Link to="/faq" className="hover:text-[#2f6bff]">
											FAQ
										</Link>
									</div>
								</div>
								<div>
									<div className="text-[11px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Company</div>
									<div className="mt-3 flex flex-col gap-2 text-sm text-slate-600">
										<Link to="/pricing" className="hover:text-[#2f6bff]">
											Pricing
										</Link>
										<Link to="/security" className="hover:text-[#2f6bff]">
											Security
										</Link>
										<a href="mailto:sales@yp-raksha.com" className="hover:text-[#2f6bff]">
											Contact sales
										</a>
									</div>
								</div>
								<div>
									<div className="text-[11px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Account</div>
									<div className="mt-3 flex flex-col gap-2 text-sm text-slate-600">
										<Link to="/book-demo" className="hover:text-[#2f6bff]">
											Book Demo
										</Link>
										<Link to="/login" className="hover:text-[#2f6bff]">
											Sign In
										</Link>
										<Link to="/signup" className="hover:text-[#2f6bff]">
											Sign Up
										</Link>
									</div>
								</div>
							</div>
						</div>
						<div className="mt-10 flex flex-col gap-2 border-t border-[#e8eef8] pt-6 text-[11px] text-slate-500 sm:flex-row sm:items-center sm:justify-between">
							<span>{branding.footerText}</span>
							<span className="inline-flex items-center gap-2 tracking-wide text-slate-400 uppercase">
								<span className="size-1.5 rounded-full bg-emerald-500" />
								99.99% target · Enterprise AI perimeter
							</span>
						</div>
					</div>
				</footer>

				{showStickyDemo ? (
					<Link
						to="/book-demo"
						className="yp-sticky-demo yp-btn-shine inline-flex h-11 items-center gap-2 rounded-full bg-[#2f6bff] px-5 text-sm font-semibold text-white shadow-[0_16px_40px_rgba(47,107,255,0.35)] hover:bg-[#2457d6]"
					>
						<Calendar className="h-4 w-4" />
						Book Demo
					</Link>
				) : null}

				<Dialog open={isDemoModalOpen} onOpenChange={setIsDemoModalOpen}>
					<DialogContent className="rounded-2xl border border-[#e3ebf8] bg-white p-6 text-slate-700 shadow-2xl sm:max-w-lg">
						<DialogHeader>
							<DialogTitle className="flex items-center gap-2 text-lg font-semibold text-[#0b1b3a]">
								<Calendar className="h-4 w-4 text-[#2f6bff]" />
								Schedule an Enterprise Demo
							</DialogTitle>
							<DialogDescription className="text-xs text-slate-500">
								A 20-minute architecture walkthrough of Browser Guard and the Universal AI Gateway.
							</DialogDescription>
						</DialogHeader>

						{demoSubmitted ? (
							<div className="space-y-3 py-8 text-center">
								<div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-emerald-500/30 bg-emerald-500/15 text-emerald-600">
									<CheckCircle2 className="h-6 w-6" />
								</div>
								<h3 className="text-base font-semibold text-[#0b1b3a]">Invitation sent.</h3>
								<div className="pt-2">
									<Button onClick={resetDemoModal} className="h-8 rounded-lg bg-[#2f6bff] px-5 text-xs font-semibold text-white">
										Done
									</Button>
								</div>
							</div>
						) : (
							<form onSubmit={handleDemoSubmit} className="mt-2 space-y-4">
								{demoError ? (
									<div className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-700">{demoError}</div>
								) : null}
								<div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Full Name *</label>
										<Input
											required
											placeholder="Jane Doe"
											value={demoForm.fullName}
											onChange={(e) => setDemoForm({ ...demoForm, fullName: e.target.value })}
											className="h-9 rounded-lg border-[#e3ebf8] bg-[#f7f9ff] text-xs text-[#0b1b3a] focus:border-[#2f6bff]"
										/>
									</div>
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Work Email *</label>
										<Input
											type="email"
											required
											placeholder="jane@company.com"
											value={demoForm.email}
											onChange={(e) => setDemoForm({ ...demoForm, email: e.target.value })}
											className="h-9 rounded-lg border-[#e3ebf8] bg-[#f7f9ff] text-xs text-[#0b1b3a] focus:border-[#2f6bff]"
										/>
									</div>
								</div>
								<div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Company</label>
										<Input
											placeholder="Acme Corp"
											value={demoForm.company}
											onChange={(e) => setDemoForm({ ...demoForm, company: e.target.value })}
											className="h-9 rounded-lg border-[#e3ebf8] bg-[#f7f9ff] text-xs text-[#0b1b3a] focus:border-[#2f6bff]"
										/>
									</div>
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Team Size</label>
										<select
											value={demoForm.teamSize}
											onChange={(e) => setDemoForm({ ...demoForm, teamSize: e.target.value })}
											className="h-9 w-full rounded-lg border border-[#e3ebf8] bg-[#f7f9ff] px-2.5 text-xs text-[#0b1b3a] focus:border-[#2f6bff] focus:outline-none"
										>
											<option value="1-50">1 - 50 employees</option>
											<option value="50-250">50 - 250 employees</option>
											<option value="250-1000">250 - 1,000 employees</option>
											<option value="1000+">1,000+ employees</option>
										</select>
									</div>
								</div>
								<div className="space-y-1">
									<label className="text-xs font-semibold text-slate-700">Primary Focus</label>
									<div className="grid grid-cols-3 gap-2 text-xs">
										{[
											{ id: "guard", label: "Browser DLP" },
											{ id: "gateway", label: "AI Gateway" },
											{ id: "both", label: "Both" },
										].map((opt) => (
											<button
												type="button"
												key={opt.id}
												onClick={() => setDemoForm({ ...demoForm, interest: opt.id })}
												className={`rounded-lg border px-2 py-2 text-center text-xs font-medium transition-all ${
													demoForm.interest === opt.id
														? "border-[#2f6bff] bg-[#eef3ff] font-semibold text-[#2f6bff]"
														: "border-[#e3ebf8] bg-white text-slate-500 hover:text-[#0b1b3a]"
												}`}
											>
												{opt.label}
											</button>
										))}
									</div>
								</div>
								<div className="space-y-1">
									<label className="text-xs font-semibold text-slate-700">Architecture notes (optional)</label>
									<textarea
										rows={2}
										maxLength={2000}
										placeholder="Current models, team size, or security requirements..."
										value={demoForm.notes}
										onChange={(e) => setDemoForm({ ...demoForm, notes: e.target.value })}
										className="w-full resize-none rounded-lg border border-[#e3ebf8] bg-[#f7f9ff] p-2.5 text-xs text-[#0b1b3a] focus:border-[#2f6bff] focus:outline-none"
									/>
								</div>
								<div className="flex items-center justify-end gap-2 pt-2">
									<Button
										type="button"
										variant="ghost"
										disabled={isSubmittingDemo}
										onClick={() => setIsDemoModalOpen(false)}
										className="h-8 text-xs text-slate-500 hover:text-[#0b1b3a]"
									>
										Cancel
									</Button>
									<Button
										type="submit"
										disabled={isSubmittingDemo}
										className="h-8 rounded-lg bg-[#2f6bff] px-5 text-xs font-semibold text-white hover:bg-[#2457d6] disabled:opacity-50"
									>
										{isSubmittingDemo ? (
											<span className="flex items-center gap-1.5">
												<Loader2 className="h-3.5 w-3.5 animate-spin" />
												Scheduling...
											</span>
										) : (
											"Submit Request"
										)}
									</Button>
								</div>
							</form>
						)}
					</DialogContent>
				</Dialog>
			</div>
		</LandingContext.Provider>
	);
}
