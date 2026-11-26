import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { createFileRoute } from "@tanstack/react-router";
import ModelCatalogPage from "./page";

function RouteComponent() {
	const hasAccess = useRbacAny([RbacResource.ModelCatalog, RbacResource.ModelProvider], RbacOperation.View);
	if (!hasAccess) {
		return <NoPermissionView entity="model catalog" />;
	}
	return <ModelCatalogPage />;
}

export const Route = createFileRoute("/workspace/model-catalog")({
	component: RouteComponent,
});