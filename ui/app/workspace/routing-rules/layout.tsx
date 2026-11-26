import { createFileRoute, Outlet, useChildMatches } from "@tanstack/react-router";
import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import RoutingRulesPage from "./page";

function RouteComponent() {
	const hasRoutingRulesAccess = useRbacAny([RbacResource.RoutingRules, RbacResource.Governance], RbacOperation.View);
	const childMatches = useChildMatches();
	if (!hasRoutingRulesAccess) {
		return <NoPermissionView entity="routing rules" />;
	}
	return childMatches.length === 0 ? <RoutingRulesPage /> : <Outlet />;
}

export const Route = createFileRoute("/workspace/routing-rules")({
	component: RouteComponent,
});