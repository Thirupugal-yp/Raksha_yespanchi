import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PRODUCT_NAME } from "@/lib/constants/config";
import { getExampleBaseUrl } from "@/lib/utils/port";
import { Copy, Download, Laptop, MonitorSmartphone } from "lucide-react";
import { useMemo } from "react";

interface Vendor {
	id: string;
	name: string;
	platforms: string;
	mac: string[];
	windows?: string[];
}

const SILENT_FLAGS = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART";

const VENDORS: Vendor[] = [
	{
		id: "jamf",
		name: "Jamf Pro",
		platforms: "macOS",
		mac: [
			"Upload the macOS package (see Packages above) to Settings → Computer management → Packages. If the zip contains only Install_YP_Raksha.command, run it from a policy script instead of a package.",
			"Create a policy: Packages → add it, Execution frequency = Once per computer, Trigger = Enrollment complete or Recurring check-in.",
			"Scope the policy to the Smart Computer Group of laptops that must be protected.",
			"Approve the privacy permissions with a Privacy Preferences Policy Control (PPPC) configuration profile, otherwise users get a prompt.",
		],
	},
	{
		id: "intune",
		name: "Microsoft Intune",
		platforms: "Windows + macOS",
		windows: [
			`Wrap YP_Raksha_Setup.exe as a Win32 app (IntuneWinAppUtil.exe), install command: YP_Raksha_Setup.exe ${SILENT_FLAGS}.`,
			"Detection rule: a file or folder that exists after the installer has run (check the install location on a test device).",
			"Assign as Required to the device group.",
		],
		mac: [
			"Apps → macOS → add a Line-of-business app (.pkg), or a shell script that runs the installer.",
			"Assign as Required to the device group.",
			"Push the privacy permissions with a custom configuration profile.",
		],
	},
	{
		id: "kandji",
		name: "Kandji",
		platforms: "macOS",
		mac: [
			"Library → Add new → Custom App (.pkg) with the macOS package, install type = Install once (or Continuously enforce).",
			"Assign it to the Blueprint that your company laptops use.",
			"Add the privacy permissions through a Privacy Preferences library item.",
		],
	},
	{
		id: "mosyle",
		name: "Mosyle",
		platforms: "macOS",
		mac: [
			"Management → Apps & Books → Add a Custom Package (.pkg) or run it as a script profile.",
			"Assign it to the device group or profile of the laptops to protect.",
			"Add the privacy permissions with a Custom Command / Profile.",
		],
	},
];

function Steps({ title, icon, steps }: { title: string; icon: React.ReactNode; steps: string[] }) {
	return (
		<div className="space-y-1.5">
			<div className="flex items-center gap-2 text-xs font-medium">
				{icon}
				{title}
			</div>
			<ol className="text-muted-foreground list-decimal space-y-1 pl-5 text-xs">
				{steps.map((s) => (
					<li key={s}>{s}</li>
				))}
			</ol>
		</div>
	);
}

/**
 * Device Management (MDM). Pushing the protection agent to laptops with the company's MDM is the
 * supported route today; reading devices and users back from the MDM is planned and says so.
 */
export function MdmTab() {
	const origin = useMemo(() => getExampleBaseUrl() || (typeof window !== "undefined" ? window.location.origin : ""), []);
	const links = [
		{ label: "macOS package (.zip)", href: `${origin}/api/browser-ai/setup/download-mac.zip` },
		{ label: "Windows package (.zip)", href: `${origin}/api/browser-ai/setup/download-windows.zip` },
		{ label: "Browser extension (.zip)", href: `${origin}/api/browser-ai/setup/download-extension.zip` },
	];

	return (
		<div className="space-y-6">
			<Card>
				<CardHeader>
					<CardTitle className="flex items-center gap-2 text-base">
						<MonitorSmartphone className="h-5 w-5 text-teal-400" />
						Device Management (MDM)
					</CardTitle>
					<CardDescription>
						Use your company MDM to put the {PRODUCT_NAME} protection agent on every laptop without anyone installing it by hand.
					</CardDescription>
				</CardHeader>
				<CardContent className="text-muted-foreground space-y-3 text-sm">
					<p>
						Today the MDM is the <strong>delivery channel</strong>: it installs the agent. Users and teams still come from SCIM or Active
						Directory. Reading devices and users back from the MDM (API sync) is planned for a later release and is not active yet.
					</p>
					<div className="space-y-2">
						<p className="text-foreground text-xs font-medium">Packages (sign in as an administrator to download)</p>
						<div className="flex flex-wrap gap-2">
							{links.map((l) => (
								<Button key={l.href} asChild variant="outline" size="sm">
									<a href={l.href} download>
										<Download className="h-4 w-4" />
										{l.label}
									</a>
								</Button>
							))}
						</div>
						<p className="text-[11px]">
							Upload the downloaded package to your MDM. Browser AI → Setup lists every file in the package and how it is used.
						</p>
					</div>
					<div className="rounded-md border p-3 text-xs">
						<p className="text-foreground font-medium">Silent install on Windows</p>
						<div className="mt-1 flex items-center justify-between gap-2">
							<code className="font-mono">YP_Raksha_Setup.exe {SILENT_FLAGS}</code>
							<Button
								type="button"
								size="icon"
								variant="ghost"
								aria-label="Copy command"
								onClick={() => void navigator.clipboard?.writeText(`YP_Raksha_Setup.exe ${SILENT_FLAGS}`)}
							>
								<Copy className="h-4 w-4" />
							</Button>
						</div>
					</div>
				</CardContent>
			</Card>

			{VENDORS.map((vendor) => (
				<Card key={vendor.id} data-testid={`mdm-card-${vendor.id}`}>
					<CardHeader>
						<div className="flex flex-wrap items-center justify-between gap-2">
							<CardTitle className="text-base">{vendor.name}</CardTitle>
							<div className="flex items-center gap-2">
								<Badge variant="secondary">Deployment guide</Badge>
								<Badge variant="outline" className="text-muted-foreground">
									API sync: coming soon
								</Badge>
							</div>
						</div>
						<CardDescription>{vendor.platforms}</CardDescription>
					</CardHeader>
					<CardContent className="space-y-4">
						<Steps title="macOS" icon={<Laptop className="h-4 w-4" />} steps={vendor.mac} />
						{vendor.windows && <Steps title="Windows" icon={<MonitorSmartphone className="h-4 w-4" />} steps={vendor.windows} />}
					</CardContent>
				</Card>
			))}

			<p className="text-muted-foreground text-xs">
				Menu names change between MDM versions. Check your MDM vendor documentation for the exact screens. Pilot on a few devices before
				scoping everyone.
			</p>
		</div>
	);
}
