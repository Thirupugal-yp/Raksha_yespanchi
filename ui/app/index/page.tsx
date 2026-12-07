import { LandingShell } from "./landingShell";
import { FeaturesGrid } from "./sections/featuresGrid";
import { FinalCta } from "./sections/finalCta";
import { HeroSection } from "./sections/hero";
import { HowItWorks } from "./sections/howItWorks";
import { ProductsPreview } from "./sections/productsPreview";

export default function HomePage() {
	return (
		<LandingShell activeNav="home">
			<HeroSection />
			<FeaturesGrid />
			<HowItWorks />
			<ProductsPreview />
			<FinalCta />
		</LandingShell>
	);
}
