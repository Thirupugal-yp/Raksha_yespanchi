import ScopedPricingOverridesView from "@/app/workspace/custom-pricing/overrides/scopedPricingOverridesView";

export default function ScopedPricingOverridesPage() {
	return (
		<div className="no-padding-parent flex h-[calc(100dvh-1rem)] min-w-0 max-w-full min-h-0 w-full flex-col overflow-hidden p-4">
			<ScopedPricingOverridesView />
		</div>
	);
}