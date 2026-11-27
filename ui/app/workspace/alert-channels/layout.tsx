import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { createFileRoute } from "@tanstack/react-router";
import AlertChannelsPage from "./page";

function RouteComponent() {
	const hasAccess = useRbacAny([RbacResource.AlertChannels, RbacResource.Observability], RbacOperation.View);
	if (!hasAccess) {
		return <NoPermissionView entity="alert channels" />;
	}
	return <AlertChannelsPage />;
}

export const Route = createFileRoute("/workspace/alert-channels")({
	component: RouteComponent,
});
