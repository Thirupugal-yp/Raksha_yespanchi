/** Providers whose API key connected successfully (green tick on Model Providers). */
export function providerNamesWithSuccessfulKeys(
	providers: { name: string }[],
	keys: { provider?: string; status?: string }[],
): string[] {
	const connected = new Set(
		keys
			.filter((key) => (key.status || "").trim().toLowerCase() === "success")
			.map((key) => (key.provider || "").trim().toLowerCase())
			.filter(Boolean),
	);
	return providers.map((provider) => provider.name).filter((name) => connected.has(name.trim().toLowerCase()));
}
