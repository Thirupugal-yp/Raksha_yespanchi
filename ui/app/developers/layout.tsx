import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { DevelopersFull } from "../index/sections/developersFull";

function DevelopersPage() {
	return (
		<LandingShell activeNav="developers">
			<DevelopersFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/developers")({
	component: DevelopersPage,
});
