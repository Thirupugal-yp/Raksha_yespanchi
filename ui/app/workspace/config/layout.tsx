import { createFileRoute, Outlet, useChildMatches, useLocation } from "@tanstack/react-router";
import FullPageLoader from "@/components/fullPageLoader";
import { NoPermissionView } from "@/components/noPermissionView";
import { Button } from "@/components/ui/button";
import { getErrorMessage, useGetCoreConfigQuery } from "@/lib/store";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import ConfigPage from "./page";

function requiredResourcesForConfigPath(pathname: string): RbacResource[] {
	if (pathname.startsWith("/workspace/config/api-keys")) {
		return [RbacResource.APIKeys, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/client-settings")) {
		return [RbacResource.ClientSettings, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/compatibility")) {
		return [RbacResource.Compatibility, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/caching")) {
		return [RbacResource.Caching, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/security")) {
		return [RbacResource.Security, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/proxy")) {
		return [RbacResource.Proxy, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/performance-tuning")) {
		return [RbacResource.PerformanceTuning, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/feature-flags")) {
		return [RbacResource.FeatureFlags, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/logging") || pathname.startsWith("/workspace/config/observability")) {
		return [RbacResource.LogsSettings, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/mcp-gateway")) {
		return [RbacResource.MCPSettings, RbacResource.MCPGateway, RbacResource.Settings];
	}
	if (pathname.startsWith("/workspace/config/pricing-config")) {
		return [RbacResource.ModelSettings, RbacResource.PricingOverrides, RbacResource.Settings, RbacResource.Governance];
	}
	return [
		RbacResource.Settings,
		RbacResource.ClientSettings,
		RbacResource.Compatibility,
		RbacResource.Caching,
		RbacResource.Security,
		RbacResource.Proxy,
		RbacResource.APIKeys,
		RbacResource.PerformanceTuning,
		RbacResource.FeatureFlags,
		RbacResource.LogsSettings,
	];
}

function RouteComponent() {
	const pathname = useLocation({ select: (l) => l.pathname });
	const requiredAccess = useRbacAny(requiredResourcesForConfigPath(pathname), RbacOperation.View);
	const childMatches = useChildMatches();

	const { isLoading, isError, error, refetch } = useGetCoreConfigQuery({ fromDB: true }, { skip: !requiredAccess });

	if (!requiredAccess) {
		return <NoPermissionView entity="configuration" />;
	}

	if (isLoading) {
		return <FullPageLoader />;
	}

	if (isError) {
		return (
			<div className="flex h-full min-h-[40vh] flex-col items-center justify-center gap-3 p-6 text-center">
				<p className="text-destructive text-sm font-semibold">Failed to load configuration</p>
				<p className="text-muted-foreground max-w-md text-xs">{getErrorMessage(error)}</p>
				<Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
					Retry
				</Button>
			</div>
		);
	}

	return childMatches.length === 0 ? <ConfigPage /> : <Outlet />;
}

export const Route = createFileRoute("/workspace/config")({
	component: RouteComponent,
});