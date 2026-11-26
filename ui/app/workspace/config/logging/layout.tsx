import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { createFileRoute } from "@tanstack/react-router";
import LoggingPage from "./page";

function RouteComponent() {
	const hasAccess = useRbacAny([RbacResource.LogsSettings, RbacResource.Settings], RbacOperation.View);
	if (!hasAccess) {
		return <NoPermissionView entity="logs settings" />;
	}
	return <LoggingPage />;
}

export const Route = createFileRoute("/workspace/config/logging")({
	component: RouteComponent,
});
