import { BusinessUnitsView } from "@enterprise/components/user-groups/businessUnitsView";

export default function GovernanceBusinessUnitsPage() {
	return (
		<div className="no-padding-parent flex h-[calc(100dvh-1rem)] min-w-0 max-w-full w-full flex-col p-4">
			<BusinessUnitsView />
		</div>
	);
}