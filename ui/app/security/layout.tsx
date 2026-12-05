import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { SecurityFull } from "../index/sections/securityFull";

function SecurityPage() {
	return (
		<LandingShell activeNav="security">
			<SecurityFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/security")({
	component: SecurityPage,
});
