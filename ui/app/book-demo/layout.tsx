import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { BookDemoFull } from "../index/sections/bookDemoFull";

function BookDemoPage() {
	return (
		<LandingShell activeNav="book-demo">
			<BookDemoFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/book-demo")({
	component: BookDemoPage,
});
