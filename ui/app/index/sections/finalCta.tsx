import { Button } from "@/components/ui/button";
import { Calendar } from "lucide-react";
import { useNavigate } from "@tanstack/react-router";
import { useLanding } from "../landingShell";

export function FinalCta() {
	const { isLoggedIn, openDemo } = useLanding();
	const navigate = useNavigate();

	return (
		<section className="bg-[#f3f6fb] px-5 pt-12 pb-20 sm:px-6 lg:px-10 lg:pt-14">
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
								onClick={openDemo}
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
	);
}
