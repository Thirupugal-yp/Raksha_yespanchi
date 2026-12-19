import FullPageLoader from "@/components/fullPageLoader";
import { useIsAuthEnabledQuery } from "@/lib/store";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { AlertCircle, Loader2, PanelLeftOpen } from "lucide-react";
import { PromptSidebar } from "./fragments/sidebar";
import { PlaygroundPanel } from "./fragments/playgroundPanel";
import { SettingsPanel } from "./fragments/settingsPanel";
import { DeleteFolderDialog, DeletePromptDialog } from "./components/alerts";
import { PromptSheets } from "./components/sheets";
import { PromptAccessDialog } from "./components/promptAccessDialog";
import { EmptyState, PromptsEmptyState } from "./components/emptyState";
import PromptsViewHeader from "./components/promptsViewHeader";
import { usePromptContext } from "./context";
import { isPromptMemberRole } from "./utils/memberRole";
import PromptHistoryControls from "./components/promptHistoryControls";
import { PromptRepoFilesDialog } from "./components/promptRepoFilesDialog";
import { Files } from "lucide-react";
import { useEffect, useState } from "react";

export default function PromptsView() {
	const [filesOpen, setFilesOpen] = useState(false);
	const {
		folders,
		prompts,
		foldersLoading,
		promptsLoading,
		foldersError,
		promptsError,
		isLoadingPlayground,
		playgroundError,
		selectedPromptId,
		isSidebarOpen,
		toggleSidebar,
		isSettingsOpen,
	} = usePromptContext();

	const { data: authStatus } = useIsAuthEnabledQuery();
	const isUserRole = isPromptMemberRole(authStatus?.role);

	useEffect(() => {
		const openFiles = () => setFilesOpen(true);
		window.addEventListener("prompt-repo:files-open", openFiles);
		return () => window.removeEventListener("prompt-repo:files-open", openFiles);
	}, []);

	if (foldersLoading || promptsLoading) {
		return <FullPageLoader />;
	}

	if (foldersError || promptsError) {
		return (
			<div className="no-padding-parent no-border-parent p-4">
				<Alert variant="destructive">
					<AlertCircle className="h-4 w-4" />
					<AlertDescription>Failed to load prompt repository</AlertDescription>
				</Alert>
			</div>
		);
	}

	return (
		<div className="no-padding-parent no-border-parent bg-background flex h-full max-h-full min-h-0 w-full flex-col overflow-hidden">
			<PromptRepoFilesDialog
				open={filesOpen}
				onOpenChange={setFilesOpen}
				canAttach={Boolean(selectedPromptId) && !isLoadingPlayground && !playgroundError}
			/>
			<DeleteFolderDialog />
			<DeletePromptDialog />
			<PromptSheets />
			<PromptAccessDialog />

			<ResizablePanelGroup
				key={`outer-group-${isSidebarOpen ? "expanded" : "collapsed"}`}
				direction="horizontal"
				className="h-full min-h-0 flex-1"
			>
				{isSidebarOpen && (
					<>
						<ResizablePanel defaultSize="22%" minSize="18%" maxSize="32%" className="bg-card mr-1 overflow-hidden rounded-r-md">
							<PromptSidebar />
						</ResizablePanel>
						<ResizableHandle className="mr-1 bg-transparent" />
					</>
				)}

				<ResizablePanel defaultSize={isSidebarOpen ? "78%" : "100%"} minSize="40%" className="flex min-h-0 flex-col overflow-hidden">
					{selectedPromptId ? (
						<ResizablePanelGroup
							key={`settings-group-${isSettingsOpen ? "expanded" : "collapsed"}`}
							direction="horizontal"
							className="h-full min-h-0 flex-1"
						>
							<ResizablePanel
								defaultSize={isSettingsOpen ? "72%" : "100%"}
								minSize="40%"
								className="flex min-h-0 flex-col overflow-hidden"
							>
								<div className="bg-card flex h-full min-h-0 w-full min-w-0 flex-col overflow-hidden rounded-md">
									<PromptsViewHeader />

									{playgroundError ? (
										<div className="flex flex-1 items-center justify-center p-4">
											<Alert variant="destructive" className="max-w-md">
												<AlertCircle className="h-4 w-4" />
												<AlertDescription>{playgroundError}</AlertDescription>
											</Alert>
										</div>
									) : isLoadingPlayground ? (
										<div className="flex flex-1 items-center justify-center">
											<Loader2 className="text-muted-foreground h-5 w-5 animate-spin" />
										</div>
									) : (
										<PlaygroundPanel />
									)}
								</div>
							</ResizablePanel>
							{isSettingsOpen && (
								<>
									<ResizableHandle className="ml-1 bg-transparent" />
									<ResizablePanel
										defaultSize="28%"
										minSize="20%"
										maxSize="40%"
										className="bg-card ml-1 overflow-hidden rounded-l-md"
									>
										<SettingsPanel />
									</ResizablePanel>
								</>
							)}
						</ResizablePanelGroup>
					) : (
						<div className="bg-card flex h-full min-h-0 w-full min-w-0 flex-col overflow-hidden rounded-md">
							<div className="flex h-full flex-col">
								<div className="flex items-center justify-between gap-4 border-b px-4 py-3">
									{!isSidebarOpen ? (
										<Button
											variant="outline"
											size="sm"
											onClick={toggleSidebar}
											className="h-8 gap-1.5"
											data-testid="show-prompts-sidebar-btn"
										>
											<PanelLeftOpen className="h-4 w-4" />
											Show Prompts
										</Button>
									) : (
										<div />
									)}
									<div className="ml-auto flex items-center gap-3">
										<Button
											variant="outline"
											size="sm"
											className="h-8 gap-1.5"
											onClick={() => setFilesOpen(true)}
											data-testid="empty-state-open-files"
										>
											<Files className="h-4 w-4" />
											Files
										</Button>
										{!isUserRole ? <PromptHistoryControls /> : null}
									</div>
								</div>
								<div className="flex-1">
									<EmptyState />
								</div>
							</div>
						</div>
					)}
				</ResizablePanel>
			</ResizablePanelGroup>
		</div>
	);
}
