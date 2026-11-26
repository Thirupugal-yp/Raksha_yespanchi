import { createFileRoute, Outlet, useChildMatches } from "@tanstack/react-router";
import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbac, useRbacAny } from "@enterprise/lib";
import GuardrailsPage from "./page";

function RouteComponent() {
	// Sidebar allows Config/Rules OR Providers; parent layout must not block Providers-only or Rules-only users.
	const hasGuardrailsConfigAccess = useRbacAny([RbacResource.GuardrailRules, RbacResource.GuardrailsConfig], RbacOperation.View);
	const hasGuardrailsProvidersAccess = useRbac(RbacResource.GuardrailsProviders, RbacOperation.View);
	const hasGuardrailsAccess = hasGuardrailsConfigAccess || hasGuardrailsProvidersAccess;
	const childMatches = useChildMatches();
	if (!hasGuardrailsAccess) {
		return <NoPermissionView entity="guardrails" />;
	}
	return childMatches.length === 0 ? <GuardrailsPage /> : <Outlet />;
}

export const Route = createFileRoute("/workspace/guardrails")({
	component: RouteComponent,
});