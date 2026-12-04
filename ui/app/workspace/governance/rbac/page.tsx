import RBACView from "@enterprise/components/rbac/rbacView";

export default function GovernanceRbacPage() {
	return (
		<div className="no-padding-parent flex h-[calc(100dvh-1rem)] min-w-0 max-w-full w-full flex-col p-4">
			<RBACView />
		</div>
	);
}