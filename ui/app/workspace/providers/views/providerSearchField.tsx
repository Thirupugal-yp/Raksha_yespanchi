import { Input } from "@/components/ui/input";
import { Search } from "lucide-react";
import type { KeyboardEvent, Ref } from "react";

export function ProviderSearchField({
	value,
	onChange,
	placeholder = "Search providers...",
	testId,
	inputRef,
	onKeyDown,
}: {
	value: string;
	onChange: (value: string) => void;
	placeholder?: string;
	testId: string;
	inputRef?: Ref<HTMLInputElement>;
	onKeyDown?: (event: KeyboardEvent<HTMLInputElement>) => void;
}) {
	return (
		<div className="relative w-full">
			<Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2" />
			<Input
				ref={inputRef}
				type="search"
				value={value}
				onChange={(event) => onChange(event.target.value)}
				onKeyDown={onKeyDown}
				placeholder={placeholder}
				className="h-8 pl-8 text-xs"
				data-testid={testId}
				aria-label={placeholder}
				autoComplete="off"
			/>
		</div>
	);
}

export function providerMatchesSearch(name: string, label: string, query: string, isCustom = false) {
	const normalized = query.trim().toLowerCase();
	if (!normalized) return true;
	return (
		label.toLowerCase().includes(normalized) ||
		name.toLowerCase().includes(normalized) ||
		(isCustom && normalized.length >= 3 && "custom".includes(normalized))
	);
}
