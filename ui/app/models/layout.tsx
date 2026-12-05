import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { ModelsFull } from "../index/sections/modelsFull";

function ModelsPage() {
	return (
		<LandingShell activeNav="models">
			<ModelsFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/models")({
	component: ModelsPage,
});
