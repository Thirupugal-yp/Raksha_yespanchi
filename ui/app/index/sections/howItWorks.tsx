const STEPS = [
	{
		n: "01",
		title: "Install Browser Guard",
		text: "Silent agents on macOS and Windows. Secrets stay inside the perimeter.",
	},
	{
		n: "02",
		title: "Route via Gateway",
		text: "Point SDKs at one OpenAI-compatible base URL. Cache and quotas turn on.",
	},
	{
		n: "03",
		title: "Govern centrally",
		text: "Virtual keys, policies, and audit trails in a single control plane.",
	},
];

export function HowItWorks() {
	return (
		<section className="border-y border-[#e8eef6] bg-[#f8fafc] px-5 py-20 sm:px-6 lg:px-10 lg:py-24">
			<div className="mx-auto max-w-[1200px]">
				<div className="mx-auto max-w-2xl text-center">
					<p className="text-[13px] font-semibold tracking-[0.16em] text-[#2f6bff] uppercase">How it works</p>
					<h2 className="mt-4 text-[2rem] font-semibold tracking-[-0.035em] text-[#0a1628] sm:text-[2.45rem]">
						Three clear steps
					</h2>
				</div>

				<div className="mt-14 grid gap-12 lg:grid-cols-3">
					{STEPS.map((step) => (
						<div key={step.n} className="text-center lg:text-left">
							<span className="font-mono text-base font-semibold text-[#2f6bff]">{step.n}</span>
							<h3 className="mt-4 text-lg font-semibold text-[#0a1628]">{step.title}</h3>
							<p className="mt-2.5 text-[15px] leading-relaxed text-slate-500">{step.text}</p>
						</div>
					))}
				</div>
			</div>
		</section>
	);
}
