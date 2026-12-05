import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { FaqFull } from "../index/sections/faqFull";

function FaqPage() {
	return (
		<LandingShell activeNav="faq">
			<FaqFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/faq")({
	component: FaqPage,
});
