import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { createFileRoute } from "@tanstack/react-router";
import ComplexityRouterPage from "./page";

function RouteComponent() {
	const hasRoutingRulesAccess = useRbacAny([RbacResource.ComplexityRouter, RbacResource.Governance], RbacOperation.View);
	if (!hasRoutingRulesAccess) {
		return <NoPermissionView entity="complexity router" />;
	}
	return <ComplexityRouterPage />;
}

export const Route = createFileRoute("/workspace/complexity-router")({
	component: RouteComponent,
});
