import { QueryErrorBanner } from "@/components/queryErrorBanner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { getErrorMessage } from "@/lib/store";
import { Link } from "@tanstack/react-router";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { useGetLoadBalancerRoutesQuery, useUpdateLoadBalancerConfigMutation } from "@enterprise/lib/store/apis/loadBalancerApi";
import { LoadBalancerConfig } from "@enterprise/lib/types/workspace";
import { Activity, Gauge, Route, Settings2, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

export default function AdaptiveRoutingView() {
	const hasUpdateAccess = useRbacAny([RbacResource.AdaptiveRoutingSettings, RbacResource.AdaptiveRouter], RbacOperation.Update);

	const [pollMs, setPollMs] = useState(8000);
	const { data, isLoading: loading, isError, error, refetch } = useGetLoadBalancerRoutesQuery(undefined, { pollingInterval: pollMs });
	useEffect(() => {
		setPollMs(isError ? 0 : 8000);
	}, [isError]);
	const [updateConfig, { isLoading: saving }] = useUpdateLoadBalancerConfigMutation();

	const saveConfig = async (patch: Partial<LoadBalancerConfig>) => {
		if (!data) return;
		try {
			await updateConfig({ ...data.config, ...patch }).unwrap();
			toast.success("Adaptive routing settings saved");
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	if (loading && !data) {
		return <div className="text-muted-foreground p-6 text-sm">Loading adaptive routing…</div>;
	}

	if (isError && !data) {
		return (
			<div className="flex flex-col gap-3 p-6">
				<QueryErrorBanner
					testId="adaptive-routing-query-error"
					message={getErrorMessage(error) || "Failed to load adaptive routing."}
				/>
				<Button type="button" size="sm" variant="outline" className="w-fit" onClick={() => void refetch()}>
					Retry
				</Button>
			</div>
		);
	}

	if (!data) {
		return null;
	}

	return (
		<div className="flex w-full flex-col gap-6 p-1">
			<div className="flex flex-col justify-between gap-4 md:flex-row md:items-center">
				<div>
					<h1 className="flex items-center gap-2 text-2xl font-semibold">
						<Gauge className="h-6 w-6" />
						Adaptive Routing
					</h1>
					<p className="text-muted-foreground mt-1 text-sm">
						Score providers (directions) and keys (routes) from live workspace inventory, then persist selection policy.
					</p>
				</div>
				<Button asChild variant="outline">
					<Link to="/workspace/adaptive-routing/settings">
						<Settings2 className="h-4 w-4" />
						Settings
					</Link>
				</Button>
			</div>

			{!hasUpdateAccess && (
				<Alert variant="default" className="border-amber-500/50 bg-amber-50/10 text-amber-600 dark:text-amber-400">
					<ShieldAlert className="h-4 w-4" />
					<AlertTitle>View-Only Access</AlertTitle>
					<AlertDescription>You have view-only permissions for adaptive routing. Modifying configuration is disabled.</AlertDescription>
				</Alert>
			)}

			<div className="grid gap-4 md:grid-cols-3">
				<Card>
					<CardHeader className="pb-2">
						<CardTitle className="text-sm font-medium">Load balancer</CardTitle>
						<CardDescription>Master switch for adaptive selection</CardDescription>
					</CardHeader>
					<CardContent className="flex items-center justify-between">
						<span className="text-sm">{data.config.enabled ? "Enabled" : "Disabled"}</span>
						<Switch checked={data.config.enabled} disabled={saving || !hasUpdateAccess} onCheckedChange={(enabled) => void saveConfig({ enabled })} />
					</CardContent>
				</Card>
				<Card>
					<CardHeader className="pb-2">
						<CardTitle className="text-sm font-medium">Directions</CardTitle>
						<CardDescription>Configured providers</CardDescription>
					</CardHeader>
					<CardContent className="text-2xl font-semibold">{data.directions.length}</CardContent>
				</Card>
				<Card>
					<CardHeader className="pb-2">
						<CardTitle className="text-sm font-medium">Routes</CardTitle>
						<CardDescription>Provider keys available for weighting</CardDescription>
					</CardHeader>
					<CardContent className="text-2xl font-semibold">{data.routes.length}</CardContent>
				</Card>
			</div>

			<Card>
				<CardHeader>
					<CardTitle className="flex items-center gap-2 text-base">
						<Activity className="h-4 w-4" />
						Directions
					</CardTitle>
				</CardHeader>
				<CardContent>
					{data.directions.length === 0 ? (
						<p className="text-muted-foreground text-sm">No providers configured yet.</p>
					) : (
						<Table>
							<TableHeader>
								<TableRow>
									<TableHead>Provider</TableHead>
									<TableHead>Keys</TableHead>
									<TableHead>Status</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{data.directions.map((direction) => (
									<TableRow key={direction.provider}>
										<TableCell className="font-medium">{direction.provider}</TableCell>
										<TableCell>{direction.key_count}</TableCell>
										<TableCell>
											<Badge variant={direction.status === "degraded" ? "destructive" : direction.status === "healthy" ? "secondary" : "outline"}>
												{direction.status || "unknown"}
											</Badge>
										</TableCell>
									</TableRow>
								))}
							</TableBody>
						</Table>
					)}
				</CardContent>
			</Card>

			<Card>
				<CardHeader>
					<CardTitle className="flex items-center gap-2 text-base">
						<Route className="h-4 w-4" />
						Routes
					</CardTitle>
				</CardHeader>
				<CardContent>
					{data.routes.length === 0 ? (
						<p className="text-muted-foreground text-sm">No provider keys found.</p>
					) : (
						<Table>
							<TableHeader>
								<TableRow>
									<TableHead>Provider</TableHead>
									<TableHead>Key</TableHead>
									<TableHead>Weight</TableHead>
									<TableHead>Status</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{data.routes.map((route) => (
									<TableRow key={`${route.provider}-${route.key_id}`}>
										<TableCell>{route.provider}</TableCell>
										<TableCell className="font-medium">{route.key_name || route.key_id}</TableCell>
										<TableCell className="font-mono text-xs">{route.weight}</TableCell>
										<TableCell>
											<Badge variant={route.status === "degraded" ? "destructive" : route.status === "healthy" && route.enabled ? "secondary" : "outline"}>
												{route.status}
											</Badge>
										</TableCell>
									</TableRow>
								))}
							</TableBody>
						</Table>
					)}
				</CardContent>
			</Card>
		</div>
	);
}
