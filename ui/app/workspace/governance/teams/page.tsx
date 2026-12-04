import { TeamsView } from "@enterprise/components/user-groups/teamsView";

export default function GovernanceTeamsPage() {
	return (
		<div className="no-padding-parent flex h-[calc(100dvh-1rem)] min-w-0 max-w-full w-full flex-col p-4" data-testid="teams-view">
			<TeamsView />
		</div>
	);
}