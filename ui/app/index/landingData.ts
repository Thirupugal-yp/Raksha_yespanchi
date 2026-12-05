export type LandingNavId = "home" | "products" | "capabilities" | "developers" | "models" | "faq";

export const NAV_ITEMS: {
	id: LandingNavId;
	label: string;
	to: "/" | "/products" | "/capabilities" | "/developers" | "/models" | "/faq";
}[] = [
	{ id: "home", label: "Home", to: "/" },
	{ id: "products", label: "Products", to: "/products" },
	{ id: "capabilities", label: "Capabilities", to: "/capabilities" },
	{ id: "developers", label: "Developers", to: "/developers" },
	{ id: "models", label: "Models", to: "/models" },
	{ id: "faq", label: "FAQ", to: "/faq" },
];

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
	{ name: "OpenAI GPT-4o", note: "Chat, tools, and vision on one route." },
	{ name: "Anthropic Claude 3.7", note: "Long context and careful reasoning." },
	{ name: "Google Gemini 2.0", note: "Multimodal requests on the same API." },
	{ name: "DeepSeek R1", note: "Reasoning models without a second client." },
	{ name: "Meta Llama 3.3", note: "Open models behind the same virtual key." },
	{ name: "Mistral Large", note: "Additional providers on the same gateway." },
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
.yp-rise { animation: yp-rise 750ms cubic-bezier(0.22, 1, 0.36, 1) both; }
.yp-rise-2 { animation: yp-rise 800ms cubic-bezier(0.22, 1, 0.36, 1) 90ms both; }
.yp-rise-3 { animation: yp-rise 850ms cubic-bezier(0.22, 1, 0.36, 1) 160ms both; }
.yp-soft { animation: yp-soft 900ms cubic-bezier(0.22, 1, 0.36, 1) 180ms both; }
.yp-float { animation: yp-float 5s ease-in-out infinite; }
.yp-float-delay { animation: yp-float 5.8s ease-in-out 0.6s infinite; }
.yp-bar-in { animation: yp-bar-in 600ms cubic-bezier(0.22, 1, 0.36, 1) both; }
@media (prefers-reduced-motion: reduce) {
	.yp-rise, .yp-rise-2, .yp-rise-3, .yp-soft, .yp-bar-in, .yp-float, .yp-float-delay {
		animation: none !important;
		opacity: 1 !important;
		transform: none !important;
	}
}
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
.yp-landing .goog-te-banner-frame,
.yp-landing #google_translate_element,
.yp-landing .skiptranslate { display: none !important; }
body > .skiptranslate, body > .goog-te-banner-frame { display: none !important; }
`;
