import { Button } from "@/components/ui/button";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuLabel,
	DropdownMenuRadioGroup,
	DropdownMenuRadioItem,
	DropdownMenuTrigger,
} from "@/components/ui/dropdownMenu";
import { ChevronDown } from "lucide-react";
import { temperaturePresets, type TemperaturePreset } from "../utils/temperaturePresets";

export function TemperatureSelector({
	value,
	onChange,
	disabled,
	unsupported,
}: {
	value: TemperaturePreset;
	onChange: (value: TemperaturePreset) => void;
	disabled?: boolean;
	unsupported?: boolean;
}) {
	const label = (preset: TemperaturePreset) => preset[0].toUpperCase() + preset.slice(1);
	return (
		<DropdownMenu>
			<DropdownMenuTrigger asChild>
				<Button
					variant="ghost"
					size="sm"
					className="text-muted-foreground h-8 shrink-0 gap-1 rounded-full px-2 text-xs"
					aria-label={`Temperature: ${label(value)}`}
					title={unsupported ? "This model does not support temperature" : "Choose response temperature"}
					disabled={disabled || unsupported}
					data-testid="temperature-selector"
				>
					<span>{label(value)}</span>
					<ChevronDown className="size-3.5" />
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align="end" side="top">
				<DropdownMenuLabel>Temperature</DropdownMenuLabel>
				<DropdownMenuRadioGroup value={value} onValueChange={(next) => {
					if (temperaturePresets.some((preset) => preset === next)) onChange(next as TemperaturePreset);
				}}>
					{temperaturePresets.map((preset) => (
						<DropdownMenuRadioItem key={preset} value={preset}>{label(preset)}</DropdownMenuRadioItem>
					))}
				</DropdownMenuRadioGroup>
			</DropdownMenuContent>
		</DropdownMenu>
	);
}
