import { createFileRoute } from "@tanstack/react-router";
import { LandingShell } from "../index/landingShell";
import { ProductsFull } from "../index/sections/productsFull";

function ProductsPage() {
	return (
		<LandingShell activeNav="products">
			<ProductsFull />
		</LandingShell>
	);
}

export const Route = createFileRoute("/products")({
	component: ProductsPage,
});
