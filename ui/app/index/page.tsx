import { LandingShell } from "./landingShell";
import { CompareTable } from "./sections/compareTable";
import { FinalCta } from "./sections/finalCta";
import { HeroSection } from "./sections/hero";
import { HowItWorks } from "./sections/howItWorks";
import { LogoStrip } from "./sections/logoStrip";
import { ProductsPreview } from "./sections/productsPreview";
import { ProofStrip } from "./sections/proof";
import { RoiBlock } from "./sections/roiBlock";
import { SecurityBlock } from "./sections/securityBlock";
import { TrustSection } from "./sections/trust";

export default function HomePage() {
	return (
		<LandingShell activeNav="home">
			<HeroSection />
			<ProofStrip />
			<LogoStrip />
			<ProductsPreview />
			<HowItWorks />
			<RoiBlock />
			<CompareTable />
			<SecurityBlock />
			<TrustSection />
			<div className="h-6 bg-[#f3f6fb] sm:h-8" aria-hidden />
			<FinalCta />
		</LandingShell>
	);
}
