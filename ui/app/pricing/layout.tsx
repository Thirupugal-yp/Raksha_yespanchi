import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { PricingFull } from "../index/sections/pricingFull";

function PricingPage() {
	return (
		<LandingShell activeNav="pricing">
			<PricingFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/pricing")({
	component: PricingPage,
});
