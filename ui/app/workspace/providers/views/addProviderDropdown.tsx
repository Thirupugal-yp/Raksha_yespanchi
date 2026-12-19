import { Button } from "@/components/ui/button";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/components/ui/dropdownMenu";
import { ProviderIconType, RenderProviderIcon } from "@/lib/constants/icons";
import { ProviderLabels } from "@/lib/constants/logs";
import { PlusIcon, Settings2Icon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { ProviderSearchField, providerMatchesSearch } from "./providerSearchField";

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
	const [open, setOpen] = useState(false);
	const [query, setQuery] = useState("");
	const searchRef = useRef<HTMLInputElement>(null);
	const availableKnown = useMemo(
		() => knownProviders.filter((p) => !existingInSidebar.has(p.name)),
		[knownProviders, existingInSidebar],
	);
	const filteredKnown = useMemo(
		() =>
			availableKnown.filter((p) =>
				providerMatchesSearch(p.name, ProviderLabels[p.name as keyof typeof ProviderLabels] ?? p.name, query),
			),
		[availableKnown, query],
	);
	const hasKnown = availableKnown.length > 0;
	const showCustom = providerMatchesSearch("custom", "Custom provider", query, true);

	useEffect(() => {
		if (!open) {
			setQuery("");
			return;
		}
		const frame = requestAnimationFrame(() => searchRef.current?.focus());
		return () => cancelAnimationFrame(frame);
	}, [open]);

	return (
		<DropdownMenu open={open} onOpenChange={setOpen}>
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
				className="flex max-h-[min(70vh,24rem)] min-w-[var(--radix-dropdown-menu-trigger-width)] flex-col overflow-hidden p-0"
				data-testid="add-provider-dropdown"
			>
				<div
					className="border-b p-1"
					onKeyDown={(event) => event.stopPropagation()}
					onPointerDown={(event) => event.stopPropagation()}
				>
					<ProviderSearchField
						value={query}
						onChange={setQuery}
						testId="add-provider-search"
						inputRef={searchRef}
					/>
				</div>
				<div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto p-1">
					{filteredKnown.map((p) => (
						<DropdownMenuItem key={p.name} data-testid={`add-provider-option-${p.name}`} onSelect={() => onSelectKnownProvider(p.name)}>
							<RenderProviderIcon provider={p.name as ProviderIconType} size="sm" className="h-4 w-4" />
							<span>{ProviderLabels[p.name as keyof typeof ProviderLabels] ?? p.name}</span>
						</DropdownMenuItem>
					))}
					{filteredKnown.length === 0 && (
						<div className="text-muted-foreground px-2 py-3 text-center text-xs" data-testid="add-provider-search-empty">
							No providers found
						</div>
					)}
					{hasKnown && showCustom && <DropdownMenuSeparator />}
					{/* Add New Provider > Custom provider... — used by E2E (add-provider-option-custom) */}
					{showCustom && (
						<DropdownMenuItem data-testid="add-provider-option-custom" onSelect={onAddCustomProvider}>
							<Settings2Icon className="h-4 w-4" />
							<span>Custom provider...</span>
						</DropdownMenuItem>
					)}
				</div>
			</DropdownMenuContent>
		</DropdownMenu>
	);
}
