import { LandingShell } from "./landingShell";
import { CompareTable } from "./sections/compareTable";
import { FinalCta } from "./sections/finalCta";
import { HeroSection } from "./sections/hero";
import { HowItWorks } from "./sections/howItWorks";
import { ProductsPreview } from "./sections/productsPreview";
import { RoiBlock } from "./sections/roiBlock";
import { SecurityBlock } from "./sections/securityBlock";

export default function HomePage() {
	return (
		<LandingShell activeNav="home">
			<HeroSection />
			<ProductsPreview />
			<HowItWorks />
			<RoiBlock />
			<CompareTable />
			<SecurityBlock />
			<FinalCta />
		</LandingShell>
	);
}
