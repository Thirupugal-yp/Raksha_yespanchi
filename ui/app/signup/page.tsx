import { PRODUCT_NAME } from "@/lib/constants/config";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useBranding } from "@/lib/hooks/useBranding";
import { getApiBaseUrl } from "@/lib/utils/port";
import { Link, useNavigate } from "@tanstack/react-router";
import {
	ArrowLeft,
	ArrowRight,
	ChevronDown,
	Clock,
	Cpu,
	Eye,
	EyeOff,
	KeyRound,
	Loader2,
	Lock,
	Mail,
	Shield,
	ShieldAlert,
	Sparkles,
	User,
	Users,
	X,
} from "lucide-react";
import { useEffect, useState } from "react";

// Must match the server's per-account resend cooldown; a resend inside it is silently dropped.
const CODE_RESEND_COOLDOWN_SECONDS = 120;

export default function SignupPage() {
	const branding = useBranding();

	useEffect(() => {
		const name = branding.brandName || branding.productName || PRODUCT_NAME || "YP-RAKSHA";
		document.title = `${name} | Create Account`;
	}, [branding.brandName, branding.productName]);

	const [username, setUsername] = useState("");
	const [email, setEmail] = useState("");
	const [password, setPassword] = useState("");
	const [confirmPassword, setConfirmPassword] = useState("");
	const [showPassword, setShowPassword] = useState(false);
	const [showConfirmPassword, setShowConfirmPassword] = useState(false);
	const [errorMessage, setErrorMessage] = useState("");
	const [isSubmitted, setIsSubmitted] = useState(false);
	const [isLoading, setIsLoading] = useState(false);
	const [needsCode, setNeedsCode] = useState(false);
	const [code, setCode] = useState("");
	const [codeInfo, setCodeInfo] = useState("");
	const [resendCooldown, setResendCooldown] = useState(0);
	const [isResending, setIsResending] = useState(false);
	const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
	const [teamsOpen, setTeamsOpen] = useState(false);
	const [teams, setTeams] = useState<{ id: string; name: string }[]>([]);
	const [teamID, setTeamID] = useState("");

	const clearFieldError = (field: string) => {
		setFieldErrors((prev) => {
			if (!prev[field]) return prev;
			const next = { ...prev };
			delete next[field];
			return next;
		});
	};
	const navigate = useNavigate();

	useEffect(() => {
		const id = "yp-auth-fonts";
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
		let cancelled = false;
		fetch(`${getApiBaseUrl()}/session/teams`)
			.then((res) => (res.ok ? res.json() : null))
			.then((data) => {
				if (cancelled || !Array.isArray(data?.teams)) return;
				setTeams(data.teams.filter((team: { id?: string; name?: string }) => team?.id && team?.name));
			})
			.catch(() => {});
		return () => {
			cancelled = true;
		};
	}, []);

	useEffect(() => {
		if (resendCooldown <= 0) return;
		const timer = setTimeout(() => {
			setResendCooldown((prev) => prev - 1);
		}, 1000);
		return () => clearTimeout(timer);
	}, [resendCooldown]);

	const apiError = (data: any, fallback: string) => data?.error?.message || data?.message || data?.error || fallback;

	const handleVerifyCode = async (e: React.FormEvent<HTMLFormElement>) => {
		e.preventDefault();
		setErrorMessage("");
		const cleanCode = code.trim();
		if (!cleanCode) {
			setFieldErrors({ code: "Please fill in this field" });
			setErrorMessage("Please enter the 6-digit verification code");
			return;
		}
		if (!/^\d{6}$/.test(cleanCode)) {
			setFieldErrors({ code: "Code must be 6 digits" });
			setErrorMessage("Enter the 6-digit code from your email");
			return;
		}
		setIsLoading(true);
		try {
			const res = await fetch(`${getApiBaseUrl()}/session/register/verify`, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ username: username.trim(), otp: code.trim() }),
			});
			const data = await res.json().catch(() => ({}));
			if (!res.ok) {
				setErrorMessage(apiError(data, "Verification failed"));
				return;
			}
			setNeedsCode(false);
			setIsSubmitted(true);
		} catch {
			setErrorMessage("Could not reach the server. Please try again.");
		} finally {
			setIsLoading(false);
		}
	};

	const handleResendCode = async () => {
		if (isResending || resendCooldown > 0) return;
		setErrorMessage("");
		setIsResending(true);
		try {
			const res = await fetch(`${getApiBaseUrl()}/session/register/resend`, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ username: username.trim() }),
			});
			const data = await res.json().catch(() => ({}));
			if (res.ok) {
				setCodeInfo("If your sign-up is waiting for verification, a new code was sent.");
				setResendCooldown(CODE_RESEND_COOLDOWN_SECONDS);
			} else {
				setErrorMessage(apiError(data, "Could not resend the code"));
			}
		} catch {
			setErrorMessage("Could not reach the server. Please try again.");
		} finally {
			setIsResending(false);
		}
	};

	const handleSignup = async (e: React.FormEvent<HTMLFormElement>) => {
		e.preventDefault();
		setErrorMessage("");

		const newErrors: Record<string, string> = {};
		if (!username.trim()) {
			newErrors.username = "Please fill in this field";
		}
		if (!email.trim()) {
			newErrors.email = "Please fill in this field";
		}
		if (!password) {
			newErrors.password = "Please fill in this field";
		}
		if (!confirmPassword) {
			newErrors.confirmPassword = "Please fill in this field";
		}
		if (Object.keys(newErrors).length > 0) {
			setFieldErrors(newErrors);
			setErrorMessage("Please fill in all required fields");
			return;
		}

		if (password !== confirmPassword) {
			setFieldErrors({ confirmPassword: "Passwords do not match" });
			setErrorMessage("Passwords do not match");
			return;
		}

		if (password.length > 128) {
			setErrorMessage("Password must not exceed 128 characters");
			return;
		}
		const policyFails: string[] = [];
		if (password.length < 8) policyFails.push("at least 8 characters");
		if (!/[A-Z]/.test(password)) policyFails.push("one uppercase letter");
		if (!/[a-z]/.test(password)) policyFails.push("one lowercase letter");
		if (!/\d/.test(password)) policyFails.push("one number");
		if (!/[^A-Za-z0-9]/.test(password)) policyFails.push("one special character");
		if (policyFails.length > 0) {
			setErrorMessage("Password must include " + policyFails.join(", "));
			return;
		}

		setIsLoading(true);
		try {
			const res = await fetch(`${getApiBaseUrl()}/session/register`, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					username: username.trim(),
					email: email.trim(),
					password,
					role: "user",
					team_id: teamID,
				}),
			});
			const data = await res.json().catch(() => ({}));
			if (!res.ok) {
				const message = apiError(data, "Registration failed").replace(
					" Duplicate email addresses are not permitted.",
					"",
				);
				if (res.status === 409 && /waiting for email verification/i.test(message)) {
					setCodeInfo(message);
					setNeedsCode(true);
					return;
				}
				setErrorMessage(message);
				return;
			}
			if (data?.verification_required) {
				setCodeInfo(data.message || "We emailed you a 6-digit code.");
				setResendCooldown(CODE_RESEND_COOLDOWN_SECONDS);
				setNeedsCode(true);
				return;
			}
			setIsSubmitted(true);
		} catch {
			setErrorMessage("Could not reach the server. Please try again.");
		} finally {
			setIsLoading(false);
		}
	};

	return (
		<div
			className="yp-auth relative flex min-h-screen flex-col overflow-x-hidden text-slate-600 antialiased selection:bg-[#2f6bff]/20 selection:text-[#0b1b3a]"
			style={{
				fontFamily: '"DM Sans", ui-sans-serif, system-ui, sans-serif',
				background: "#f3f6fb",
			}}
		>
			<style>{`
				.yp-auth h1, .yp-auth h2, .yp-auth h3, .yp-auth .yp-display {
					font-family: "Sora", "DM Sans", ui-sans-serif, system-ui, sans-serif;
				}
			`}</style>
			<div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden>
				<div className="absolute inset-x-0 top-0 h-[480px] bg-[radial-gradient(ellipse_80%_70%_at_50%_-10%,#c9dbff_0%,rgba(243,246,251,0)_72%)]" />
				<div className="absolute left-[-8%] top-24 h-64 w-64 rounded-full bg-[#9ec0ff]/20 blur-3xl" />
				<div className="absolute right-[-6%] top-40 h-72 w-72 rounded-full bg-[#b9d4ff]/25 blur-3xl" />
				{/* Home-page style brand watermark — centered */}
				<div className="absolute inset-0 flex items-center justify-center select-none opacity-[0.05]">
					<span className="yp-display text-[clamp(4.5rem,14vw,11rem)] font-semibold tracking-[-0.04em] text-[#0a1628] uppercase">
						{branding.brandName || branding.productName || PRODUCT_NAME || "YP-RAKSHA"}
					</span>
				</div>
			</div>

			<header className="relative z-20 shrink-0 border-b border-[#e0e8f4]/80 bg-white/70 backdrop-blur-xl">
				<div className="mx-auto flex h-16 w-full max-w-[1440px] items-center justify-between px-5 sm:px-6 lg:px-10">
					<div className="flex min-w-0 items-center gap-3">
						<button
							type="button"
							onClick={() => navigate({ to: "/" })}
							className="group inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-[#dbe4f5] bg-white px-3 py-1.5 text-xs font-semibold text-[#0b1b3a] transition hover:border-[#2f6bff]/40 hover:text-[#2f6bff]"
							title="Return to Landing Page"
						>
							<ArrowLeft className="h-3.5 w-3.5 text-[#2f6bff] transition-transform group-hover:-translate-x-0.5" />
							<span className="hidden sm:inline">Home</span>
						</button>
						<div className="hidden h-5 w-px bg-[#dbe4f5] sm:block" />
						<img
							src={branding.companyLogo}
							alt={branding.companyName}
							className="h-8 w-auto max-w-[170px] object-contain sm:h-9"
							onError={(e) => {
								const t = e.currentTarget;
								if (!t.src.endsWith("/yp-raksha-logo.png")) t.src = "/yp-raksha-logo.png";
							}}
						/>
					</div>
					<div className="flex items-center gap-2 sm:gap-3">
						<span className="hidden text-xs text-slate-500 md:inline">Already registered?</span>
						<Button
							type="button"
							size="sm"
							onClick={() => navigate({ to: "/login" })}
							className="h-9 rounded-xl bg-[#2f6bff] px-4 text-xs font-semibold text-white shadow-[0_8px_20px_rgba(47,107,255,0.25)] hover:bg-[#2457d6]"
						>
							Sign In
							<ArrowRight className="ml-1.5 h-3.5 w-3.5" />
						</Button>
					</div>
				</div>
			</header>

			<main className="relative z-10 flex-1">
			<div className="mx-auto flex w-full max-w-[1440px] items-start justify-center px-5 py-8 sm:px-6 lg:px-10">
					<div className="grid w-full items-start gap-10 lg:grid-cols-2 lg:gap-12">
					<section className="hidden flex-col justify-center lg:flex lg:pt-6">
						<div className="space-y-5">
							<p className="yp-display text-[14px] font-semibold tracking-[0.22em] text-[#b8922a] uppercase">
								{branding.brandName || branding.productName || PRODUCT_NAME || "YP-RAKSHA"}
							</p>
							<h1 className="max-w-lg text-[2.35rem] font-semibold tracking-[-0.04em] text-[#0b1b3a] leading-[1.08]">
								Create your account. Join the control plane.
							</h1>
							<p className="max-w-md text-sm leading-relaxed text-slate-600">
								Request access for gateway routing, Browser Guard visibility, team workspaces, and spend controls — an admin approves before you sign in.
							</p>
						</div>

						<div className="mt-8 max-w-md space-y-3">
							{[
								{ icon: <Cpu className="h-4 w-4" />, title: "OpenAI-compatible gateway", desc: "Point your SDK at one base URL — caching, quotas, and failover included." },
								{ icon: <Sparkles className="h-4 w-4" />, title: "Team prompt workspaces", desc: "Share prompts, run sessions, and keep audit history in one place." },
								{ icon: <Shield className="h-4 w-4" />, title: "Private by design", desc: "Self-hosted options, RBAC, and budget waterfalls for every team." },
							].map((item) => (
								<div key={item.title} className="flex items-start gap-3.5 border-t border-[#d7e0ee] pt-3.5">
									<div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-[#eaf0ff] text-[#2f6bff]">
										{item.icon}
									</div>
									<div>
										<h3 className="text-sm font-semibold text-[#0b1b3a]">{item.title}</h3>
										<p className="mt-0.5 text-xs leading-relaxed text-slate-500">{item.desc}</p>
									</div>
								</div>
							))}
						</div>
					</section>

					<section className="flex items-start justify-center">
						<div className="w-full max-w-[440px] rounded-2xl border border-[#d5deed] bg-white/95 p-6 shadow-[0_28px_70px_rgba(15,23,42,0.08)] sm:p-7">
							{needsCode ? (
								<div className="space-y-6">
									<div className="flex items-center justify-between">
										<button
											type="button"
											onClick={() => {
												setNeedsCode(false);
												setErrorMessage("");
												setCode("");
											}}
											className="group inline-flex items-center gap-1.5 text-xs font-medium text-slate-500 transition-colors hover:text-[#2f6bff]"
										>
											<ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" />
											<span>Back to Form</span>
										</button>
										<Link to="/login" className="text-xs font-semibold text-[#2f6bff] hover:underline">
											Sign In
										</Link>
									</div>

									<div className="space-y-1.5">
										<h2 className="text-2xl font-semibold tracking-tight text-[#0b1b3a]">Verify Your Email</h2>
										<p className="text-xs leading-relaxed text-slate-500">{codeInfo || "Enter the 6-digit code sent to your email."}</p>
									</div>

									{errorMessage && (
										<div className="flex items-center gap-2.5 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-800">
											<ShieldAlert className="h-4 w-4 shrink-0 text-rose-700" />
											<span>{errorMessage}</span>
										</div>
									)}

									<form onSubmit={handleVerifyCode} noValidate className="space-y-4">
										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="signup-code" className="text-xs font-medium text-slate-700">
													Verification Code <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
												</Label>
												{fieldErrors.code && (
													<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
														<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
														{fieldErrors.code}
													</span>
												)}
											</div>
											<div className="relative">
												<KeyRound className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
												<Input
													id="signup-code"
													inputMode="numeric"
													autoComplete="one-time-code"
													maxLength={6}
													placeholder="6-digit code"
													value={code}
													onChange={(e) => {
														setCode(e.target.value.replace(/\D/g, ""));
														clearFieldError("code");
													}}
													className={`h-11 pl-10 rounded-xl bg-[#f7f9ff] font-mono tracking-[0.3em] text-sm text-[#0b1b3a] placeholder:tracking-normal transition-all ${
														fieldErrors.code
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff]"
													}`}
												/>
											</div>
										</div>

										<Button
											type="submit"
											disabled={isLoading}
											className="h-11 w-full rounded-xl bg-[#2f6bff] font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.28)] transition hover:bg-[#2457d6] disabled:opacity-40"
										>
											{isLoading ? "Verifying..." : "Verify & Complete"}
										</Button>
									</form>

									<div className="flex items-center justify-between pt-1 text-xs">
										<button
											type="button"
											onClick={() => {
												setNeedsCode(false);
												setErrorMessage("");
												setCode("");
											}}
											className="text-slate-500 hover:text-[#2f6bff] transition-colors cursor-pointer"
										>
											Edit details
										</button>

										<button
											type="button"
											onClick={handleResendCode}
											disabled={isResending || resendCooldown > 0}
											className="text-[#2f6bff] hover:underline disabled:text-slate-500 disabled:no-underline disabled:cursor-not-allowed cursor-pointer inline-flex items-center gap-1.5"
										>
											{isResending ? (
												<>
													<Loader2 className="h-3 w-3 animate-spin" />
													Resending...
												</>
											) : resendCooldown > 0 ? (
												`Resend in ${resendCooldown}s`
											) : (
												"Resend Code"
											)}
										</button>
									</div>
								</div>
							) : !isSubmitted ? (
								<div className="space-y-6">
									<div className="space-y-1.5">
										<h2 className="text-2xl font-semibold tracking-tight text-[#0b1b3a]">Create Account</h2>
										<p className="text-xs leading-relaxed text-slate-500">
											Request a user account. An admin will review and approve before you can sign in.
										</p>
									</div>

									{errorMessage && (
										<div className="flex items-center gap-2.5 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-800">
											<ShieldAlert className="h-4 w-4 shrink-0 text-rose-700" />
											<span>{errorMessage}</span>
										</div>
									)}

									<form onSubmit={handleSignup} noValidate className="space-y-3.5">
										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="username" className="text-xs font-medium text-slate-700">
													Username <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
												</Label>
												{fieldErrors.username && (
													<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
														<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
														{fieldErrors.username}
													</span>
												)}
											</div>
											<div className="relative">
												<User className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
												<Input
													id="username"
													type="text"
													placeholder="e.g. john.doe"
													value={username}
													onChange={(e) => {
														setUsername(e.target.value);
														clearFieldError("username");
													}}
													className={`h-10 pl-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
														fieldErrors.username
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff] focus:ring-1 focus:ring-[#2f6bff]/25"
													}`}
													autoComplete="username"
												/>
											</div>
										</div>

										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="email" className="text-xs font-medium text-slate-700">
													Email Address <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
												</Label>
												{fieldErrors.email && (
													<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
														<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
														{fieldErrors.email}
													</span>
												)}
											</div>
											<div className="relative">
												<Mail className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
												<Input
													id="email"
													type="email"
													placeholder="e.g. user@company.com"
													value={email}
													onChange={(e) => {
														setEmail(e.target.value);
														clearFieldError("email");
													}}
													className={`h-10 pl-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
														fieldErrors.email
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff] focus:ring-1 focus:ring-[#2f6bff]/25"
													}`}
													autoComplete="email"
												/>
											</div>
										</div>

										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="password" className="text-xs font-medium text-slate-700">
													Password <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
												</Label>
												{fieldErrors.password && (
													<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
														<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
														{fieldErrors.password}
													</span>
												)}
											</div>
											<div className="relative">
												<Lock className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
												<Input
													id="password"
													type={showPassword ? "text" : "password"}
													placeholder="Create a strong password"
													value={password}
													onChange={(e) => {
														setPassword(e.target.value);
														clearFieldError("password");
													}}
													className={`h-10 pl-10 pr-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
														fieldErrors.password
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff]"
													}`}
													autoComplete="new-password"
												/>
												<button
													type="button"
													onClick={() => setShowPassword(!showPassword)}
													className="absolute top-1/2 right-3 -translate-y-1/2 text-slate-500 hover:text-[#0b1b3a] cursor-pointer"
												>
													{showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
												</button>
											</div>
										</div>

										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="confirm-password" className="text-xs font-medium text-slate-700">
													Confirm Password <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
												</Label>
												{fieldErrors.confirmPassword && (
													<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
														<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
														{fieldErrors.confirmPassword}
													</span>
												)}
											</div>
											<div className="relative">
												<Lock className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
												<Input
													id="confirm-password"
													type={showConfirmPassword ? "text" : "password"}
													placeholder="Repeat your password"
													value={confirmPassword}
													onChange={(e) => {
														setConfirmPassword(e.target.value);
														clearFieldError("confirmPassword");
													}}
													className={`h-10 pl-10 pr-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
														fieldErrors.confirmPassword
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff]"
													}`}
													autoComplete="new-password"
												/>
												<button
													type="button"
													onClick={() => setShowConfirmPassword(!showConfirmPassword)}
													className="absolute top-1/2 right-3 -translate-y-1/2 text-slate-500 hover:text-[#0b1b3a] cursor-pointer"
												>
													{showConfirmPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
												</button>
											</div>
										</div>

										<div className="space-y-1.5">
											<div className="relative">
												<button
													type="button"
													onClick={() => setTeamsOpen((open) => !open)}
													className="relative flex h-10 w-full items-center rounded-xl border border-[#e3ebf8] bg-[#f7f9ff] pl-10 pr-16 text-left text-sm cursor-pointer"
													data-testid="signup-team-trigger"
												>
													<Users className="absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-500" />
													{teamID ? (
														<span className="text-[#0b1b3a]">{teams.find((team) => team.id === teamID)?.name}</span>
													) : (
														<>
															<span className="text-[#0b1b3a]">Teams</span>
															<span className="ml-2 text-slate-400">Optional</span>
														</>
													)}
													<ChevronDown className={`absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-slate-500 transition-transform ${teamsOpen ? "rotate-180" : ""}`} />
												</button>
												{teamID ? (
													<button
														type="button"
														aria-label="Clear team selection"
														data-testid="signup-team-clear"
														className="absolute top-1/2 right-9 z-10 -translate-y-1/2 rounded-md p-1 text-slate-500 hover:bg-[#eef3ff] hover:text-[#0b1b3a]"
														onClick={(e) => {
															e.preventDefault();
															e.stopPropagation();
															setTeamID("");
															setTeamsOpen(false);
														}}
													>
														<X className="h-3.5 w-3.5" />
													</button>
												) : null}
											</div>
											{teamsOpen && (
												<div id="signup-team" className="overflow-hidden rounded-xl border border-[#e3ebf8] bg-white">
													<button
														type="button"
														data-testid="signup-team-none"
														onClick={() => {
															setTeamID("");
															setTeamsOpen(false);
														}}
														className={`flex h-10 w-full items-center px-3.5 text-left text-sm cursor-pointer ${
															!teamID
																? "bg-[#eef3ff] font-medium text-[#2f6bff]"
																: "text-slate-500 hover:bg-[#f7f9ff]"
														}`}
													>
														No team
													</button>
													{teams.length === 0 ? (
														<p className="flex h-10 items-center px-3.5 text-sm text-slate-400">No teams yet</p>
													) : (
														teams.map((team) => (
															<button
																key={team.id}
																type="button"
																onClick={() => {
																	setTeamID(team.id);
																	setTeamsOpen(false);
																}}
																className={`flex h-10 w-full items-center px-3.5 text-left text-sm cursor-pointer ${
																	teamID === team.id
																		? "bg-[#eef3ff] font-medium text-[#2f6bff]"
																		: "text-[#0b1b3a] hover:bg-[#f7f9ff]"
																}`}
															>
																{team.name}
															</button>
														))
													)}
												</div>
											)}
											{teamsOpen && (
												<p className="text-[11px] text-slate-400">You join this team only after an admin approves your account.</p>
											)}
										</div>

										<Button
											type="submit"
											disabled={isLoading}
											className="mt-2 h-11 w-full rounded-xl bg-[#2f6bff] font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.28)] transition hover:bg-[#2457d6] disabled:opacity-40"
										>
											{isLoading ? "Creating account..." : "Create Account"}
										</Button>
									</form>

									<div className="pt-1 text-center text-xs text-slate-500">
										<span>Already have an account? </span>
										<button
											type="button"
											onClick={() => navigate({ to: "/login" })}
											className="font-semibold text-[#2f6bff] hover:underline"
										>
											Sign In
										</button>
									</div>
								</div>
							) : (
								<div className="space-y-6 text-center animate-in fade-in duration-300">
									<div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl border border-amber-200 bg-amber-50 text-amber-600">
										<Clock className="h-7 w-7" />
									</div>

									<div className="space-y-2">
										<h2 className="text-2xl font-semibold tracking-tight text-[#0b1b3a]">Submitted for approval</h2>
										<p className="mx-auto max-w-sm text-xs leading-relaxed text-slate-500">
											Your request for <span className="font-semibold text-[#0b1b3a]">{username}</span> was received. An administrator must approve your account before you can sign in.
										</p>
									</div>

									<Button
										onClick={() => navigate({ to: "/login" })}
										className="inline-flex h-11 items-center gap-2 rounded-xl bg-[#2f6bff] px-6 font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.28)] transition hover:bg-[#2457d6]"
									>
										<span>Continue to Sign In</span>
										<ArrowRight className="h-4 w-4" />
									</Button>
								</div>
							)}
						</div>
					</section>
				</div>
			</div>
			</main>

			<footer className="relative z-10 mt-auto w-full border-t border-[#e0e8f4]">
				<div className="mx-auto max-w-[1440px] px-5 py-4 text-center text-[11px] text-slate-500 sm:px-6 lg:px-10">
					<span>{branding.footerText}</span>
				</div>
			</footer>
		</div>
	);
}
