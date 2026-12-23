import { ArrowRight } from "lucide-react";
import { useNavigate } from "@tanstack/react-router";
import { useLanding } from "../landingShell";

export function FinalCta() {
	const { isLoggedIn, openDemo, productName } = useLanding();
	const navigate = useNavigate();

	return (
		<section className="border-t border-[#e8eef6] bg-[#0a1628] px-5 py-10 sm:px-6 sm:py-12 lg:px-10">
			<div className="mx-auto max-w-[700px] text-center">
				<p className="yp-display text-[13px] font-semibold tracking-[0.2em] text-[#d4af37] uppercase">
					{productName}
				</p>
				<h2 className="mt-2.5 text-[1.75rem] font-semibold leading-tight tracking-[-0.03em] text-white sm:text-[2.2rem]">
					Ready to secure your AI perimeter?
				</h2>
				<p className="mx-auto mt-2.5 max-w-md text-[15px] leading-relaxed text-white/65">
					Talk with our security team, or launch a live workspace in the cloud sandbox today.
				</p>
				<div className="mt-6 flex flex-wrap items-center justify-center gap-3">
					<button
						type="button"
						onClick={() => navigate({ to: isLoggedIn ? "/workspace" : "/signup" })}
						className="yp-btn yp-btn-inverse yp-btn-shine !h-11 !px-5 !text-[14px]"
					>
						Get Started Free
						<ArrowRight className="h-4 w-4" />
					</button>
					<button type="button" onClick={openDemo} className="yp-btn yp-btn-ghost !h-11 !px-5 !text-[14px]">
						Book Demo
					</button>
				</div>
			</div>
		</section>
	);
}
