import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useBranding } from "@/lib/hooks/useBranding";
import {
	getErrorMessage,
	useChangeTemporaryPasswordMutation,
	useForgotPasswordMutation,
	useForgotUsernameMutation,
	useLoginMutation,
	useResetPasswordMutation,
	useVerifyOTPMutation,
} from "@/lib/store/apis";
import { getLoginGotoFromSearch } from "@/lib/utils/loginGoto";
import { fetchSessionAuth, invalidateSessionAuthCache, resolvePostLoginPath } from "@/lib/utils/workspaceAccess";
import {
	ArrowLeft,
	ArrowRight,
	CheckCircle2,
	Cpu,
	Eye,
	EyeOff,
	KeyRound,
	Lock,
	Mail,
	Shield,
	ShieldAlert,
	Sparkles,
	User,
	Ban,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

type AuthMode = "login" | "forgot" | "reset" | "forgot_username" | "force_change_password";

const LOCKOUT_STORAGE_KEY = "unifai_auth_lockout";

interface LockedAccountInfo {
	identifier: string;
	endsAt: number;
	reason: string;
}

function getStoredLockout(): LockedAccountInfo | null {
	if (typeof window === "undefined") return null;
	try {
		const raw = localStorage.getItem(LOCKOUT_STORAGE_KEY);
		if (!raw) return null;
		const parsed = JSON.parse(raw);
		if (parsed && typeof parsed.endsAt === "number" && Date.now() < parsed.endsAt) {
			return parsed;
		}
		localStorage.removeItem(LOCKOUT_STORAGE_KEY);
	} catch {}
	return null;
}

function saveStoredLockout(data: LockedAccountInfo | null) {
	if (typeof window === "undefined") return;
	try {
		if (data && data.endsAt > Date.now()) {
			localStorage.setItem(LOCKOUT_STORAGE_KEY, JSON.stringify(data));
		} else {
			localStorage.removeItem(LOCKOUT_STORAGE_KEY);
		}
	} catch {}
}

// Must match the server's per-account forgot-password cooldown; a resend inside it is
// silently dropped (generic response, no email).
const OTP_RESEND_COOLDOWN_SECONDS = 120;

export default function LoginView() {
	const branding = useBranding();
	const [mode, setMode] = useState<AuthMode>(() => {
		if (typeof window !== "undefined") {
			const params = new URLSearchParams(window.location.search);
			const m = params.get("mode");
			if (m === "force_change_password" || m === "forgot" || m === "forgot_username") {
				return m;
			}
		}
		return "login";
	});
	const [username, setUsername] = useState(() => {
		if (typeof window !== "undefined") {
			return new URLSearchParams(window.location.search).get("username") || "";
		}
		return "";
	});
	const [email, setEmail] = useState(() => {
		if (typeof window !== "undefined") {
			return new URLSearchParams(window.location.search).get("email") || "";
		}
		return "";
	});
	const [password, setPassword] = useState("");
	const [otp, setOtp] = useState("");
	const [isOtpVerified, setIsOtpVerified] = useState(false);
	const [resetToken, setResetToken] = useState("");
	const [newPassword, setNewPassword] = useState("");
	const [confirmPassword, setConfirmPassword] = useState("");
	const [showPassword, setShowPassword] = useState(false);
	const [showNewPassword, setShowNewPassword] = useState(false);
	const [showConfirmPassword, setShowConfirmPassword] = useState(false);
	const [resendCooldown, setResendCooldown] = useState(0);
	const [errorMessage, setErrorMessage] = useState("");
	const [infoMessage, setInfoMessage] = useState("");
	const [isLoading, setIsLoading] = useState(false);
	const [lockedAccount, setLockedAccountState] = useState<LockedAccountInfo | null>(getStoredLockout);

	const setLockedAccount = useCallback((data: LockedAccountInfo | null) => {
		setLockedAccountState(data);
		saveStoredLockout(data);
	}, []);

	const [now, setNow] = useState(() => Date.now());

	const [login, { isLoading: isLoggingIn }] = useLoginMutation();
	const [forgotPassword, { isLoading: isSendingOtp }] = useForgotPasswordMutation();
	const [verifyOtp, { isLoading: isVerifyingOtp }] = useVerifyOTPMutation();
	const [resetPassword, { isLoading: isResetting }] = useResetPasswordMutation();
	const [forgotUsername, { isLoading: isRetrievingUsername }] = useForgotUsernameMutation();
	const [changeTemporaryPassword, { isLoading: isChangingTempPassword }] = useChangeTemporaryPasswordMutation();
	const [pendingPostLoginTarget, setPendingPostLoginTarget] = useState("");
	const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

	const clearFieldError = (field: string) => {
		setFieldErrors((prev) => {
			if (!prev[field]) return prev;
			const next = { ...prev };
			delete next[field];
			return next;
		});
	};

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
		const name = branding.brandName || branding.productName || "YP-RAKSHA";
		document.title = `${name} | Sign In`;
	}, [branding.brandName, branding.productName]);

	useEffect(() => {
		if (resendCooldown <= 0) return;
		const timer = setInterval(() => setResendCooldown((c) => c - 1), 1000);
		return () => clearInterval(timer);
	}, [resendCooldown]);

	useEffect(() => {
		if (mode === "force_change_password" && !infoMessage) {
			setInfoMessage("Please set a new permanent password to continue.");
		}
	}, [mode, infoMessage]);

	useEffect(() => {
		if (!lockedAccount) return;
		const tick = () => {
			const current = Date.now();
			setNow(current);
			if (current >= lockedAccount.endsAt) {
				setLockedAccount(null);
				setErrorMessage("");
			}
		};
		tick();
		const timer = setInterval(tick, 1000);
		return () => clearInterval(timer);
	}, [lockedAccount, setLockedAccount]);

	// Active identifier being typed/used in the current mode
	const activeInputIdentifier = (
		mode === "login" || mode === "force_change_password"
			? username
			: email
	).trim().toLowerCase();

	// Lockout applies strictly when the CURRENTLY entered username/email matches the locked account.
	// If the user enters a different account ID, do not block or show the waiting error for that different account.
	const isCurrentAccountLocked = Boolean(
		lockedAccount &&
		now < lockedAccount.endsAt &&
		activeInputIdentifier &&
		activeInputIdentifier === lockedAccount.identifier
	);
	const lockoutSecondsLeft = isCurrentAccountLocked && lockedAccount
		? Math.max(0, Math.ceil((lockedAccount.endsAt - now) / 1000))
		: 0;
	const isLockedOut = isCurrentAccountLocked && lockoutSecondsLeft > 0;
	const lockoutCountdown = `${Math.floor(lockoutSecondsLeft / 60)}:${String(lockoutSecondsLeft % 60).padStart(2, "0")}`;

	const has8Chars = newPassword.length >= 8;
	const hasUpper = /[A-Z]/.test(newPassword);
	const hasLower = /[a-z]/.test(newPassword);
	const hasDigit = /[0-9]/.test(newPassword);
	const hasSpecial = /[^A-Za-z0-9]/.test(newPassword);
	const passwordsMatch = newPassword.length > 0 && newPassword === confirmPassword;

	const handleResendOtp = async () => {
		if (isSendingOtp || isLockedOut) return;
		if (!email.trim()) {
			setErrorMessage("Please enter your email address first");
			return;
		}
		if (
			lockedAccount &&
			email.trim().toLowerCase() === lockedAccount.identifier &&
			now < lockedAccount.endsAt
		) {
			setErrorMessage(`This account is temporarily locked for ${lockoutCountdown}. Please wait before trying again.`);
			return;
		}
		setErrorMessage("");
		setInfoMessage("");
		try {
			const cleanInput = email.trim();
			const payload = cleanInput.includes("@") ? { email: cleanInput } : { username: cleanInput, email: cleanInput };
			const result = await forgotPassword(payload).unwrap();
			setInfoMessage(result.message || "A fresh verification code was sent to your email.");
			setResendCooldown(OTP_RESEND_COOLDOWN_SECONDS);
		} catch (error) {
			setErrorMessage(getErrorMessage(error));
		}
	};

	const handleVerifyOtp = async () => {
		const cleanOtp = otp.trim();
		if (!cleanOtp) {
			setFieldErrors((prev) => ({ ...prev, otp: "Please fill in this field" }));
			setErrorMessage("Please enter the 6-digit OTP code");
			return;
		}
		if (cleanOtp.length < 6) {
			setFieldErrors((prev) => ({ ...prev, otp: "OTP must be 6 digits" }));
			setErrorMessage("OTP must be 6 digits");
			return;
		}
		setErrorMessage("");
		setInfoMessage("");
		try {
			const cleanInput = email.trim();
			const payload = cleanInput.includes("@")
				? { email: cleanInput, otp: cleanOtp }
				: { username: cleanInput, email: cleanInput, otp: cleanOtp };
			const res = await verifyOtp(payload).unwrap();
			setIsOtpVerified(true);
			clearFieldError("otp");
			if (res.reset_token) {
				setResetToken(res.reset_token);
			}
			setInfoMessage("OTP verified successfully! Please enter your new password below.");
		} catch (error) {
			setIsOtpVerified(false);
			setErrorMessage(getErrorMessage(error));
		}
	};

	const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
		e.preventDefault();
		if (isLockedOut) {
			setErrorMessage(`This account is temporarily locked for ${lockoutCountdown}. Please wait before trying again.`);
			return;
		}
		setErrorMessage("");
		setInfoMessage("");

		if (mode === "login") {
			const trimmedUsername = username.trim();
			const newErrors: Record<string, string> = {};
			if (!trimmedUsername) {
				newErrors.username = "Please fill in this field";
			}
			if (!password) {
				newErrors.password = "Please fill in this field";
			}
			if (Object.keys(newErrors).length > 0) {
				setFieldErrors(newErrors);
				setErrorMessage("Please fill in all required fields");
				return;
			}
		}

		if (mode === "forgot") {
			const cleanInput = email.trim();
			if (!cleanInput) {
				setFieldErrors({ email: "Please fill in this field" });
				setErrorMessage("Please fill in your email address or username");
				return;
			}
			if (
				lockedAccount &&
				cleanInput.toLowerCase() === lockedAccount.identifier &&
				now < lockedAccount.endsAt
			) {
				setErrorMessage(`This account is temporarily locked for ${lockoutCountdown}. Forgot password is not allowed during lockout.`);
				return;
			}
		}

		if (mode === "forgot_username") {
			const cleanInput = email.trim();
			if (!cleanInput) {
				setFieldErrors({ email: "Please fill in this field" });
				setErrorMessage("Please fill in your email address");
				return;
			}
			const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
			if (!emailRegex.test(cleanInput)) {
				setFieldErrors({ email: "Please enter a valid email address" });
				setErrorMessage("Please enter a valid email address");
				return;
			}
			if (
				lockedAccount &&
				cleanInput.toLowerCase() === lockedAccount.identifier &&
				now < lockedAccount.endsAt
			) {
				setErrorMessage(`This account is temporarily locked for ${lockoutCountdown}. Forgot username is not allowed during lockout.`);
				return;
			}
		}

		if (mode === "reset") {
			const newErrors: Record<string, string> = {};
			if (!otp.trim()) {
				newErrors.otp = "Please fill in this field";
			} else if (otp.trim().length < 6) {
				newErrors.otp = "OTP must be 6 digits";
			} else if (!isOtpVerified || !resetToken.trim()) {
				newErrors.otp = "Please verify code first";
			}

			if (!newPassword) {
				newErrors.newPassword = "Please fill in this field";
			} else if (newPassword.length > 128) {
				newErrors.newPassword = "Maximum 128 characters allowed";
			} else if (!has8Chars || !hasUpper || !hasLower || !hasDigit || !hasSpecial) {
				newErrors.newPassword = "Must meet all 5 requirements";
			}

			if (!confirmPassword) {
				newErrors.confirmPassword = "Please fill in this field";
			} else if (newPassword !== confirmPassword) {
				newErrors.confirmPassword = "Passwords do not match";
			}

			if (Object.keys(newErrors).length > 0) {
				setFieldErrors(newErrors);
				if (!otp.trim() || !newPassword || !confirmPassword) {
					setErrorMessage("Please fill in all required fields");
				} else if (!isOtpVerified || !resetToken.trim()) {
					setErrorMessage("Please click 'Verify Code' to verify your code before setting password");
				} else if (newPassword.length > 128) {
					setErrorMessage("Password must not exceed 128 characters");
				} else if (newPassword !== confirmPassword) {
					setErrorMessage("Passwords do not match");
				} else {
					setErrorMessage("Password must be at least 8 characters and include uppercase, lowercase, a number, and a symbol");
				}
				return;
			}
		}

		setIsLoading(true);
		try {
			if (mode === "login") {
				const trimmedUsername = username.trim();
				const result = await login({ username: trimmedUsername, password }).unwrap();
				invalidateSessionAuthCache();
				const goto = getLoginGotoFromSearch(window.location.search);
				const target = resolvePostLoginPath({ role: result.role, allowed_sections: result.allowed_sections }, goto);
				if (result.must_change_password) {
					setPendingPostLoginTarget(target);
					setMode("force_change_password");
					setNewPassword("");
					setConfirmPassword("");
					setErrorMessage("");
					setInfoMessage("Temporary password verified. Please set your new permanent password below.");
					return;
				}
				window.location.assign(target);
				return;
			}
			if (mode === "force_change_password") {
				const newErrors: Record<string, string> = {};
				if (!newPassword) {
					newErrors.newPassword = "Please fill in this field";
				} else if (newPassword.length > 128) {
					newErrors.newPassword = "Maximum 128 characters allowed";
				} else if (!has8Chars || !hasUpper || !hasLower || !hasDigit || !hasSpecial) {
					newErrors.newPassword = "Must meet all 5 requirements";
				}
				if (!confirmPassword) {
					newErrors.confirmPassword = "Please fill in this field";
				} else if (newPassword !== confirmPassword) {
					newErrors.confirmPassword = "Passwords do not match";
				}
				if (Object.keys(newErrors).length > 0) {
					setFieldErrors(newErrors);
					if (!newPassword || !confirmPassword) {
						setErrorMessage("Please fill in all required fields");
					} else if (newPassword.length > 128) {
						setErrorMessage("Password must not exceed 128 characters");
					} else if (newPassword !== confirmPassword) {
						setErrorMessage("Passwords do not match");
					} else {
						setErrorMessage("Password must be at least 8 characters and include uppercase, lowercase, a number, and a symbol");
					}
					return;
				}
				const res = await changeTemporaryPassword({
					new_password: newPassword,
					confirm_password: confirmPassword,
				}).unwrap();
				invalidateSessionAuthCache();
				const freshAuth = await fetchSessionAuth(true);
				const goto = getLoginGotoFromSearch(window.location.search);
				const target = pendingPostLoginTarget || resolvePostLoginPath(freshAuth, goto);
				setInfoMessage(res.message || "Password updated successfully! Entering dashboard...");
				setTimeout(() => {
					window.location.assign(target || "/workspace");
				}, 600);
				return;
			}
			if (mode === "forgot") {
				const cleanInput = email.trim();
				const payload = cleanInput.includes("@") ? { email: cleanInput } : { username: cleanInput, email: cleanInput };
				const result = await forgotPassword(payload).unwrap();
				setInfoMessage(result.message || "If an account matches, a one-time code was sent by email");
				setMode("reset");
				setIsOtpVerified(false);
				setResetToken("");
				setOtp("");
				setResendCooldown(OTP_RESEND_COOLDOWN_SECONDS);
				return;
			}
			if (mode === "forgot_username") {
				const result = await forgotUsername({ email: email.trim() }).unwrap();
				setInfoMessage(result.message || "If an account matches, your username was sent to your email.");
				return;
			}
			const cleanInput = email.trim();
			const result = await resetPassword({
				email: cleanInput,
				username: cleanInput,
				reset_token: resetToken.trim(),
				new_password: newPassword,
			}).unwrap();
			setInfoMessage(result.message || "Password updated. Sign in with your new password.");
			// The reset lifts the server-side lock, so drop the stale countdown too.
			setLockedAccount(null);
			setMode("login");
			setEmail("");
			setPassword("");
			setOtp("");
			setIsOtpVerified(false);
			setResetToken("");
			setNewPassword("");
			setConfirmPassword("");
		} catch (error) {
			const message = getErrorMessage(error);
			setErrorMessage(message);
			let retryAfterSeconds = (error as { retryAfterSeconds?: number } | undefined)?.retryAfterSeconds;
			if (!retryAfterSeconds && /about\s+(\d+)\s+minutes?/i.test(message)) {
				const match = message.match(/about\s+(\d+)\s+minutes?/i);
				if (match && match[1]) {
					retryAfterSeconds = parseInt(match[1], 10) * 60;
				}
			}
			if (retryAfterSeconds || /locked|too many failed/i.test(message)) {
				const seconds = retryAfterSeconds || 1200;
				const reason = message.split(/(?<=\.)\s/)[0] || "Too many failed attempts. Account locked";
				const targetId = (mode === "login" || mode === "force_change_password" ? username : email).trim().toLowerCase();
				if (targetId) {
					setLockedAccount({
						identifier: targetId,
						endsAt: Date.now() + seconds * 1000,
						reason,
					});
				}
			}
		} finally {
			setIsLoading(false);
		}
	};

	return (
		<div
			className="yp-auth relative flex h-screen flex-col overflow-hidden text-slate-600 antialiased selection:bg-[#2f6bff]/20 selection:text-[#0b1b3a]"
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
						{branding.brandName || branding.productName || "YP-RAKSHA"}
					</span>
				</div>
			</div>

			<header className="relative z-20 shrink-0 border-b border-[#e0e8f4]/80 bg-white/70 backdrop-blur-xl">
				<div className="mx-auto flex h-16 w-full max-w-[1440px] items-center justify-between px-5 sm:px-6 lg:px-10">
					<div className="flex min-w-0 items-center gap-3">
						<button
							type="button"
							onClick={() => window.location.assign("/")}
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
						<span className="hidden text-xs text-slate-500 md:inline">New here?</span>
						<Button
							type="button"
							size="sm"
							onClick={() => window.location.assign("/signup")}
							className="h-9 rounded-xl bg-[#2f6bff] px-4 text-xs font-semibold text-white shadow-[0_8px_20px_rgba(47,107,255,0.25)] hover:bg-[#2457d6]"
						>
							Create account
							<ArrowRight className="ml-1.5 h-3.5 w-3.5" />
						</Button>
					</div>
				</div>
			</header>

			<main className="relative z-10 flex-1 overflow-y-auto">
				<div className="mx-auto flex min-h-full w-full max-w-[1440px] items-center justify-center px-5 py-8 sm:px-6 lg:px-10">
					<div className="grid w-full items-center gap-10 lg:grid-cols-12 lg:gap-12">
					<section className="hidden flex-col justify-center lg:col-span-6 lg:flex">
						<div className="space-y-5">
							<p className="yp-display text-[14px] font-semibold tracking-[0.22em] text-[#b8922a] uppercase">
								{branding.brandName || branding.productName || "YP-RAKSHA"}
							</p>
							<h1 className="max-w-lg text-[2.35rem] font-semibold tracking-[-0.04em] text-[#0b1b3a] leading-[1.08]">
								Sign in to govern every AI session.
							</h1>
							<p className="max-w-md text-sm leading-relaxed text-slate-600">
								One workspace for Browser Guard policy, gateway routing, virtual keys, and audit — secured for your org.
							</p>
						</div>

						<div className="mt-8 max-w-md space-y-3">
							{[
								{ icon: <Cpu className="h-4 w-4" />, title: "Unified LLM gateway", desc: "OpenAI-compatible routing across 100+ models with cache and failover." },
								{ icon: <Sparkles className="h-4 w-4" />, title: "Prompt & team workspaces", desc: "Shared prompts, sessions, and governance without tool sprawl." },
								{ icon: <Shield className="h-4 w-4" />, title: "Budgets & guardrails", desc: "Spend caps, PII redaction, and compliance-ready audit trails." },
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

					<section className="flex items-center justify-center lg:col-span-6">
						<div className="w-full max-w-[420px] rounded-2xl border border-[#d5deed] bg-white/95 p-7 shadow-[0_28px_70px_rgba(15,23,42,0.08)] sm:p-8">
							{mode !== "login" && (
								<button
									type="button"
									onClick={() => {
										if (mode === "reset") {
											setMode("forgot");
										} else {
											setMode("login");
										}
										setErrorMessage("");
										setInfoMessage("");
										setFieldErrors({});
										setPassword("");
										setNewPassword("");
										setConfirmPassword("");
									}}
									className="group mb-4 inline-flex items-center gap-1.5 text-xs font-medium text-slate-500 transition-colors hover:text-[#2f6bff]"
								>
									<ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" />
									<span>{mode === "reset" ? "Back to forgot password" : "Back to Sign In"}</span>
								</button>
							)}

							<div className="mb-6 space-y-1.5">
								<h2 className="text-2xl font-semibold tracking-tight text-[#0b1b3a]">
									{mode === "login"
										? "Sign In"
										: mode === "forgot"
											? "Forgot Password"
											: mode === "forgot_username"
												? "Forgot Username"
												: mode === "force_change_password"
													? "Set New Password"
													: "Reset Password"}
								</h2>
								<p className="text-xs leading-relaxed text-slate-500">
									{mode === "login"
										? "Enter your credentials to open the AI control plane."
										: mode === "forgot"
											? "Enter your email or username. We'll send a one-time verification code."
											: mode === "forgot_username"
												? "Enter your registered email to retrieve your username."
												: mode === "force_change_password"
													? "You signed in with a temporary password. Set a permanent password to continue."
													: "Verify the code from your email, then choose a new password."}
								</p>
							</div>

							{isLockedOut ? (
								<div className="mb-4 flex flex-col gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-800 shadow-sm animate-in fade-in duration-150">
									<div className="flex items-center gap-2 font-semibold text-rose-800">
										<ShieldAlert className="h-4 w-4 shrink-0 text-rose-700" />
										<span>{lockedAccount?.reason || "Account Locked Out"}</span>
									</div>
									<p className="text-rose-900 leading-relaxed text-[11px]">
										Too many failed attempts for <span className="font-semibold text-[#0b1b3a]">"{activeInputIdentifier || lockedAccount?.identifier}"</span>. Please wait{" "}
										<span className="font-mono font-bold text-amber-800">{lockoutCountdown}</span> before trying again.
									</p>
								</div>
							) : errorMessage ? (
								<div className="mb-4 flex flex-col gap-1 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-800">
									<div className="flex items-center gap-2 font-semibold text-rose-800">
										{errorMessage.toLowerCase().includes("blocked") ? (
											<Ban className="h-4 w-4 shrink-0 text-rose-700" />
										) : (
											<ShieldAlert className="h-4 w-4 shrink-0 text-rose-700" />
										)}
										<span>
											{errorMessage.toLowerCase().includes("blocked")
												? "Account Blocked"
												: mode === "forgot"
													? "Forgot Password Error"
													: mode === "reset"
														? "Reset Password Error"
														: mode === "forgot_username"
															? "Forgot Username Error"
															: mode === "force_change_password"
																? "Password Change Error"
																: "Sign In Error"}
										</span>
									</div>
									<p className="text-rose-900 leading-relaxed text-[11px] pl-6">
										{errorMessage}
									</p>
								</div>
							) : null}

							{infoMessage && (
								<div className="mb-4 flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-800">
									<CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700" />
									<span>{infoMessage}</span>
								</div>
							)}

							<form onSubmit={handleSubmit} noValidate className="space-y-4">
								{/* Login Mode Fields */}
								{mode === "login" && (
									<>
										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="username" className="text-xs font-medium text-slate-700">
													Username or email <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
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
													placeholder="Username or email"
													value={username}
													onChange={(e) => {
														const val = e.target.value;
														setUsername(val);
														clearFieldError("username");
														if (errorMessage && !isLockedOut) {
															setErrorMessage("");
														}
													}}
													onInput={() => {
														clearFieldError("username");
														if (errorMessage && !isLockedOut) {
															setErrorMessage("");
														}
													}}
													className={`h-10.5 pl-10 rounded-xl bg-white text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all dark:bg-white [&:-webkit-autofill]:shadow-[inset_0_0_0px_1000px_#ffffff] [&:-webkit-autofill]:[-webkit-text-fill-color:#0b1b3a] [&:-webkit-autofill:hover]:shadow-[inset_0_0_0px_1000px_#ffffff] [&:-webkit-autofill:focus]:shadow-[inset_0_0_0px_1000px_#ffffff] ${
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
												<Label htmlFor="password" className="text-xs font-medium text-slate-700">
													Password <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
												</Label>
												<div className="flex items-center gap-3">
													{fieldErrors.password && (
														<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
															<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
															{fieldErrors.password}
														</span>
													)}
													<button
														type="button"
														className="text-[11px] font-medium text-[#2f6bff] hover:underline cursor-pointer"
														onClick={() => {
															setMode("forgot");
															if (username.trim()) {
																setEmail(username.trim());
															}
															setNewPassword("");
															setConfirmPassword("");
															setOtp("");
															setIsOtpVerified(false);
															setResetToken("");
															setErrorMessage("");
															setInfoMessage("");
															setFieldErrors({});
														}}
													>
														Forgot password?
													</button>
												</div>
											</div>
											<div className="relative">
												<Lock className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
												<Input
													id="password"
													type={showPassword ? "text" : "password"}
													placeholder="Enter your password"
													value={password}
													onChange={(e) => {
														setPassword(e.target.value);
														clearFieldError("password");
														if (errorMessage && !isLockedOut) {
															setErrorMessage("");
														}
													}}
													onInput={() => {
														clearFieldError("password");
														if (errorMessage && !isLockedOut) {
															setErrorMessage("");
														}
													}}
													className={`h-10.5 pl-10 pr-10 rounded-xl bg-white text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all dark:bg-white [&:-webkit-autofill]:shadow-[inset_0_0_0px_1000px_#ffffff] [&:-webkit-autofill]:[-webkit-text-fill-color:#0b1b3a] [&:-webkit-autofill:hover]:shadow-[inset_0_0_0px_1000px_#ffffff] [&:-webkit-autofill:focus]:shadow-[inset_0_0_0px_1000px_#ffffff] ${
														fieldErrors.password
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff] focus:ring-1 focus:ring-[#2f6bff]/25"
													}`}
													autoComplete="current-password"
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
									</>
								)}

								{/* Forgot Password Mode */}
								{mode === "forgot" && (
									<div className="space-y-1.5">
										<div className="flex items-center justify-between">
											<Label htmlFor="email" className="text-xs font-medium text-slate-700">
												Email Address or Username <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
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
												type="text"
												placeholder="name@company.com or username"
												value={email}
												onChange={(e) => {
													const val = e.target.value;
													setEmail(val);
													clearFieldError("email");
													if (errorMessage && !isLockedOut) {
														setErrorMessage("");
													}
												}}
												onInput={() => {
													clearFieldError("email");
													if (errorMessage && !isLockedOut) {
														setErrorMessage("");
													}
												}}
												className={`h-10.5 pl-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
													fieldErrors.email
														? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
														: "border-[#e3ebf8] focus:border-[#2f6bff] focus:ring-1 focus:ring-[#2f6bff]/25"
												}`}
												autoComplete="email username"
											/>
										</div>
									</div>
								)}

								{/* Forgot Username Mode */}
								{mode === "forgot_username" && (
									<div className="space-y-1.5">
										<div className="flex items-center justify-between">
											<Label htmlFor="forgot-user-email" className="text-xs font-medium text-slate-700">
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
												id="forgot-user-email"
												type="email"
												placeholder="name@company.com"
												value={email}
												onChange={(e) => {
													const val = e.target.value;
													setEmail(val);
													clearFieldError("email");
													if (errorMessage && !isLockedOut) {
														setErrorMessage("");
													}
												}}
												onInput={() => {
													clearFieldError("email");
													if (errorMessage && !isLockedOut) {
														setErrorMessage("");
													}
												}}
												className={`h-10.5 pl-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
													fieldErrors.email
														? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
														: "border-[#e3ebf8] focus:border-[#2f6bff] focus:ring-1 focus:ring-[#2f6bff]/25"
												}`}
												autoComplete="email"
											/>
										</div>
									</div>
								)}

								{/* Reset Password & Force Change Password Mode */}
								{(mode === "reset" || mode === "force_change_password") && (
									<>
										{mode === "reset" && (
											<>
												<div className="space-y-1.5">
													<Label className="text-xs font-medium text-slate-700">Target Account</Label>
													<div className="flex items-center justify-between rounded-xl border border-[#e3ebf8] bg-[#f7f9ff] px-3.5 py-2 text-xs text-slate-600">
														<span className="truncate">{email || "Account"}</span>
														<button
															type="button"
															onClick={() => {
																setMode("forgot");
																setErrorMessage("");
																setInfoMessage("");
																setFieldErrors({});
															}}
															className="text-xs font-semibold text-[#2f6bff] hover:underline cursor-pointer"
														>
															Change
														</button>
													</div>
												</div>

												<div className="space-y-1.5">
													<div className="flex items-center justify-between">
														<Label htmlFor="otp" className="text-xs font-medium text-slate-700">
															Verification OTP Code <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
														</Label>
														<div className="flex items-center gap-2">
															{fieldErrors.otp && (
																<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
																	<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
																	{fieldErrors.otp}
																</span>
															)}
															{isOtpVerified ? (
																<span className="flex items-center gap-1 text-[11px] font-semibold text-emerald-700">
																	<CheckCircle2 className="h-3.5 w-3.5" /> Verified
																</span>
															) : (
																<button
																	type="button"
														disabled={isSendingOtp || resendCooldown > 0}
														onClick={handleResendOtp}
														className="text-[11px] font-medium text-[#2f6bff] hover:underline disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
													>
														{resendCooldown > 0 ? `Resend in ${resendCooldown}s` : "Resend Code"}
														</button>
															)}
														</div>
													</div>
													<div className="flex gap-2">
														<div className="relative flex-1">
															<KeyRound className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
															<Input
																id="otp"
																type="text"
																placeholder="6-digit code"
																maxLength={6}
																value={otp}
																disabled={isOtpVerified}
																onChange={(e) => {
																	setOtp(e.target.value.replace(/\D/g, ""));
																	clearFieldError("otp");
																}}
																className={`h-10.5 pl-10 rounded-xl bg-[#f7f9ff] font-mono tracking-widest text-sm text-[#0b1b3a] placeholder:tracking-normal transition-all disabled:opacity-50 ${
																	fieldErrors.otp
																		? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
																		: "border-[#e3ebf8] focus:border-[#2f6bff]"
																}`}
															/>
														</div>
														{!isOtpVerified && (
															<Button
																type="button"
																disabled={isVerifyingOtp}
																onClick={handleVerifyOtp}
																className="h-10.5 px-4 rounded-xl bg-[#eef3ff] text-xs font-semibold text-[#2f6bff] hover:bg-[#e0e9ff] border border-[#d5e2ff] cursor-pointer"
															>
																{isVerifyingOtp ? "Verifying..." : "Verify Code"}
															</Button>
														)}
													</div>
												</div>
											</>
										)}

										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="newPassword" className="text-xs font-medium text-slate-700">
													New Password <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
												</Label>
												{fieldErrors.newPassword && (
													<span className="text-[11px] font-medium text-rose-400 animate-in fade-in flex items-center gap-1">
														<span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
														{fieldErrors.newPassword}
													</span>
												)}
											</div>
											<div className="relative">
												<Lock className="absolute top-1/2 left-3.5 -translate-y-1/2 h-4 w-4 text-slate-500" />
												<Input
													id="newPassword"
													type={showNewPassword ? "text" : "password"}
													placeholder="Enter new password"
													value={newPassword}
													onChange={(e) => {
														setNewPassword(e.target.value);
														clearFieldError("newPassword");
													}}
													className={`h-10.5 pl-10 pr-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
														fieldErrors.newPassword
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff]"
													}`}
												/>
												<button
													type="button"
													onClick={() => setShowNewPassword(!showNewPassword)}
													className="absolute top-1/2 right-3 -translate-y-1/2 text-slate-500 hover:text-[#0b1b3a] cursor-pointer"
												>
													{showNewPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
												</button>
											</div>
										</div>

										<div className="space-y-1.5">
											<div className="flex items-center justify-between">
												<Label htmlFor="confirmPassword" className="text-xs font-medium text-slate-700">
													Confirm New Password <span className="text-rose-400 font-bold ml-0.5" aria-hidden="true">*</span>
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
													id="confirmPassword"
													type={showConfirmPassword ? "text" : "password"}
													placeholder="Re-enter new password"
													value={confirmPassword}
													onChange={(e) => {
														setConfirmPassword(e.target.value);
														clearFieldError("confirmPassword");
													}}
													className={`h-10.5 pl-10 pr-10 rounded-xl bg-[#f7f9ff] text-sm text-[#0b1b3a] placeholder:text-slate-400 transition-all ${
														fieldErrors.confirmPassword
															? "border-rose-500/80 ring-1 ring-rose-500/30 focus:border-rose-500 focus:ring-rose-500/40"
															: "border-[#e3ebf8] focus:border-[#2f6bff]"
													}`}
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

									</>
								)}

								<Button
									type="submit"
									className="mt-2 h-11 w-full rounded-xl bg-[#2f6bff] font-semibold text-white shadow-[0_12px_28px_rgba(47,107,255,0.28)] transition hover:bg-[#2457d6] disabled:opacity-40"
									disabled={
										isLoading ||
										isLoggingIn ||
										isLockedOut ||
										isSendingOtp ||
										isRetrievingUsername ||
										(mode === "reset" && isResetting) ||
										(mode === "force_change_password" && isChangingTempPassword)
									}
								>
									{isLockedOut
										? `Try again in ${lockoutCountdown}`
										: mode === "login"
											? isLoading || isLoggingIn
												? "Signing in..."
												: "Sign In"
											: mode === "forgot"
												? isSendingOtp
													? "Sending OTP..."
													: "Send Verification Code"
												: mode === "forgot_username"
													? isRetrievingUsername
														? "Retrieving..."
														: "Retrieve Username"
													: mode === "force_change_password"
														? isChangingTempPassword
															? "Setting Password..."
															: "Set Password & Continue"
														: isResetting
															? "Updating Password..."
															: "Update Password"}
								</Button>

								{mode === "login" && (
									<div className="pt-2 text-center text-xs">
										<button
											type="button"
											className="font-medium text-[#2f6bff] hover:underline transition-colors cursor-pointer"
											onClick={() => {
												setMode("forgot_username");
												setEmail("");
												setErrorMessage("");
												setInfoMessage("");
												setFieldErrors({});
											}}
										>
											Forgot your username?
										</button>
									</div>
								)}							</form>
						</div>
					</section>
					</div>
				</div>
			</main>

			<footer className="relative z-10 w-full border-t border-[#e0e8f4]">
				<div className="mx-auto max-w-[1440px] px-5 py-4 text-center text-[11px] text-slate-500 sm:px-6 lg:px-10">
					<span>{branding.footerText}</span>
				</div>
			</footer>
		</div>
	);
}
