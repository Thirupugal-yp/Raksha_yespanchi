import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdownMenu";
import { cn } from "@/lib/utils";
import { ChevronDown, MoreHorizontal } from "lucide-react";

const AVAILABLE_ROLES = [
	{ value: "system", label: "System" },
	{ value: "user", label: "User" },
	{ value: "assistant", label: "Assistant" },
	{ value: "tool", label: "Tool" },
] as const;

/**
 * Render a dropdown that lets the user switch the current message role.
 *
 * @param role - The currently selected role value shown in the trigger
 * @param disabled - If true, disables interaction with the trigger
 * @param onRoleChange - Callback invoked with the newly selected role value
 * @param restrictedRoles - Optional list of role values that should be excluded from the menu
 * @returns A JSX element rendering the role selection dropdown
 */
export default function MessageRoleSwitcher({
	role,
	disabled,
	onRoleChange,
	restrictedRoles,
	compact = false,
}: {
	role: string;
	disabled?: boolean;
	onRoleChange: (role: string) => void;
	restrictedRoles?: (typeof AVAILABLE_ROLES)[number]["value"][];
	compact?: boolean;
}) {
	return (
		<DropdownMenu>
			<DropdownMenuTrigger asChild disabled={disabled}>
				<button
					type="button"
					aria-label={`Change message role (current: ${role})`}
					className={cn(
						"flex items-center gap-1 rounded-md p-1.5 text-xs font-medium uppercase text-muted-foreground",
						!disabled && "hover:bg-muted cursor-pointer",
						compact && "opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100 focus:opacity-100",
					)}
				>
					{compact ? <MoreHorizontal className="size-4" /> : <>{role}<ChevronDown className="size-3 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100" /></>}
				</button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align={compact ? "end" : "start"}>
				{AVAILABLE_ROLES.filter((r) => r.value !== role && (!restrictedRoles || !restrictedRoles.includes(r.value))).map((option) => (
					<DropdownMenuItem key={option.value} onSelect={() => onRoleChange(option.value)}>
						{option.label.toUpperCase()}
					</DropdownMenuItem>
				))}
			</DropdownMenuContent>
		</DropdownMenu>
	);
}
