import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbac } from "@enterprise/lib";
import { createFileRoute } from "@tanstack/react-router";
import ConnectorsPage from "./page";

function RouteComponent() {
	const hasObservabilityAccess = useRbac(RbacResource.Observability, RbacOperation.View);
	if (!hasObservabilityAccess) {
		return <NoPermissionView entity="observability settings" />;
	}
	return <ConnectorsPage />;
}

export const Route = createFileRoute("/workspace/logs/connectors")({
	component: RouteComponent,
});