import { QueryErrorBanner } from "@/components/queryErrorBanner";
import { Button } from "@/components/ui/button";
import { CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { getErrorMessage } from "@/lib/store";
import { useGetModelsQuery, useGetProviderKeysQuery } from "@/lib/store/apis/providersApi";
import { ModelProvider } from "@/lib/types/config";
import { cn } from "@/lib/utils";
import { Search } from "lucide-react";
import { useMemo, useState } from "react";

interface Props {
	className?: string;
	provider: ModelProvider;
}

export default function ProviderModelsList({ className, provider }: Props) {
	const isKeyless = !!provider.custom_provider_config?.is_key_less;
	const { data: keys = [] } = useGetProviderKeysQuery(provider.name, { skip: isKeyless });
	const hasKeys = isKeyless || keys.length > 0;
	const [query, setQuery] = useState("");

	const {
		data: modelsData,
		isLoading,
		isFetching,
		isError,
		error,
		refetch,
	} = useGetModelsQuery(
		{ provider: provider.name, unfiltered: true, limit: 1000 },
		{ skip: !hasKeys },
	);

	const modelNames = useMemo(() => {
		const names = (modelsData?.models ?? [])
			.map((m) => String(m?.name || "").trim())
			.filter(Boolean);
		return Array.from(new Set(names)).sort((a, b) => a.localeCompare(b));
	}, [modelsData?.models]);

	const filtered = useMemo(() => {
		const q = query.trim().toLowerCase();
		if (!q) return modelNames;
		return modelNames.filter((name) => name.toLowerCase().includes(q));
	}, [modelNames, query]);

	if (!hasKeys) {
		return (
			<div className={cn("mt-4 w-full", className)} data-testid="provider-models-list">
				<CardHeader className="mb-4 px-0">
					<CardTitle>Models</CardTitle>
				</CardHeader>
				<div className="text-muted-foreground rounded-sm border px-4 py-8 text-center text-sm">
					Add an API key to discover and list models for this provider.
				</div>
			</div>
		);
	}

	return (
		<div className={cn("mt-4 w-full", className)} data-testid="provider-models-list">
			<CardHeader className="mb-4 px-0">
				<CardTitle className="flex items-center justify-between gap-4">
					<div className="flex items-center gap-2">
						<span>Models</span>
						{!isLoading && !isError ? (
							<span className="text-muted-foreground text-sm font-normal">
								{modelNames.length.toLocaleString()} discovered
							</span>
						) : null}
					</div>
					{modelNames.length > 8 ? (
						<div className="relative w-56 max-w-full">
							<Search className="text-muted-foreground absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2" />
							<Input
								value={query}
								onChange={(e) => setQuery(e.target.value)}
								placeholder="Filter models…"
								className="h-8 pl-8 text-sm"
								data-testid="provider-models-filter"
							/>
						</div>
					) : null}
				</CardTitle>
			</CardHeader>

			{isError ? (
				<div className="mb-3 flex flex-col gap-2">
					<QueryErrorBanner
						message={getErrorMessage(error) || "Failed to load models for this provider."}
						testId="provider-models-query-error"
					/>
					<Button size="sm" variant="outline" className="w-fit" onClick={() => void refetch()}>
						Retry
					</Button>
				</div>
			) : null}

			{isLoading || (isFetching && modelNames.length === 0) ? (
				<div className="space-y-2 rounded-sm border p-4">
					<Skeleton className="h-4 w-2/3" />
					<Skeleton className="h-4 w-1/2" />
					<Skeleton className="h-4 w-3/4" />
				</div>
			) : modelNames.length === 0 ? (
				<div className="text-muted-foreground rounded-sm border px-4 py-8 text-center text-sm">
					No models discovered yet. Use “Test key & discover models” on a key, then refresh.
				</div>
			) : filtered.length === 0 ? (
				<div className="text-muted-foreground rounded-sm border px-4 py-8 text-center text-sm">
					No models match “{query.trim()}”.
				</div>
			) : (
				<div
					className="max-h-72 overflow-y-auto rounded-sm border"
					data-testid="provider-models-names"
				>
					<ul className="divide-y">
						{filtered.map((name) => (
							<li key={name} className="truncate px-4 py-2 font-mono text-sm" title={name}>
								{name}
							</li>
						))}
					</ul>
				</div>
			)}
		</div>
	);
}
