import { ArrowRight } from "lucide-react";
import { useNavigate } from "@tanstack/react-router";
import { useLanding } from "../landingShell";

export function FinalCta() {
	const { isLoggedIn, openDemo, productName } = useLanding();
	const navigate = useNavigate();

	return (
		<section className="border-t border-[#e8eef6] bg-[#0a1628] px-5 py-20 sm:px-6 lg:px-10 lg:py-24">
			<div className="mx-auto max-w-[720px] text-center">
				<p className="yp-display text-[14px] font-semibold tracking-[0.2em] text-[#d4af37] uppercase">
					{productName}
				</p>
				<h2 className="mt-5 text-[2rem] font-semibold tracking-[-0.035em] text-white sm:text-[2.5rem]">
					Ready to secure your AI perimeter?
				</h2>
				<p className="mx-auto mt-4 max-w-lg text-[16px] leading-relaxed text-white/55">
					Talk with our team, or start in the cloud sandbox today.
				</p>
				<div className="mt-10 flex flex-wrap items-center justify-center gap-3.5">
					<button
						type="button"
						onClick={() => navigate({ to: isLoggedIn ? "/workspace" : "/signup" })}
						className="yp-btn yp-btn-inverse yp-btn-shine !h-12 !px-6 !text-[15px]"
					>
						Get Started Free
						<ArrowRight className="h-4 w-4" />
					</button>
					<button type="button" onClick={openDemo} className="yp-btn yp-btn-ghost !h-12 !px-6 !text-[15px]">
						Book Demo
					</button>
				</div>
			</div>
		</section>
	);
}
