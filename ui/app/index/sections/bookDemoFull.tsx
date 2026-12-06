import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CheckCircle2, Loader2 } from "lucide-react";
import { useState } from "react";
import { getApiBaseUrl } from "@/lib/utils/port";
import { useLanding } from "../landingShell";

export function BookDemoFull() {
	const { productName } = useLanding();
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

	return (
		<section className="relative -mt-16 flex min-h-[100svh] flex-col bg-white pt-16">
			{/* Full-bleed split — no tall hero + mid-cut form card */}
			<div className="relative flex min-h-0 flex-1 flex-col border-b border-[#d8e0ec] lg:flex-row">
				{/* Left: agenda / pitch */}
				<div className="relative flex flex-col justify-center bg-[#070f1f] px-5 py-8 text-white sm:px-6 lg:w-[42%] lg:px-10 lg:py-10">
					<div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_70%_60%_at_70%_20%,rgba(47,107,255,0.28),transparent_58%)]" />
					<div className="relative">
						<p className="yp-rise yp-display text-[12px] font-semibold tracking-[0.08em] text-[#d4af37]">{productName}</p>
						<p className="yp-rise mt-2 text-[11px] font-semibold tracking-[0.18em] text-[#9cbcff] uppercase">Book demo</p>
						<h1 className="yp-rise-2 mt-2 max-w-md text-[1.55rem] font-semibold tracking-[-0.035em] text-white sm:text-[1.85rem] lg:text-[2rem] lg:leading-[1.15]">
							Schedule an enterprise walkthrough
						</h1>
						<p className="yp-rise-3 mt-2.5 max-w-sm text-[13px] leading-relaxed text-white/55">
							20 minutes on Browser Guard, Universal Gateway, and deployment options.
						</p>
						<ul className="yp-rise-3 mt-5 space-y-2.5">
							{[
								"Endpoint DLP for consumer AI tools",
								"Gateway routing, cache, virtual keys",
								"On-prem / VPC deployment patterns",
								"Security review & rollout plan",
							].map((item) => (
								<li key={item} className="flex items-start gap-2 text-[13px] text-white/75">
									<CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#2f6bff]" />
									{item}
								</li>
							))}
						</ul>
						<p className="yp-rise-3 mt-5 text-[12px] text-white/40">
							Prefer email?{" "}
							<a className="font-semibold text-[#9cbcff] hover:text-white" href="mailto:sales@yp-raksha.com">
								sales@yp-raksha.com
							</a>
						</p>
					</div>
				</div>

				{/* Right: form — full height, no floating cut card */}
				<div className="flex flex-1 flex-col justify-center bg-white px-5 py-7 sm:px-6 lg:px-10 lg:py-8">
					<div className="mx-auto w-full max-w-lg">
						{demoSubmitted ? (
							<div className="space-y-3 py-6 text-center">
								<div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-emerald-500/30 bg-emerald-500/15 text-emerald-600">
									<CheckCircle2 className="h-6 w-6" />
								</div>
								<h3 className="text-base font-semibold text-[#0b1b3a]">Invitation sent.</h3>
								<p className="text-sm text-slate-600">Our team will follow up shortly with calendar options.</p>
							</div>
						) : (
							<form onSubmit={handleDemoSubmit} className="space-y-3">
								<div>
									<p className="text-[11px] font-semibold tracking-[0.18em] text-[#2f6bff] uppercase">Request</p>
									<h2 className="mt-1 text-lg font-semibold tracking-[-0.03em] text-[#0b1b3a]">Book your walkthrough</h2>
								</div>
								{demoError ? (
									<div className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-700">{demoError}</div>
								) : null}
								<div className="grid gap-3 sm:grid-cols-2">
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Full Name *</label>
										<Input
											required
											value={demoForm.fullName}
											onChange={(e) => setDemoForm({ ...demoForm, fullName: e.target.value })}
											className="h-9 rounded-lg border-[#e3ebf8] bg-[#f8fafc] text-sm"
										/>
									</div>
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Work Email *</label>
										<Input
											type="email"
											required
											value={demoForm.email}
											onChange={(e) => setDemoForm({ ...demoForm, email: e.target.value })}
											className="h-9 rounded-lg border-[#e3ebf8] bg-[#f8fafc] text-sm"
										/>
									</div>
								</div>
								<div className="grid gap-3 sm:grid-cols-2">
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Company</label>
										<Input
											value={demoForm.company}
											onChange={(e) => setDemoForm({ ...demoForm, company: e.target.value })}
											className="h-9 rounded-lg border-[#e3ebf8] bg-[#f8fafc] text-sm"
										/>
									</div>
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Team Size</label>
										<select
											value={demoForm.teamSize}
											onChange={(e) => setDemoForm({ ...demoForm, teamSize: e.target.value })}
											className="h-9 w-full rounded-lg border border-[#e3ebf8] bg-[#f8fafc] px-2.5 text-sm"
										>
											<option value="1-50">1 - 50</option>
											<option value="50-250">50 - 250</option>
											<option value="250-1000">250 - 1,000</option>
											<option value="1000+">1,000+</option>
										</select>
									</div>
								</div>
								<div className="space-y-1">
									<label className="text-xs font-semibold text-slate-700">Primary focus</label>
									<div className="grid grid-cols-3 gap-2">
										{[
											{ id: "guard", label: "Browser DLP" },
											{ id: "gateway", label: "AI Gateway" },
											{ id: "both", label: "Both" },
										].map((opt) => (
											<button
												type="button"
												key={opt.id}
												onClick={() => setDemoForm({ ...demoForm, interest: opt.id })}
												className={`rounded-lg border px-2 py-1.5 text-xs font-medium ${
													demoForm.interest === opt.id
														? "border-[#2f6bff] bg-[#eef3ff] font-semibold text-[#2f6bff]"
														: "border-[#e3ebf8] bg-[#f8fafc] text-slate-500"
												}`}
											>
												{opt.label}
											</button>
										))}
									</div>
								</div>
								<div className="space-y-1">
									<label className="text-xs font-semibold text-slate-700">Notes</label>
									<textarea
										rows={2}
										value={demoForm.notes}
										onChange={(e) => setDemoForm({ ...demoForm, notes: e.target.value })}
										className="w-full resize-none rounded-lg border border-[#e3ebf8] bg-[#f8fafc] p-2.5 text-sm"
										placeholder="Current models, MDM, or security requirements..."
									/>
								</div>
								<Button
									type="submit"
									disabled={isSubmittingDemo}
									className="h-10 w-full rounded-xl bg-[#2f6bff] text-sm font-semibold text-white hover:bg-[#2457d6]"
								>
									{isSubmittingDemo ? (
										<span className="inline-flex items-center gap-1.5">
											<Loader2 className="h-4 w-4 animate-spin" />
											Scheduling...
										</span>
									) : (
										"Submit request"
									)}
								</Button>
							</form>
						)}
					</div>
				</div>
			</div>
		</section>
	);
}
