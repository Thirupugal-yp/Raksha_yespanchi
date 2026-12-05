import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CheckCircle2, Loader2 } from "lucide-react";
import { useState } from "react";
import { getApiBaseUrl } from "@/lib/utils/port";
import { PageHero } from "./pageHero";

export function BookDemoFull() {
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
		<>
			<PageHero
				eyebrow="Book demo"
				title="Schedule an enterprise walkthrough"
				subtitle="A 20-minute architecture session covering Browser Guard, Universal Gateway, and deployment options."
				showCta={false}
			/>
			<section className="border-b border-[#e4ebf5] bg-white px-5 py-14 sm:px-6 lg:px-10 lg:py-16">
				<div className="mx-auto grid max-w-[1440px] gap-10 lg:grid-cols-[0.9fr_1.1fr] lg:items-start">
					<div>
						<h2 className="text-xl font-semibold text-[#0b1b3a]">What we’ll cover</h2>
						<ul className="mt-4 space-y-3">
							{[
								"Endpoint DLP coverage for consumer AI tools",
								"Gateway routing, cache, and virtual keys",
								"On-prem / VPC deployment patterns",
								"Security review checklist and rollout plan",
							].map((item) => (
								<li key={item} className="flex items-start gap-2 text-sm text-slate-700">
									<CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#2f6bff]" />
									{item}
								</li>
							))}
						</ul>
						<p className="mt-6 text-sm text-slate-500">
							Prefer email?{" "}
							<a className="font-semibold text-[#2f6bff]" href="mailto:sales@yp-raksha.com">
								sales@yp-raksha.com
							</a>
						</p>
					</div>

					<div className="rounded-2xl border border-[#d5deed] bg-[#f8fafc] p-6 shadow-sm sm:p-8">
						{demoSubmitted ? (
							<div className="space-y-3 py-10 text-center">
								<div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-emerald-500/30 bg-emerald-500/15 text-emerald-600">
									<CheckCircle2 className="h-6 w-6" />
								</div>
								<h3 className="text-base font-semibold text-[#0b1b3a]">Invitation sent.</h3>
								<p className="text-sm text-slate-600">Our team will follow up shortly with calendar options.</p>
							</div>
						) : (
							<form onSubmit={handleDemoSubmit} className="space-y-4">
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
											className="h-10 rounded-lg border-[#e3ebf8] bg-white text-sm"
										/>
									</div>
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Work Email *</label>
										<Input
											type="email"
											required
											value={demoForm.email}
											onChange={(e) => setDemoForm({ ...demoForm, email: e.target.value })}
											className="h-10 rounded-lg border-[#e3ebf8] bg-white text-sm"
										/>
									</div>
								</div>
								<div className="grid gap-3 sm:grid-cols-2">
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Company</label>
										<Input
											value={demoForm.company}
											onChange={(e) => setDemoForm({ ...demoForm, company: e.target.value })}
											className="h-10 rounded-lg border-[#e3ebf8] bg-white text-sm"
										/>
									</div>
									<div className="space-y-1">
										<label className="text-xs font-semibold text-slate-700">Team Size</label>
										<select
											value={demoForm.teamSize}
											onChange={(e) => setDemoForm({ ...demoForm, teamSize: e.target.value })}
											className="h-10 w-full rounded-lg border border-[#e3ebf8] bg-white px-2.5 text-sm"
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
												className={`rounded-lg border px-2 py-2 text-xs font-medium ${
													demoForm.interest === opt.id
														? "border-[#2f6bff] bg-[#eef3ff] font-semibold text-[#2f6bff]"
														: "border-[#e3ebf8] bg-white text-slate-500"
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
										rows={3}
										value={demoForm.notes}
										onChange={(e) => setDemoForm({ ...demoForm, notes: e.target.value })}
										className="w-full resize-none rounded-lg border border-[#e3ebf8] bg-white p-2.5 text-sm"
										placeholder="Current models, MDM, or security requirements..."
									/>
								</div>
								<Button
									type="submit"
									disabled={isSubmittingDemo}
									className="h-11 w-full rounded-xl bg-[#2f6bff] text-sm font-semibold text-white hover:bg-[#2457d6]"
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
			</section>
		</>
	);
}
