export type LandingNavId =
	| "home"
	| "products"
	| "capabilities"
	| "developers"
	| "models"
	| "pricing"
	| "security"
	| "faq"
	| "book-demo";

export const NAV_ITEMS: {
	id: LandingNavId;
	label: string;
	to: "/" | "/products" | "/capabilities" | "/developers" | "/models" | "/pricing" | "/security" | "/faq";
}[] = [
	{ id: "home", label: "Home", to: "/" },
	{ id: "products", label: "Products", to: "/products" },
	{ id: "capabilities", label: "Capabilities", to: "/capabilities" },
	{ id: "developers", label: "Developers", to: "/developers" },
	{ id: "models", label: "Models", to: "/models" },
	{ id: "pricing", label: "Pricing", to: "/pricing" },
	{ id: "faq", label: "FAQ", to: "/faq" },
];

export const PAGE_META: Record<LandingNavId, { title: string; description: string }> = {
	home: {
		title: "YP-RAKSHA — Secure every AI session",
		description: "Endpoint protection for employee AI tools and a governed gateway for production LLMs.",
	},
	products: {
		title: "Products — Browser Guard & Universal Gateway | YP-RAKSHA",
		description: "Endpoint DLP for consumer AI tools and an OpenAI-compatible production LLM gateway.",
	},
	capabilities: {
		title: "Capabilities | YP-RAKSHA",
		description: "Redaction, semantic caching, virtual keys, audit, agents, and model failover.",
	},
	developers: {
		title: "Developers — OpenAI-compatible quickstart | YP-RAKSHA",
		description: "Point your base URL at the gateway. Caching, quotas, and failover without SDK rewrites.",
	},
	models: {
		title: "Models | YP-RAKSHA",
		description: "One virtual key across OpenAI, Anthropic, Gemini, DeepSeek, Llama, and Mistral.",
	},
	pricing: {
		title: "Pricing | YP-RAKSHA",
		description: "Cloud sandbox, enterprise, and on-prem deployment options for security and platform teams.",
	},
	security: {
		title: "Security & Compliance | YP-RAKSHA",
		description: "SOC 2 ready controls, HIPAA/GDPR patterns, and on-prem or private VPC deployment.",
	},
	faq: {
		title: "FAQ | YP-RAKSHA",
		description: "Answers on Browser Guard, gateway spend, and fleet rollout.",
	},
	"book-demo": {
		title: "Book a Demo | YP-RAKSHA",
		description: "Schedule a 20-minute architecture walkthrough of Browser Guard and the Universal AI Gateway.",
	},
};

export const TRUST_LOGOS = ["Northwind Bank", "Helix Health", "Apex Cloud", "Meridian Legal", "Orbit Systems", "Vertex Labs"];

export const LIVE_EVENTS = [
	{ t: "14:02:11", msg: "PII redacted · chatgpt.com", tone: "ok" as const },
	{ t: "14:02:08", msg: "File scan passed · claude.ai", tone: "ok" as const },
	{ t: "14:01:54", msg: "Policy blocked · secrets upload", tone: "block" as const },
	{ t: "14:01:41", msg: "Cache hit · 0 tokens billed", tone: "ok" as const },
	{ t: "14:01:22", msg: "VK budget warn · eng-team", tone: "warn" as const },
];

export const PROOF_STATS = [
	{ value: "50M+", label: "Prompts protected" },
	{ value: "<0.8ms", label: "Inspection overhead" },
	{ value: "85%", label: "API spend saved" },
	{ value: "99.99%", label: "Availability" },
];

export const ROI_POINTS = [
	{ value: "85%", label: "Typical LLM spend reduction", detail: "Semantic cache hits return in under 10 ms with zero provider tokens." },
	{ value: "14.2k", label: "Risky prompts blocked / day", detail: "Secrets, PII, and policy violations stopped before they leave the perimeter." },
	{ value: "1 week", label: "Average fleet rollout", detail: "Silent macOS/Windows agents via Intune, Jamf, Kandji, or GPO." },
];

export const COMPARE_ROWS = [
	{ feature: "Protect ChatGPT / Claude / Gemini / Grok", guard: true, gateway: false, both: true },
	{ feature: "Prompt & attachment inspection", guard: true, gateway: false, both: true },
	{ feature: "OpenAI-compatible production API", guard: false, gateway: true, both: true },
	{ feature: "Semantic caching & spend caps", guard: false, gateway: true, both: true },
	{ feature: "Virtual keys & team quotas", guard: false, gateway: true, both: true },
	{ feature: "Unified audit & control plane", guard: true, gateway: true, both: true },
];

export const COMPLIANCE_ITEMS = [
	{ title: "SOC 2 ready", text: "Control mapping for access, logging, change management, and vendor review." },
	{ title: "HIPAA & GDPR patterns", text: "Redaction, retention, and residency options for regulated workloads." },
	{ title: "On-prem / private VPC", text: "Go binary + PostgreSQL on Kubernetes, Docker, or air-gapped metal." },
	{ title: "Audit trail", text: "Prompt metadata, tokens, latency, and policy events in one place." },
];

export const PRICING_PLANS = [
	{
		id: "sandbox",
		name: "Cloud sandbox",
		price: "Free trial",
		blurb: "Evaluate gateway routing, caching, and virtual keys in a hosted sandbox.",
		cta: "Start Free Trial",
		href: "/signup" as const,
		featured: false,
		items: ["OpenAI-compatible API", "Semantic cache preview", "Shared tenant limits", "Community support"],
	},
	{
		id: "enterprise",
		name: "Enterprise",
		price: "Custom",
		blurb: "Browser Guard + Gateway with SSO, policies, and dedicated success.",
		cta: "Contact Sales",
		href: "/book-demo" as const,
		featured: true,
		items: ["Browser Guard fleet agents", "Hard spend & policy controls", "SSO / RBAC", "Priority SLA & onboarding"],
	},
	{
		id: "onprem",
		name: "On-prem / VPC",
		price: "Custom",
		blurb: "Air-gapped or private cloud deployment for regulated environments.",
		cta: "Book Architecture Call",
		href: "/book-demo" as const,
		featured: false,
		items: ["Self-hosted control plane", "Private model routes", "Custom retention", "Security review pack"],
	},
];

export const CODE_EXAMPLES = {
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

export const SUPPORTED_MODELS = [
	{ name: "OpenAI GPT-4o", provider: "OpenAI", modality: "Chat · Tools · Vision", note: "Chat, tools, and vision on one route." },
	{ name: "Anthropic Claude 3.7", provider: "Anthropic", modality: "Chat · Long context", note: "Long context and careful reasoning." },
	{ name: "Google Gemini 2.0", provider: "Google", modality: "Multimodal", note: "Multimodal requests on the same API." },
	{ name: "DeepSeek R1", provider: "DeepSeek", modality: "Reasoning", note: "Reasoning models without a second client." },
	{ name: "Meta Llama 3.3", provider: "Meta", modality: "Open weights", note: "Open models behind the same virtual key." },
	{ name: "Mistral Large", provider: "Mistral", modality: "Chat", note: "Additional providers on the same gateway." },
];

export const FAQS = [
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

export const LANDING_STYLE = `
.yp-landing h1, .yp-landing h2, .yp-landing h3, .yp-landing .yp-display {
	font-family: "Outfit", "DM Sans", ui-sans-serif, system-ui, sans-serif;
}
@keyframes yp-rise {
	from { opacity: 0; transform: translateY(18px); }
	to { opacity: 1; transform: translateY(0); }
}
@keyframes yp-soft {
	from { opacity: 0; transform: translateY(10px) scale(0.985); }
	to { opacity: 1; transform: translateY(0) scale(1); }
}
@keyframes yp-float {
	0%, 100% { transform: translateY(0); }
	50% { transform: translateY(-6px); }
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
@keyframes yp-tick {
	0% { opacity: 0; transform: translateY(6px); }
	12%, 88% { opacity: 1; transform: translateY(0); }
	100% { opacity: 0; transform: translateY(-4px); }
}
@keyframes yp-film {
	0% { transform: translateX(0); }
	100% { transform: translateX(-50%); }
}
@keyframes yp-hero-scan {
	0% { transform: translateY(0); opacity: 0; }
	8% { opacity: 0.7; }
	50% { opacity: 0.35; }
	100% { transform: translateY(100vh); opacity: 0; }
}
@keyframes yp-grid-drift {
	0% { background-position: 0 0, 0 0; }
	100% { background-position: 56px 56px, 56px 56px; }
}
@keyframes yp-orbit {
	from { transform: rotate(0deg); }
	to { transform: rotate(360deg); }
}
@keyframes yp-node-pulse {
	0%, 100% { transform: scale(1); opacity: 1; }
	50% { transform: scale(1.15); opacity: 0.75; }
}
@keyframes yp-wave-travel {
	0% { stroke-dashoffset: 0; }
	100% { stroke-dashoffset: -2200; }
}
.yp-film-track {
	animation: yp-film 42s linear infinite;
}
.yp-film-track-rev {
	animation: yp-film 55s linear infinite reverse;
}
.yp-film-track:hover,
.yp-film-track-rev:hover {
	animation-play-state: paused;
}
.yp-brand-marquee {
	mask-image: linear-gradient(90deg, transparent, #000 10%, #000 90%, transparent);
}
.yp-hero-stage {
	animation: yp-soft 1000ms cubic-bezier(0.22, 1, 0.36, 1) 200ms both;
}
.yp-hero-scan {
	animation: yp-hero-scan 7.5s cubic-bezier(0.4, 0, 0.2, 1) infinite;
}
.yp-hero-grid {
	animation: yp-grid-drift 28s linear infinite;
}
.yp-orbit {
	animation: yp-orbit 48s linear infinite;
}
.yp-orbit-delay {
	animation: yp-orbit 72s linear infinite reverse;
}
.yp-node {
	animation: yp-node-pulse 2.8s ease-in-out infinite;
}
.yp-wave-base {
	fill: none;
	stroke-linecap: round;
	opacity: 0.35;
}
.yp-wave-beam {
	fill: none;
	stroke-linecap: round;
	stroke-dasharray: 120 2080;
	filter: drop-shadow(0 0 6px rgba(212, 175, 55, 0.35));
	animation: yp-wave-travel 9s linear infinite;
}
.yp-wave-beam-2 {
	stroke-dasharray: 90 2110;
	animation: yp-wave-travel 12s linear infinite reverse;
	filter: drop-shadow(0 0 5px rgba(148, 163, 184, 0.35));
}
.yp-wave-beam-3 {
	stroke-dasharray: 70 2130;
	animation: yp-wave-travel 15s linear infinite;
	filter: drop-shadow(0 0 4px rgba(212, 175, 55, 0.25));
}
.yp-wave-beam-4 {
	stroke-dasharray: 100 2100;
	animation: yp-wave-travel 11s linear infinite reverse;
	filter: drop-shadow(0 0 5px rgba(100, 155, 255, 0.35));
}
.yp-wave-beam-fast {
	stroke-dasharray: 100 2100;
	animation: yp-wave-travel 6.5s linear infinite;
	filter: drop-shadow(0 0 6px rgba(100, 155, 255, 0.45));
}
.yp-wave-beam-slow {
	stroke-dasharray: 140 2060;
	animation: yp-wave-travel 18s linear infinite;
	filter: drop-shadow(0 0 5px rgba(212, 175, 55, 0.3));
}
.yp-rise { animation: yp-rise 750ms cubic-bezier(0.22, 1, 0.36, 1) both; }
.yp-rise-2 { animation: yp-rise 800ms cubic-bezier(0.22, 1, 0.36, 1) 90ms both; }
.yp-rise-3 { animation: yp-rise 850ms cubic-bezier(0.22, 1, 0.36, 1) 160ms both; }
.yp-soft { animation: yp-soft 900ms cubic-bezier(0.22, 1, 0.36, 1) 180ms both; }
.yp-float { animation: yp-float 5s ease-in-out infinite; }
.yp-float-delay { animation: yp-float 5.8s ease-in-out 0.6s infinite; }
.yp-bar-in { animation: yp-bar-in 600ms cubic-bezier(0.22, 1, 0.36, 1) both; }
.yp-card-lift { transition: transform 200ms ease, box-shadow 200ms ease; }
.yp-card-lift:hover { transform: translateY(-3px); box-shadow: 0 20px 48px rgba(15, 23, 42, 0.1); }
@media (prefers-reduced-motion: reduce) {
	.yp-rise, .yp-rise-2, .yp-rise-3, .yp-soft, .yp-bar-in, .yp-float, .yp-float-delay, .yp-film-track, .yp-film-track-rev, .yp-hero-scan, .yp-hero-grid, .yp-orbit, .yp-orbit-delay, .yp-node, .yp-hero-stage, .yp-wave-beam, .yp-wave-beam-2, .yp-wave-beam-3, .yp-wave-beam-4, .yp-wave-beam-fast, .yp-wave-beam-slow {
		animation: none !important;
		opacity: 1 !important;
		transform: none !important;
		stroke-dasharray: none !important;
		filter: none !important;
	}
	.yp-card-lift:hover { transform: none; }
}
.yp-live-dot { animation: yp-pulse 1.8s ease-in-out infinite; }
/* Shared landing buttons — one size/radius/weight everywhere */
.yp-btn {
	display: inline-flex;
	align-items: center;
	justify-content: center;
	gap: 0.5rem;
	height: 2.5rem;
	padding: 0 1rem;
	border-radius: 0.5rem;
	border: 1px solid transparent;
	font-size: 0.875rem;
	font-weight: 600;
	line-height: 1;
	white-space: nowrap;
	transition: background-color 150ms ease, border-color 150ms ease, color 150ms ease;
	cursor: pointer;
	text-decoration: none;
}
.yp-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.yp-btn-sm { height: 2.25rem; padding: 0 0.875rem; font-size: 0.75rem; }
.yp-btn-block { width: 100%; }
.yp-btn-primary {
	background: #2f6bff;
	border-color: #2f6bff;
	color: #ffffff;
}
.yp-btn-primary:hover { background: #2457d6; border-color: #2457d6; color: #ffffff; }
.yp-btn-secondary {
	background: #ffffff;
	border-color: #d5deed;
	color: #0b1b3a;
}
.yp-btn-secondary:hover { border-color: rgba(47, 107, 255, 0.45); color: #0b1b3a; }
.yp-btn-ghost {
	background: rgba(255, 255, 255, 0.06);
	border-color: rgba(255, 255, 255, 0.22);
	color: #ffffff;
}
.yp-btn-ghost:hover { background: rgba(255, 255, 255, 0.12); color: #ffffff; }
.yp-btn-inverse {
	background: #ffffff;
	border-color: #ffffff;
	color: #071225;
}
.yp-btn-inverse:hover { background: #eef3ff; border-color: #eef3ff; color: #071225; }
.yp-btn-shine { position: relative; overflow: hidden; }
.yp-btn-shine::after {
	content: "";
	position: absolute;
	inset: 0;
	background: linear-gradient(105deg, transparent 40%, rgba(255,255,255,0.28) 50%, transparent 60%);
	transform: translateX(-120%);
	pointer-events: none;
}
.yp-btn-shine:hover::after { animation: yp-shine 700ms ease; }
.yp-glass {
	background: rgba(255, 255, 255, 0.72);
	backdrop-filter: blur(16px);
	border: 1px solid rgba(213, 222, 237, 0.9);
	box-shadow: 0 18px 50px rgba(15, 23, 42, 0.08);
}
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
[data-dark-nav="true"] .yp-nav-link {
	color: rgba(255, 255, 255, 0.75) !important;
}
[data-dark-nav="true"] .yp-nav-link:hover {
	color: #ffffff !important;
}
[data-dark-nav="true"] .yp-nav-link[data-active="true"] {
	color: #ffffff !important;
}
[data-dark-nav="true"] .yp-nav-link[data-active="true"]::after {
	background: #d4af37;
}
.yp-feed-row {
	animation: yp-rise 700ms cubic-bezier(0.22, 1, 0.36, 1) both;
}
@media (prefers-reduced-motion: reduce) {
	.yp-feed-row { animation: none !important; opacity: 1 !important; transform: none !important; }
}
.yp-sticky-demo {
	position: fixed;
	right: 1.25rem;
	bottom: 1.25rem;
	z-index: 40;
	animation: yp-rise 500ms ease both;
}
.yp-landing .goog-te-banner-frame,
.yp-landing #google_translate_element,
.yp-landing .skiptranslate { display: none !important; }
body > .skiptranslate, body > .goog-te-banner-frame { display: none !important; }
`;
