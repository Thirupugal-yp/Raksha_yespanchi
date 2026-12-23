const STEPS = [
	{
		n: "01",
		title: "Install Browser Guard",
		text: "Deploy lightweight agents on macOS and Windows so sensitive data never leaves company devices.",
	},
	{
		n: "02",
		title: "Route through Gateway",
		text: "Point your AI apps to one OpenAI-compatible URL to enable caching, quotas, and failover.",
	},
	{
		n: "03",
		title: "Govern centrally",
		text: "Manage virtual keys, safety rules, and audit logs from a single control plane.",
	},
];

export function HowItWorks() {
	return (
		<section className="border-y border-[#e8eef6] bg-[#f8fafc] px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
			<div className="mx-auto max-w-[1440px]">
				<div className="mx-auto max-w-2xl text-center">
					<p className="text-[12px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">How it works</p>
					<h2 className="mt-3 text-[1.85rem] font-semibold tracking-[-0.03em] text-[#0b1b3a] sm:text-[2.3rem]">
						Three simple steps
					</h2>
				</div>

				<div className="mt-10 grid gap-5 lg:grid-cols-3">
					{STEPS.map((step) => (
						<div
							key={step.n}
							className="yp-card-lift flex h-full flex-col rounded-2xl border border-[#d5deed] bg-white p-6 text-left"
						>
							<span className="inline-flex w-fit rounded-md bg-[#eaf0ff] px-2.5 py-1 font-mono text-xs font-semibold text-[#2f6bff]">
								{step.n}
							</span>
							<h3 className="mt-4 text-lg font-semibold text-[#0b1b3a]">{step.title}</h3>
							<p className="mt-2 text-sm leading-relaxed text-slate-600">{step.text}</p>
						</div>
					))}
				</div>
			</div>
		</section>
	);
}
