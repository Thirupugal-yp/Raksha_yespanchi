import { LandingShell } from "./landingShell";
import { FinalCta } from "./sections/finalCta";
import { HeroSection } from "./sections/hero";
import { HowItWorks } from "./sections/howItWorks";
import { ProductsPreview } from "./sections/productsPreview";
import { ProofStrip } from "./sections/proof";
import { TrustSection } from "./sections/trust";

export default function HomePage() {
	return (
		<LandingShell activeNav="home">
			<HeroSection />
			<ProofStrip />
			<ProductsPreview />
			<HowItWorks />
			<TrustSection />
			<div className="h-6 bg-[#f3f6fb] sm:h-8" aria-hidden />
			<FinalCta />
		</LandingShell>
	);
}
