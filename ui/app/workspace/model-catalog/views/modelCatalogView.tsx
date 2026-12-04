import { NoPermissionView } from "@/components/noPermissionView";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import AttributesTab from "./attributesTab";
import OverviewTab from "./overviewTab";

export default function ModelCatalogView() {
	const hasAccess = useRbacAny([RbacResource.ModelCatalog, RbacResource.ModelProvider], RbacOperation.View);

	if (!hasAccess) {
		return <NoPermissionView entity="model catalog" />;
	}

	return (
		<div className="no-padding-parent flex h-[calc(100dvh-1rem)] min-h-0 w-full max-w-full min-w-0 flex-col overflow-hidden p-4">
			<Tabs defaultValue="overview" className="flex min-h-0 grow flex-col gap-4">
				<TabsList className="shrink-0">
					<TabsTrigger value="overview" data-testid="model-catalog-tab-overview">
						Overview
					</TabsTrigger>
					<TabsTrigger value="attributes" data-testid="model-catalog-tab-attributes">
						Attributes
					</TabsTrigger>
				</TabsList>
				<TabsContent value="overview" className="min-h-0 overflow-auto">
					<OverviewTab hasAccess={hasAccess} />
				</TabsContent>
				<TabsContent value="attributes" className="flex min-h-0 flex-col">
					<AttributesTab hasAccess={hasAccess} />
				</TabsContent>
			</Tabs>
		</div>
	);
}