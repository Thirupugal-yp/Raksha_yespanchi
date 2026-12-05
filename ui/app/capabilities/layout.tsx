import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { CapabilitiesFull } from "../index/sections/capabilitiesFull";

function CapabilitiesPage() {
	return (
		<LandingShell activeNav="capabilities">
			<CapabilitiesFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/capabilities")({
	component: CapabilitiesPage,
});
