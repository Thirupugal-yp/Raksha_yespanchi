import { Button } from "@/components/ui/button";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/components/ui/dropdownMenu";
import { Input } from "@/components/ui/input";
import { ProviderIconType, RenderProviderIcon } from "@/lib/constants/icons";
import { ProviderLabels } from "@/lib/constants/logs";
import { PlusIcon, Search, Settings2Icon, X } from "lucide-react";
import { useState } from "react";

export type ProviderOption = { name: string };

interface AddProviderDropdownProps {
	/** Provider names that are already in the sidebar (configured or added) */
	existingInSidebar: Set<string>;
	/** All known provider options to show (e.g. from ProviderNames / allProviders) */
	knownProviders: ProviderOption[];
	onSelectKnownProvider: (name: string) => void;
	onAddCustomProvider: () => void;
	disabled?: boolean;
	/** Optional: use compact trigger for empty state */
	variant?: "default" | "empty";
}

export function AddProviderDropdown({
	existingInSidebar,
	knownProviders,
	onSelectKnownProvider,
	onAddCustomProvider,
	disabled = false,
	variant = "default",
}: AddProviderDropdownProps) {
	const [search, setSearch] = useState("");
	const availableKnown = knownProviders.filter((p) => !existingInSidebar.has(p.name));
	const hasKnown = availableKnown.length > 0;
	const normalizedSearch = search.trim().toLowerCase();
	const filteredKnown = availableKnown.filter((p) => {
		if (!normalizedSearch) return true;
		const label = ProviderLabels[p.name as keyof typeof ProviderLabels] ?? p.name;
		return label.toLowerCase().includes(normalizedSearch) || p.name.toLowerCase().includes(normalizedSearch);
	});

	return (
		<DropdownMenu
			onOpenChange={(open) => {
				if (!open) setSearch("");
			}}
		>
			<DropdownMenuTrigger asChild>
				<Button
					variant="outline"
					size={variant === "empty" ? "default" : "sm"}
					data-testid="add-provider-btn"
					className={variant === "empty" ? "" : "w-full justify-start"}
					aria-label="Add new provider"
					disabled={disabled}
				>
					<PlusIcon className="h-4 w-4" />
					{variant === "empty" ? <span>Add provider</span> : <div className="text-xs">Add New Provider</div>}
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent
				align="start"
				className="custom-scrollbar max-h-[min(70vh,24rem)] min-w-[var(--radix-dropdown-menu-trigger-width)] overflow-y-auto"
				data-testid="add-provider-dropdown"
			>
				{hasKnown && (
					<div
						className="bg-popover sticky top-0 z-10 -mx-1 -mt-1 mb-1 border-b px-2 pt-2 pb-1.5"
						onClick={(e) => e.stopPropagation()}
						onPointerDown={(e) => e.stopPropagation()}
						onKeyDown={(e) => {
							if (e.key !== "Escape") {
								e.stopPropagation();
							}
						}}
					>
						<div className="relative">
							<Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-2 h-3.5 w-3.5 -translate-y-1/2" />
							<Input
								type="text"
								value={search}
								onChange={(e) => setSearch(e.target.value)}
								placeholder="Search providers..."
								aria-label="Search new providers"
								data-testid="add-provider-search"
								className="h-7 pr-6 pl-7 text-xs"
							/>
							{search && (
								<button
									type="button"
									onClick={() => setSearch("")}
									aria-label="Clear search"
									className="text-muted-foreground hover:text-foreground absolute top-1/2 right-1.5 -translate-y-1/2"
								>
									<X className="h-3.5 w-3.5" />
								</button>
							)}
						</div>
					</div>
				)}
				{hasKnown && filteredKnown.length === 0 ? (
					<div className="text-muted-foreground px-2 py-2 text-center text-xs">No matching providers</div>
				) : (
					filteredKnown.map((p) => (
						<DropdownMenuItem key={p.name} data-testid={`add-provider-option-${p.name}`} onSelect={() => onSelectKnownProvider(p.name)}>
							<RenderProviderIcon provider={p.name as ProviderIconType} size="sm" className="h-4 w-4" />
							<span>{ProviderLabels[p.name as keyof typeof ProviderLabels] ?? p.name}</span>
						</DropdownMenuItem>
					))
				)}
				{hasKnown && <DropdownMenuSeparator />}
				{/* Add New Provider > Custom provider... — used by E2E (add-provider-option-custom) */}
				<DropdownMenuItem data-testid="add-provider-option-custom" onSelect={onAddCustomProvider}>
					<Settings2Icon className="h-4 w-4" />
					<span>Custom provider...</span>
				</DropdownMenuItem>
			</DropdownMenuContent>
		</DropdownMenu>
	);
}