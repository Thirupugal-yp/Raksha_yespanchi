import UsersView from "@enterprise/components/user-groups/usersView";

export default function GovernanceUsersPage() {
	return (
		<div className="no-padding-parent h-[calc(100dvh-1rem)] min-w-0 max-w-full w-full p-4">
			<UsersView />
		</div>
	);
}