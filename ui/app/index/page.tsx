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
import {
	Shield,
	Zap,
	ArrowRight,
	Lock,
	CheckCircle2,
	Menu,
	X,
	Laptop,
	Key,
	Cpu,
	Activity,
	Calendar,
	Copy,
	Check,
	ChevronDown,
	Layers,
	Terminal,
	Loader2,
} from "lucide-react";
import { useEffect, useState, type CSSProperties } from "react";
import { getApiBaseUrl } from "@/lib/utils/port";
import { useBranding } from "@/lib/hooks/useBranding";

export default function LandingPage() {
	const branding = useBranding();
	const [isLoggedIn, setIsLoggedIn] = useState(false);
	const [codeTab, setCodeTab] = useState<"python" | "curl" | "node">("python");
	const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
	const [copiedCode, setCopiedCode] = useState(false);
	const [openFaq, setOpenFaq] = useState<number | null>(0);
	const [scrolled, setScrolled] = useState(false);
	const [activeSection, setActiveSection] = useState("");
	const navigate = useNavigate();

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
			if (y < 120) setActiveSection("");
		};
		onScroll();
		window.addEventListener("scroll", onScroll, { passive: true });
		return () => window.removeEventListener("scroll", onScroll);
	}, []);

	useEffect(() => {
		const ids = ["products", "features", "quickstart", "models", "faq"];
		const observers: IntersectionObserver[] = [];
		ids.forEach((id) => {
			const el = document.getElementById(id);
			if (!el) return;
			const obs = new IntersectionObserver(
				([entry]) => {
					if (entry?.isIntersecting) setActiveSection(id);
				},
				{ rootMargin: "-28% 0px -55% 0px", threshold: 0.01 },
			);
			obs.observe(el);
			observers.push(obs);
		});
		return () => observers.forEach((o) => o.disconnect());
	}, []);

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

	const navItems = [
		{ id: "products", label: "Products" },
		{ id: "features", label: "Capabilities" },
		{ id: "quickstart", label: "Developers" },
		{ id: "models", label: "Models" },
		{ id: "faq", label: "FAQ" },
	];

	const scrollToSection = (id: string) => {
		setMobileMenuOpen(false);
		const targetId = id === "capabilities" ? "features" : id === "developers" ? "quickstart" : id;
		const element = document.getElementById(targetId) || document.getElementById(id);
		if (!element) return;
		setActiveSection(targetId);
		const top = element.getBoundingClientRect().top + window.scrollY - 80;
		window.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
	};

	const handleCopyCode = (text: string) => {
		navigator.clipboard.writeText(text);
		setCopiedCode(true);
		setTimeout(() => setCopiedCode(false), 2000);
	};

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

	const codeExamples = {
		python: `from openai import OpenAI

client = OpenAI(
    base_url="https://gateway.yourcompany.com/v1",
    api_key="gateway_vk_live_enterprise_99x"
)

response = client.chat.completions.create(
    model="claude-3-7-sonnet",
    messages=[{"role": "user", "content": "Analyze quarterly security report"}]
)

print(response.choices[0].message.content)`,
		curl: `curl -X POST https://gateway.yourcompany.com/v1/chat/completions \\
  -H "Content-Type: application/json" \\
  -H "Authorization: Bearer gateway_vk_live_enterprise_99x" \\
  -d '{
    "model": "gpt-4o",
    "messages": [{"role": "user", "content": "Verify DLP redaction"}]
  }'`,
		node: `import OpenAI from "openai";

const openai = new OpenAI({
  baseURL: "https://gateway.yourcompany.com/v1",
  apiKey: "gateway_vk_live_enterprise_99x"
});

const response = await openai.chat.completions.create({
  model: "claude-3-7-sonnet",
  messages: [{ role: "user", content: "Optimize virtual key rate limits" }]
});

console.log(response.choices[0].message.content);`,
	};

	const supportedModels = [
		{ name: "OpenAI GPT-4o", note: "Chat, tools, and vision on one route." },
		{ name: "Anthropic Claude 3.7", note: "Long context and careful reasoning." },
		{ name: "Google Gemini 2.0", note: "Multimodal requests on the same API." },
		{ name: "DeepSeek R1", note: "Reasoning models without a second client." },
		{ name: "Meta Llama 3.3", note: "Open models behind the same virtual key." },
		{ name: "Mistral Large", note: "Additional providers on the same gateway." },
	];

	const faqs = [
		{
			q: "How does Browser Guard protect corporate data in employee AI web tools?",
			a: "Browser Guard runs as a lightweight endpoint daemon on macOS and Windows. When staff use ChatGPT, Claude, or Grok, it inspects prompts and attachments in-flight and sanitizes API keys, passwords, customer PII, and proprietary code before data leaves the machine.",
		},
		{
			q: "Does Browser Guard slow down employee browsing?",
			a: "No. Inspection is dedicated to configured AI destinations. Overhead benchmarks under 0.8 ms, and normal web browsing stays native.",
		},
		{
			q: "How does the Universal AI Gateway reduce API spend?",
			a: "Semantic caching serves equivalent prompts from memory in under 10 ms with zero provider tokens — typically cutting LLM spend by 70% to 85%.",
		},
		{
			q: "Can GATEWAY run on-premise or in a private VPC?",
			a: "Yes. It ships as a Go binary with PostgreSQL and deploys on Kubernetes, Docker, AWS, Azure, or air-gapped bare metal.",
		},
		{
			q: "How do we deploy the desktop agent across the fleet?",
			a: "Silent installers for Windows and macOS roll out through Intune, Jamf, Kandji, or Group Policy.",
		},
	];

	const companyLogoSrc = branding.companyLogo;
	const productName = branding.brandName;
	const companyFullName = branding.companyName;

	const liveEvents = [
		{ t: "14:02:11", msg: "PII redacted · chatgpt.com", tone: "ok" as const },
		{ t: "14:02:08", msg: "File scan passed · claude.ai", tone: "ok" as const },
		{ t: "14:01:54", msg: "Policy blocked · secrets upload", tone: "block" as const },
		{ t: "14:01:41", msg: "Cache hit · 0 tokens billed", tone: "ok" as const },
		{ t: "14:01:22", msg: "VK budget warn · eng-team", tone: "warn" as const },
	];

	return (
		<div
			className="yp-landing relative min-h-screen w-full overflow-x-hidden text-slate-600 antialiased selection:bg-[#2f6bff]/20 selection:text-[#0b1b3a]"
			style={
				{
					fontFamily: '"DM Sans", ui-sans-serif, system-ui, sans-serif',
					background: "#f3f6fb",
				} as CSSProperties
			}
		>
			<style>{`
				.yp-landing h1, .yp-landing h2, .yp-landing h3, .yp-landing .yp-display {
					font-family: "Sora", "DM Sans", ui-sans-serif, system-ui, sans-serif;
				}
				@keyframes yp-rise {
					from { opacity: 0; transform: translateY(18px); }
					to { opacity: 1; transform: translateY(0); }
				}
				@keyframes yp-soft {
					from { opacity: 0; transform: translateY(10px) scale(0.985); }
					to { opacity: 1; transform: translateY(0) scale(1); }
				}
				@keyframes yp-pulse {
					0%, 100% { opacity: 1; }
					50% { opacity: 0.45; }
				}
				@keyframes yp-shine {
					0% { transform: translateX(-120%); }
					100% { transform: translateX(120%); }
				}
				@keyframes yp-bar-in {
					from { opacity: 0; transform: translateY(-10px); }
					to { opacity: 1; transform: translateY(0); }
				}
				.yp-rise { animation: yp-rise 750ms cubic-bezier(0.22, 1, 0.36, 1) both; }
				.yp-rise-2 { animation: yp-rise 800ms cubic-bezier(0.22, 1, 0.36, 1) 90ms both; }
				.yp-rise-3 { animation: yp-rise 850ms cubic-bezier(0.22, 1, 0.36, 1) 160ms both; }
				.yp-soft { animation: yp-soft 900ms cubic-bezier(0.22, 1, 0.36, 1) 180ms both; }
				.yp-bar-in { animation: yp-bar-in 600ms cubic-bezier(0.22, 1, 0.36, 1) both; }
				.yp-live-dot { animation: yp-pulse 1.8s ease-in-out infinite; }
				.yp-btn-shine { position: relative; overflow: hidden; }
				.yp-btn-shine::after {
					content: "";
					position: absolute;
					inset: 0;
					background: linear-gradient(105deg, transparent 40%, rgba(255,255,255,0.28) 50%, transparent 60%);
					transform: translateX(-120%);
				}
				.yp-btn-shine:hover::after { animation: yp-shine 700ms ease; }
				.yp-nav-link {
					position: relative;
					transition: color 180ms ease;
				}
				.yp-nav-link[data-active="true"] {
					color: #0b1b3a;
				}
				.yp-nav-link[data-active="true"]::after {
					content: "";
					position: absolute;
					left: 10px;
					right: 10px;
					bottom: 2px;
					height: 2px;
					border-radius: 999px;
					background: #2f6bff;
				}
				.yp-landing .goog-te-banner-frame,
				.yp-landing #google_translate_element,
				.yp-landing .skiptranslate { display: none !important; }
				body > .skiptranslate, body > .goog-te-banner-frame { display: none !important; }
			`}</style>

			{/* Full-bleed top bar */}
			<header
				className={`yp-bar-in fixed inset-x-0 top-0 z-50 transition-all duration-300 ${
					scrolled
						? "border-b border-[#d5deec] bg-white/92 shadow-[0_8px_30px_rgba(15,23,42,0.06)] backdrop-blur-xl"
						: "border-b border-transparent bg-white/40 backdrop-blur-md"
				}`}
			>
				<div className="mx-auto grid h-16 w-full max-w-[1440px] grid-cols-[1fr_auto] items-center gap-4 px-5 sm:px-6 lg:grid-cols-[1fr_auto_1fr] lg:px-10">
					<a href="/" className="flex shrink-0 items-center justify-self-start" aria-label={productName}>
						<img
							src={companyLogoSrc}
							alt={companyFullName}
							className="h-8 w-auto max-w-[180px] object-contain sm:h-9 sm:max-w-[200px]"
							onError={(e) => {
								const target = e.currentTarget;
								if (!target.src.endsWith("/yp-raksha-logo.png")) target.src = "/yp-raksha-logo.png";
							}}
						/>
					</a>

					<nav className="hidden items-center justify-center gap-0.5 lg:flex">
						{navItems.map((item) => (
							<button
								key={item.id}
								type="button"
								data-active={activeSection === item.id}
								onClick={() => scrollToSection(item.id)}
								className="yp-nav-link px-3.5 py-2 text-[13px] font-medium text-slate-500 hover:text-[#0b1b3a]"
							>
								{item.label}
							</button>
						))}
					</nav>

					<div className="hidden items-center justify-self-end gap-2 md:flex">
						<button
							type="button"
							onClick={() => setIsDemoModalOpen(true)}
							className="inline-flex h-9 items-center rounded-xl border border-[#d5e0f2] bg-white px-3.5 text-xs font-semibold text-[#0b1b3a] transition hover:border-[#2f6bff]/45 hover:text-[#2f6bff]"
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
									className="inline-flex h-9 items-center rounded-xl px-3.5 text-xs font-semibold text-slate-600 transition-colors hover:bg-white hover:text-[#0b1b3a]"
								>
									Sign In
								</Link>
								<Button
									onClick={() => navigate({ to: "/signup" })}
									className="yp-btn-shine h-9 rounded-xl bg-[#2f6bff] px-4 text-xs font-semibold text-white shadow-[0_8px_20px_rgba(47,107,255,0.28)] hover:bg-[#2457d6]"
								>
									Get Started
								</Button>
							</>
						)}
					</div>

					<button
						type="button"
						onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
						className="inline-flex size-10 items-center justify-center justify-self-end rounded-xl border border-[#dbe4f5] bg-white text-[#0b1b3a] shadow-sm md:hidden"
						aria-label="Toggle menu"
						aria-expanded={mobileMenuOpen}
					>
						{mobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
					</button>
				</div>

				{mobileMenuOpen ? (
					<div className="border-t border-[#e3ebf8] bg-white px-5 py-3 md:hidden sm:px-6">
						<div className="mx-auto flex max-w-[1440px] flex-col gap-0.5">
							{navItems.map((item) => (
								<button
									key={item.id}
									type="button"
									onClick={() => scrollToSection(item.id)}
									className={`rounded-xl px-3.5 py-3 text-left text-sm font-medium transition-colors ${
										activeSection === item.id
											? "bg-[#eef3ff] text-[#2f6bff]"
											: "text-[#0b1b3a] hover:bg-[#f4f7fc]"
									}`}
								>
									{item.label}
								</button>
							))}
						</div>
						<div className="mx-auto mt-2 grid max-w-[1440px] gap-2 border-t border-[#e8eef8] pt-3">
							<button
								type="button"
								onClick={() => {
									setMobileMenuOpen(false);
									setIsDemoModalOpen(true);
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

			<main className="relative z-10 pt-16">
				{/* Hero — first viewport: brand + CTA + full-bleed stage */}
				<section className="relative overflow-hidden">
					<div className="pointer-events-none absolute inset-0">
						<div className="absolute inset-x-0 top-0 h-[480px] bg-[radial-gradient(ellipse_85%_70%_at_50%_-8%,#c5d8ff_0%,rgba(243,246,251,0)_72%)]" />
						<div className="absolute left-[-8%] top-20 h-64 w-64 rounded-full bg-[#9ec0ff]/20 blur-3xl" />
						<div className="absolute right-[-6%] top-28 h-72 w-72 rounded-full bg-[#b9d4ff]/24 blur-3xl" />
					</div>

					<div className="relative mx-auto max-w-[1440px] px-5 pt-7 pb-0 sm:px-6 sm:pt-8 lg:px-10 lg:pt-9">
						<div className="mx-auto max-w-3xl text-center">
							<p className="yp-rise yp-display text-[12px] font-semibold tracking-[0.22em] text-[#2f6bff] uppercase">
								{productName}
							</p>
							<h1 className="yp-rise-2 mt-3 text-[2.15rem] font-semibold tracking-[-0.045em] text-[#0b1b3a] sm:text-[2.75rem] lg:text-[3.25rem] lg:leading-[1.06]">
								Secure every AI session.
								<br />
								<span className="text-[#2f6bff]">Govern every model call.</span>
							</h1>
							<p className="yp-rise-3 mx-auto mt-3.5 max-w-xl text-[14px] leading-relaxed text-slate-600 sm:text-[15px]">
								Endpoint protection for employee AI tools, and a drop-in gateway for production LLMs — one control plane for both.
							</p>
							<div className="yp-rise-3 mt-6 flex flex-col items-center justify-center gap-2.5 sm:flex-row">
								<button
									type="button"
									onClick={() => setIsDemoModalOpen(true)}
									className="yp-btn-shine inline-flex h-11 min-w-[172px] items-center justify-center gap-2 rounded-xl bg-[#2f6bff] px-6 text-sm font-semibold text-white shadow-[0_14px_34px_rgba(47,107,255,0.32)] transition hover:bg-[#2457d6]"
								>
									Schedule Demo
									<ArrowRight className="h-4 w-4" />
								</button>
								{isLoggedIn ? (
									<Button
										onClick={() => navigate({ to: "/workspace" })}
										className="h-11 min-w-[172px] rounded-xl border border-[#d0dae9] bg-white/90 px-6 text-sm font-semibold text-[#0b1b3a] shadow-sm backdrop-blur hover:bg-white"
									>
										Open Control Plane
									</Button>
								) : (
									<Button
										onClick={() => navigate({ to: "/signup" })}
										className="h-11 min-w-[172px] rounded-xl border border-[#d0dae9] bg-white/90 px-6 text-sm font-semibold text-[#0b1b3a] shadow-sm backdrop-blur hover:bg-white"
									>
										Start Free Trial
									</Button>
								)}
							</div>
							<div className="yp-rise-3 mt-5 flex flex-wrap items-center justify-center gap-x-4 gap-y-1.5 text-[10px] font-medium tracking-wide text-slate-500 uppercase">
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

					{/* Full-bleed product stage */}
					<div className="yp-soft relative mt-7 px-3 sm:mt-8 sm:px-4 lg:px-6">
						<div className="relative mx-auto max-w-[1500px] overflow-hidden rounded-t-[1.25rem] border border-b-0 border-[#b8c7de] bg-[#071225] shadow-[0_40px_100px_rgba(7,18,37,0.36)]">
							<div className="absolute inset-0 bg-[radial-gradient(ellipse_90%_70%_at_15%_0%,rgba(47,107,255,0.36),transparent_55%)]" />
							<div className="absolute inset-0 opacity-[0.1]" style={{ backgroundImage: "radial-gradient(circle at 1px 1px, #fff 1px, transparent 0)", backgroundSize: "22px 22px" }} />

							<div className="relative flex items-center justify-between border-b border-white/10 bg-white/[0.03] px-4 py-2 sm:px-5">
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
								<div className="border-b border-white/10 p-4 sm:p-5 lg:border-r lg:border-b-0">
									<div className="flex items-center justify-between gap-3">
										<div className="flex items-center gap-2 text-xs text-white/60">
											<span className="yp-live-dot size-2 rounded-full bg-emerald-400" />
											Control plane · live
										</div>
										<span className="rounded-md border border-white/10 bg-white/[0.04] px-2 py-0.5 font-mono text-[10px] text-white/40">us-east</span>
									</div>

									<div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
										{[
											{ label: "Overhead", value: "<0.8ms" },
											{ label: "Cache", value: "86.4%" },
											{ label: "Blocked", value: "14.2k" },
											{ label: "Compat", value: "100%" },
										].map((m) => (
											<div key={m.label} className="rounded-xl border border-white/10 bg-white/[0.045] px-3 py-2.5">
												<div className="text-[10px] font-medium tracking-[0.12em] text-white/40 uppercase">{m.label}</div>
												<div className="mt-0.5 font-mono text-[1rem] font-semibold tracking-tight text-white">{m.value}</div>
											</div>
										))}
									</div>

									<div className="mt-3 grid gap-2 sm:grid-cols-2">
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

								<div className="flex flex-col p-4 sm:p-5">
									<div className="flex items-center justify-between">
										<p className="text-[11px] font-semibold tracking-[0.14em] text-[#9cbcff] uppercase">Live activity</p>
										<span className="text-[11px] text-white/35">last 60s</span>
									</div>
									<div className="mt-3 space-y-1.5">
										{liveEvents.slice(0, 4).map((ev) => (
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
						{/* Soft fade into next section so the fold never looks clipped */}
						<div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-[#f3f6fb] to-transparent" />
					</div>
				</section>

				{/* Proof */}
				<section className="border-y border-[#d7e0ee] bg-white/70 backdrop-blur-sm">
					<div className="mx-auto grid max-w-[1440px] grid-cols-2 gap-8 px-5 py-11 sm:px-6 md:grid-cols-4 md:gap-0 md:divide-x md:divide-[#d7e0ee] lg:px-10">
						{[
							{ value: "50M+", label: "Prompts protected" },
							{ value: "<0.8ms", label: "Inspection overhead" },
							{ value: "85%", label: "API spend saved" },
							{ value: "99.99%", label: "Availability" },
						].map((item) => (
							<div key={item.label} className="text-center md:px-4">
								<div className="yp-display text-3xl font-semibold tracking-tight text-[#0b1b3a] sm:text-[2.05rem]">{item.value}</div>
								<div className="mt-1.5 text-[11px] font-medium tracking-wide text-slate-500 uppercase">{item.label}</div>
							</div>
						))}
					</div>
				</section>

				{/* Products */}
				<section id="products" className="scroll-mt-28 px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
					<div className="mx-auto max-w-[1440px]">
						<div className="max-w-3xl">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Platform</p>
							<h2 className="mt-3 text-3xl font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.35rem]">
								Two products. One architecture.
							</h2>
							<p className="mt-3 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
								Protect consumer AI on endpoints, and route production LLM traffic through a governed gateway.
							</p>
						</div>

						<div className="mt-8 grid gap-5 md:grid-cols-2">
							<article className="group flex h-full flex-col rounded-2xl border border-[#d5deed] bg-white p-7 transition-shadow hover:shadow-[0_20px_50px_rgba(15,23,42,0.06)] sm:p-8">
								<div className="flex items-center justify-between">
									<div className="flex size-11 items-center justify-center rounded-xl bg-[#2f6bff] text-white shadow-[0_10px_24px_rgba(47,107,255,0.28)]">
										<Shield className="h-5 w-5" />
									</div>
									<span className="text-[11px] font-semibold tracking-wide text-slate-400">01</span>
								</div>
								<h3 className="mt-5 text-xl font-semibold text-[#0b1b3a]">Browser Guard</h3>
								<p className="mt-2 text-sm leading-relaxed text-slate-600">
									Endpoint DLP for macOS and Windows. Protects confidential IP when employees use ChatGPT, Claude, Grok, Gemini, and custom AI portals.
								</p>
								<ul className="mt-5 flex-1 space-y-2.5">
									{[
										"Prompt redaction and policy blocking",
										"Document and source-code upload inspection",
										"Coverage across major consumer AI sites",
										"Silent fleet rollout via Jamf, Intune, or GPO",
									].map((item) => (
										<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
											<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
											{item}
										</li>
									))}
								</ul>
								<button
									type="button"
									onClick={() => setIsDemoModalOpen(true)}
									className="mt-6 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
								>
									Explore Browser Guard <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
								</button>
							</article>

							<article className="group flex h-full flex-col rounded-2xl border border-[#d5deed] bg-white p-7 transition-shadow hover:shadow-[0_20px_50px_rgba(15,23,42,0.06)] sm:p-8">
								<div className="flex items-center justify-between">
									<div className="flex size-11 items-center justify-center rounded-xl bg-[#0b1b3a] text-white">
										<Zap className="h-5 w-5" />
									</div>
									<span className="text-[11px] font-semibold tracking-wide text-slate-400">02</span>
								</div>
								<h3 className="mt-5 text-xl font-semibold text-[#0b1b3a]">Universal Gateway</h3>
								<p className="mt-2 text-sm leading-relaxed text-slate-600">
									Production LLM reverse proxy. Unifies routing, semantic caching, rate limits, and team virtual keys behind one OpenAI-compatible API.
								</p>
								<ul className="mt-5 flex-1 space-y-2.5">
									{[
										"One-line SDK drop-in across languages",
										"Semantic caching cuts token cost up to 85%",
										"Virtual keys with team and user spend caps",
										"Automatic cross-provider failover",
									].map((item) => (
										<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
											<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
											{item}
										</li>
									))}
								</ul>
								<button
									type="button"
									onClick={() => setIsDemoModalOpen(true)}
									className="mt-6 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
								>
									Explore Gateway <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
								</button>
							</article>
						</div>
					</div>
				</section>

				{/* Capabilities */}
				<section id="features" className="scroll-mt-28 border-y border-[#e4ebf5] bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
					<div className="mx-auto max-w-[1440px]">
						<div className="max-w-3xl">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Capabilities</p>
							<h2 className="mt-3 text-3xl font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.35rem]">
								Enterprise-ready from day one
							</h2>
							<p className="mt-3 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
								Security, spend control, and developer velocity in a single platform.
							</p>
						</div>
						<div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
							{[
								{ icon: <Lock className="h-5 w-5" />, title: "In-flight redaction", desc: "Credentials, PII, and source code sanitized before requests leave your perimeter." },
								{ icon: <Layers className="h-5 w-5" />, title: "Semantic caching", desc: "Equivalent prompts answered in under 10 ms at zero token cost." },
								{ icon: <Key className="h-5 w-5" />, title: "Virtual keys & quotas", desc: "Scoped keys for teams and services with hard spend limits." },
								{ icon: <Activity className="h-5 w-5" />, title: "Audit & tracing", desc: "Prompt metadata, tokens, latency, and policy events in one place." },
								{ icon: <Laptop className="h-5 w-5" />, title: "Cross-platform agents", desc: "Silent macOS and Windows installers for existing MDM fleets." },
								{ icon: <Cpu className="h-5 w-5" />, title: "Model fallbacks", desc: "Automatic failover chains keep apps online during provider outages." },
							].map((feature) => (
								<div key={feature.title} className="flex h-full flex-col rounded-2xl border border-[#e4ebf5] bg-[#f8fafc] p-5">
									<div className="flex size-10 items-center justify-center rounded-lg bg-[#eaf0ff] text-[#2f6bff]">{feature.icon}</div>
									<h3 className="mt-4 text-[15px] font-semibold text-[#0b1b3a]">{feature.title}</h3>
									<p className="mt-2 text-sm leading-relaxed text-slate-600">{feature.desc}</p>
								</div>
							))}
						</div>
					</div>
				</section>

				{/* Developers */}
				<section id="quickstart" className="scroll-mt-28 px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
					<div id="developers" className="scroll-mt-28" />
					<div className="mx-auto grid max-w-[1440px] items-start gap-8 lg:grid-cols-2 lg:gap-12 lg:items-center">
						<div>
							<p className="inline-flex items-center gap-2 text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">
								<Terminal className="h-3.5 w-3.5" />
								Developers
							</p>
							<h2 className="mt-3 text-3xl font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.35rem]">
								One line to route every model
							</h2>
							<p className="mt-3 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
								OpenAI-compatible. Point your base URL at the gateway to unlock caching, quotas, and multi-model failover — without SDK rewrites.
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
									onClick={() => handleCopyCode(codeExamples[codeTab])}
									className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 font-mono text-xs text-slate-300 hover:bg-white/8 hover:text-white"
								>
									{copiedCode ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
									{copiedCode ? "Copied" : "Copy"}
								</button>
							</div>
							<pre className="max-h-[280px] overflow-auto bg-[#05080f] p-5 font-mono text-xs leading-relaxed whitespace-pre text-slate-300">
								{codeExamples[codeTab]}
							</pre>
						</div>
					</div>
				</section>

				{/* Models */}
				<section id="models" className="scroll-mt-28 border-y border-[#e4ebf5] bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
					<div className="mx-auto max-w-[1440px]">
						<div className="max-w-3xl">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Models</p>
							<h2 className="mt-3 text-3xl font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.35rem]">
								One gateway. Every model.
							</h2>
							<p className="mt-3 text-sm leading-relaxed text-slate-600 sm:text-[15px]">
								The same API key reaches each provider — no separate console per model.
							</p>
						</div>
						<div className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
							{supportedModels.map((m) => (
								<div key={m.name} className="flex h-full flex-col rounded-xl border border-[#e4ebf5] bg-[#f8fafc] px-5 py-4 transition-colors hover:border-[#d5deed] hover:bg-white">
									<h3 className="text-sm font-semibold text-[#0b1b3a]">{m.name}</h3>
									<p className="mt-1.5 text-sm leading-relaxed text-slate-600">{m.note}</p>
								</div>
							))}
							{[
								{ title: "One virtual key", text: "Every provider on the same key. No per-model consoles." },
								{ title: "Automatic failover", text: "If a model is unavailable, traffic moves to the next in chain." },
								{ title: "Same SDK", text: "Keep the OpenAI client. Change only the base URL." },
							].map((item) => (
								<div key={item.title} className="flex h-full flex-col rounded-xl border border-[#d5deed] bg-white px-5 py-4">
									<h3 className="text-sm font-semibold text-[#0b1b3a]">{item.title}</h3>
									<p className="mt-1.5 text-sm leading-relaxed text-slate-600">{item.text}</p>
								</div>
							))}
						</div>
					</div>
				</section>

				{/* FAQ */}
				<section id="faq" className="scroll-mt-28 px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
					<div className="mx-auto grid max-w-[1440px] gap-10 lg:grid-cols-[minmax(260px,0.9fr)_1.4fr] lg:gap-14 lg:items-start">
						<div className="lg:sticky lg:top-28">
							<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">FAQ</p>
							<h2 className="mt-3 text-3xl font-semibold tracking-[-0.035em] text-[#0b1b3a] sm:text-[2.5rem]">
								Questions teams ask first
							</h2>
							<p className="mt-3 max-w-md text-sm leading-relaxed text-slate-600 sm:text-[15px]">
								Straight answers on Browser Guard, gateway spend, and fleet rollout.
							</p>
							<button
								type="button"
								onClick={() => setIsDemoModalOpen(true)}
								className="mt-6 inline-flex items-center gap-1.5 text-sm font-semibold text-[#2f6bff] transition-colors hover:text-[#2457d6]"
							>
								Still have questions? Book a demo
								<ArrowRight className="h-3.5 w-3.5" />
							</button>
						</div>
						<div className="w-full divide-y divide-[#e0e8f4] overflow-hidden rounded-2xl border border-[#d5deed] bg-white shadow-[0_12px_40px_rgba(15,23,42,0.04)]">
							{faqs.map((faq, idx) => (
								<div key={faq.q} className={openFaq === idx ? "bg-[#fafbfd]" : ""}>
									<button
										type="button"
										onClick={() => setOpenFaq(openFaq === idx ? null : idx)}
										className="flex w-full items-center justify-between gap-4 px-5 py-5 text-left text-sm font-semibold text-[#0b1b3a] transition-colors hover:bg-[#f7f9fc] sm:px-6"
									>
										<span className="pr-2 leading-snug">{faq.q}</span>
										<span
											className={`flex size-8 shrink-0 items-center justify-center rounded-lg border transition-colors ${
												openFaq === idx
													? "border-[#2f6bff]/30 bg-[#eef3ff] text-[#2f6bff]"
													: "border-[#e0e8f4] bg-[#f7f9fc] text-slate-400"
											}`}
										>
											<ChevronDown className={`h-4 w-4 transition-transform ${openFaq === idx ? "rotate-180" : ""}`} />
										</span>
									</button>
									{openFaq === idx ? (
										<div className="px-5 pb-5 text-sm leading-relaxed text-slate-600 sm:px-6 sm:pb-6">{faq.a}</div>
									) : null}
								</div>
							))}
						</div>
					</div>
				</section>

				{/* CTA */}
				<section className="px-5 pb-20 sm:px-6 lg:px-10">
					<div className="mx-auto max-w-[1440px]">
						<div className="relative overflow-hidden rounded-[1.35rem] bg-[#071225] px-8 py-14 text-center sm:px-12 sm:py-16">
							<div className="absolute inset-0 bg-[radial-gradient(ellipse_80%_90%_at_50%_-30%,rgba(47,107,255,0.5),transparent_58%)]" />
							<div className="relative">
								<h2 className="text-3xl font-semibold tracking-[-0.035em] text-white sm:text-[2.5rem]">
									Ready to standardize your AI perimeter?
								</h2>
								<p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-white/65 sm:text-[15px]">
									Talk with our team for a deployment plan, or start in the cloud sandbox today.
								</p>
								<div className="mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
									<button
										type="button"
										onClick={() => setIsDemoModalOpen(true)}
										className="yp-btn-shine inline-flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-white px-7 text-sm font-semibold text-[#071225] transition hover:bg-blue-50 sm:w-auto"
									>
										<Calendar className="h-4 w-4 text-[#2f6bff]" />
										Schedule a Demo
									</button>
									{isLoggedIn ? (
										<Button
											onClick={() => navigate({ to: "/workspace" })}
											className="h-12 w-full rounded-xl border border-white/20 bg-white/8 px-7 text-sm font-semibold text-white hover:bg-white/12 sm:w-auto"
										>
											Go to Workspace
										</Button>
									) : (
										<Button
											onClick={() => navigate({ to: "/signup" })}
											className="h-12 w-full rounded-xl border border-white/20 bg-white/8 px-7 text-sm font-semibold text-white hover:bg-white/12 sm:w-auto"
										>
											Get Started Free
										</Button>
									)}
								</div>
							</div>
						</div>
					</div>
				</section>
			</main>

			<footer className="border-t border-[#d7e0ee] bg-white">
				<div className="mx-auto max-w-[1440px] px-5 py-10 sm:px-6 lg:px-10">
					<div className="flex flex-col gap-8 lg:flex-row lg:items-start lg:justify-between">
						<div className="max-w-sm">
							<img src={companyLogoSrc} alt={companyFullName} className="h-8 w-auto object-contain" />
							<p className="mt-3 text-sm leading-relaxed text-slate-500">
								AI security for endpoints and production model traffic — built for security and platform teams.
							</p>
						</div>
						<div className="grid grid-cols-2 gap-8 sm:grid-cols-3 sm:gap-12">
							<div>
								<div className="text-[11px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Product</div>
								<div className="mt-3 flex flex-col gap-2 text-sm text-slate-600">
									<button type="button" onClick={() => scrollToSection("products")} className="text-left hover:text-[#2f6bff]">
										Products
									</button>
									<button type="button" onClick={() => scrollToSection("features")} className="text-left hover:text-[#2f6bff]">
										Capabilities
									</button>
									<button type="button" onClick={() => scrollToSection("models")} className="text-left hover:text-[#2f6bff]">
										Models
									</button>
								</div>
							</div>
							<div>
								<div className="text-[11px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Developers</div>
								<div className="mt-3 flex flex-col gap-2 text-sm text-slate-600">
									<button type="button" onClick={() => scrollToSection("quickstart")} className="text-left hover:text-[#2f6bff]">
										Quickstart
									</button>
									<button type="button" onClick={() => scrollToSection("faq")} className="text-left hover:text-[#2f6bff]">
										FAQ
									</button>
								</div>
							</div>
							<div>
								<div className="text-[11px] font-semibold tracking-[0.14em] text-slate-400 uppercase">Account</div>
								<div className="mt-3 flex flex-col gap-2 text-sm text-slate-600">
									<button type="button" onClick={() => setIsDemoModalOpen(true)} className="text-left hover:text-[#2f6bff]">
										Book Demo
									</button>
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
						<span className="tracking-wide text-slate-400 uppercase">Enterprise AI perimeter</span>
					</div>
				</div>
			</footer>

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
	);
}
