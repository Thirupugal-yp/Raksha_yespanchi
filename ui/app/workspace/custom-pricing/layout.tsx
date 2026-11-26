import { createFileRoute, Outlet, useChildMatches, useLocation } from "@tanstack/react-router";
import { NoPermissionView } from "@/components/noPermissionView";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import CustomPricingPage from "./page";

function CustomPricingLayout({ children }: { children: React.ReactNode }) {
	const pathname = useLocation({ select: (l) => l.pathname });
	const isOverrides = pathname.startsWith("/workspace/custom-pricing/overrides");
	const hasAccess = useRbacAny(
		isOverrides
			? [RbacResource.PricingOverrides, RbacResource.Settings, RbacResource.Governance]
			: [RbacResource.ModelSettings, RbacResource.Settings, RbacResource.Governance],
		RbacOperation.View,
	);
	if (!hasAccess) {
		return <NoPermissionView entity={isOverrides ? "pricing overrides" : "model settings"} />;
	}
	return <>{children}</>;
}

function RouteComponent() {
	const childMatches = useChildMatches();
	return <CustomPricingLayout>{childMatches.length === 0 ? <CustomPricingPage /> : <Outlet />}</CustomPricingLayout>;
}

export const Route = createFileRoute("/workspace/custom-pricing")({
	component: RouteComponent,
});