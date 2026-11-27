import React, { useMemo, useState } from "react";
import { Plus, Trash, Edit, ShieldAlert } from "lucide-react";
import { toast } from "sonner";
import { getErrorMessage } from "@/lib/store";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import {
	useGetGuardrailsConfigQuery,
	useUpdateGuardrailProvidersMutation,
	GuardrailProvider,
} from "@/lib/store/apis/guardrailsApi";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { DataTablePagination } from "@/components/table/dataTablePagination";
import { collectGuardrailIds, nextGuardrailId } from "./utils";

type RegexPatternEntry = {
	pattern: string;
	description?: string;
	flags?: string;
};

function parseProviderPatterns(provider: Partial<GuardrailProvider> | null): RegexPatternEntry[] {
	const raw = provider?.config?.patterns;
	if (!Array.isArray(raw)) return [];
	return raw
		.map((item): RegexPatternEntry | null => {
			if (typeof item === "string") {
				const pattern = item.trim();
				return pattern ? { pattern } : null;
			}
			if (item && typeof item === "object" && "pattern" in item) {
				const obj = item as { pattern?: string; description?: string; flags?: string };
				const pattern = String(obj.pattern || "").trim();
				if (!pattern) return null;
				const rawDesc = typeof obj.description === "string" ? obj.description : "";
				// Ignore legacy self-copied description === pattern so regex.go doesn't discard real descriptions.
				const description = rawDesc && rawDesc !== pattern ? rawDesc : "";
				const flags = typeof obj.flags === "string" ? obj.flags : "";
				return {
					pattern,
					...(description ? { description } : {}),
					...(flags ? { flags } : {}),
				};
			}
			return null;
		})
		.filter((entry): entry is RegexPatternEntry => entry !== null);
}

function validateProviderForm(provider: Partial<GuardrailProvider> | null, patternText: string): string | null {
	if (!provider?.id) return "Provider ID is missing";
	if (!provider.policy_name?.trim()) return "Policy name is required";
	if (!patternText.trim()) return "Add at least one regex pattern";
	return null;
}

export default function GuardrailsProviderView() {
	const { data: config, isLoading, isError, error, refetch } = useGetGuardrailsConfigQuery();
	const [updateProviders] = useUpdateGuardrailProvidersMutation();
	const canMutateProviders = useRbacAny([RbacResource.GuardrailsProviders, RbacResource.GuardrailsConfig], RbacOperation.Update);

	const [isModalOpen, setIsModalOpen] = useState(false);
	const [editingProvider, setEditingProvider] = useState<Partial<GuardrailProvider> | null>(null);
	const [patternText, setPatternText] = useState("");
	const [patternDescription, setPatternDescription] = useState("");
	const [caseInsensitive, setCaseInsensitive] = useState(true);
	const [flagsTouched, setFlagsTouched] = useState(false);
	const [descriptionTouched, setDescriptionTouched] = useState(false);
	const [deletingProvider, setDeletingProvider] = useState<GuardrailProvider | null>(null);
	const [isDeleting, setIsDeleting] = useState(false);
	const [offset, setOffset] = useState(0);
	const [limit, setLimit] = useState(10);

	const providers = config?.guardrail_providers || [];
	const pagedProviders = useMemo(() => providers.slice(offset, offset + limit), [providers, offset, limit]);
	const rules = config?.guardrail_rules || [];

	const formError = useMemo(() => validateProviderForm(editingProvider, patternText), [editingProvider, patternText]);

	if (isLoading) return <div className="p-4">Loading providers...</div>;

	if (isError) {
		return (
			<div className="flex flex-col items-center justify-center gap-3 p-10 text-center">
				<p className="text-destructive text-sm font-medium">Failed to load guardrails providers</p>
				{error ? <p className="text-muted-foreground max-w-md text-xs">{getErrorMessage(error)}</p> : null}
				<Button type="button" variant="outline" size="sm" onClick={() => refetch()} data-testid="guardrails-providers-retry-btn">
					Retry
				</Button>
			</div>
		);
	}

	const handleDeleteProvider = async (providerId: number): Promise<boolean> => {
		if (!config) return false;

		const linkedRule = rules.find((rule) => (rule.provider_config_ids || []).includes(providerId));
		if (linkedRule) {
			toast.error(`Provider is linked to rule "${linkedRule.name}". Remove it from the rule first.`);
			return false;
		}

		const updatedProviders = providers.filter((p) => p.id !== providerId);
		try {
			await updateProviders({ guardrail_providers: updatedProviders }).unwrap();
			toast.success("Provider deleted");
			return true;
		} catch (error) {
			toast.error(getErrorMessage(error));
			return false;
		}
	};

	const handleSaveProvider = async () => {
		if (!config || !editingProvider || !canMutateProviders) return;

		const validationError = validateProviderForm(editingProvider, patternText);
		if (validationError) {
			toast.error(validationError);
			return;
		}

		const existingPatterns = parseProviderPatterns(editingProvider);
		const byPattern = new Map<string, RegexPatternEntry>();
		for (const existing of existingPatterns) {
			if (!byPattern.has(existing.pattern)) {
				byPattern.set(existing.pattern, existing);
			}
		}

		const trimmedDesc = patternDescription.trim();
		const lines = patternText
			.split("\n")
			.map((p) => p.trim())
			.filter((p) => p !== "");
		const patterns = lines.map((pattern, index) => {
			const prev = byPattern.get(pattern) ?? existingPatterns[index];
			const nextFlags = flagsTouched
				? caseInsensitive
					? "i"
					: ""
				: prev && "flags" in prev
					? prev.flags || ""
					: caseInsensitive
						? "i"
						: "";
			const nextDesc = descriptionTouched
				? trimmedDesc
				: prev?.description || trimmedDesc;
			const entry: RegexPatternEntry = { pattern };
			if (nextDesc && nextDesc !== pattern) {
				entry.description = nextDesc;
			}
			if (nextFlags) {
				entry.flags = nextFlags;
			}
			return entry;
		});

		const providerToSave: GuardrailProvider = {
			id: editingProvider.id!,
			provider_name: "regex",
			policy_name: editingProvider.policy_name!.trim(),
			enabled: editingProvider.enabled ?? true,
			config: { ...(editingProvider.config || {}), patterns },
		};

		let updatedProviders = [...providers];
		const existingIndex = updatedProviders.findIndex((p) => p.id === providerToSave.id);

		if (existingIndex >= 0) {
			updatedProviders[existingIndex] = providerToSave;
		} else {
			updatedProviders.push(providerToSave);
		}

		try {
			await updateProviders({ guardrail_providers: updatedProviders }).unwrap();
			toast.success(existingIndex >= 0 ? "Provider updated" : "Provider created");
			setIsModalOpen(false);
			setEditingProvider(null);
		} catch (error) {
			toast.error(getErrorMessage(error));
		}
	};

	const openCreateProvider = () => {
		const nextId = nextGuardrailId(collectGuardrailIds(rules, providers));
		setEditingProvider({
			id: nextId,
			provider_name: "regex",
			policy_name: "",
			enabled: true,
			config: { patterns: [] },
		});
		setPatternText("");
		setPatternDescription("");
		setCaseInsensitive(true);
		setFlagsTouched(false);
		setDescriptionTouched(false);
		setIsModalOpen(true);
	};

	const openEditProvider = (provider: GuardrailProvider) => {
		const existing = parseProviderPatterns(provider);
		setEditingProvider(provider);
		setPatternText(existing.map((item) => item.pattern).join("\n"));
		const descriptions = Array.from(new Set(existing.map((item) => item.description || "").filter(Boolean)));
		setPatternDescription(descriptions.length === 1 ? descriptions[0] : "");
		const hasCaseSensitive = existing.some((item) => (item.flags || "").toLowerCase() !== "i");
		setCaseInsensitive(existing.length === 0 ? true : !hasCaseSensitive);
		setFlagsTouched(false);
		setDescriptionTouched(false);
		setIsModalOpen(true);
	};

	const isEditingExisting = editingProvider?.id != null && providers.some((provider) => provider.id === editingProvider.id);

	return (
		<div className="flex h-full flex-col gap-6 p-6">
			<div className="flex items-center justify-between">
				<div>
					<h1 className="text-2xl font-bold tracking-tight">Rule Providers</h1>
					<p className="text-muted-foreground mt-1 text-sm">
						Create regex scanner providers and attach them under{" "}
						<a href="/workspace/guardrails/configuration" className="text-primary underline underline-offset-2">
							Rules
						</a>
						.
					</p>
				</div>
				{canMutateProviders && (
					<Button onClick={openCreateProvider} data-testid="guardrails-create-provider-button">
						<Plus className="mr-2 h-4 w-4" />
						Create Provider
					</Button>
				)}
			</div>

			<div className="bg-card rounded-md border">
				<Table>
					<TableHeader>
						<TableRow>
							<TableHead>Provider ID</TableHead>
							<TableHead>Type</TableHead>
							<TableHead>Policy Name</TableHead>
							<TableHead className="text-right">Actions</TableHead>
						</TableRow>
					</TableHeader>
					<TableBody>
						{providers.length === 0 ? (
							<TableRow>
								<TableCell colSpan={4} className="text-muted-foreground h-32 text-center">
									<div className="flex flex-col items-center justify-center">
										<ShieldAlert className="text-muted-foreground/50 mb-2 h-8 w-8" />
										<p>No rule providers configured yet.</p>
									</div>
								</TableCell>
							</TableRow>
						) : (
							pagedProviders.map((provider) => (
								<TableRow key={provider.id}>
									<TableCell className="font-mono text-sm font-medium">{provider.id}</TableCell>
									<TableCell className="capitalize">{provider.provider_name}</TableCell>
									<TableCell>{provider.policy_name}</TableCell>
									<TableCell className="text-right">
										{canMutateProviders ? (
											<>
												<Button
													variant="ghost"
													size="icon"
													onClick={() => openEditProvider(provider)}
												>
													<Edit className="h-4 w-4" />
												</Button>
												<Button
													variant="ghost"
													size="icon"
													onClick={() => setDeletingProvider(provider)}
													title="Delete Provider"
												>
													<Trash className="text-destructive h-4 w-4" />
												</Button>
											</>
										) : (
											<span className="text-muted-foreground text-xs">Read-only</span>
										)}
									</TableCell>
								</TableRow>
							))
						)}
					</TableBody>
				</Table>
				<DataTablePagination
					offset={offset}
					limit={limit}
					totalCount={providers.length}
					onOffsetChange={setOffset}
					onLimitChange={(newLimit) => {
						setLimit(newLimit);
						setOffset(0);
					}}
					itemLabel="providers"
					perPageLabel="Providers per page"
					dataTestId="guardrails-providers-pagination"
				/>
			</div>

			<Dialog open={isModalOpen} onOpenChange={setIsModalOpen}>
				<DialogContent className="sm:max-w-[500px]">
					<DialogHeader>
						<DialogTitle>{isEditingExisting ? "Edit Provider" : "Create Provider"}</DialogTitle>
					</DialogHeader>
					<div className="grid gap-4 py-4">
						<div className="grid gap-2">
							<Label htmlFor="id">Provider ID</Label>
							<Input id="id" value={editingProvider?.id ?? ""} disabled className="font-mono" />
							<p className="text-muted-foreground text-xs">Auto-generated ID used when linking providers to rules.</p>
						</div>
						<div className="grid gap-2">
							<Label htmlFor="policy_name">Policy Name</Label>
							<Input
								id="policy_name"
								value={editingProvider?.policy_name || ""}
								onChange={(e) => setEditingProvider({ ...editingProvider, policy_name: e.target.value })}
								placeholder="e.g. PAN Regex Matcher"
								data-testid="guardrails-provider-policy-name-input"
							/>
						</div>
						<div className="grid gap-2">
							<Label htmlFor="provider_name">Type</Label>
							<Select value="regex" disabled>
								<SelectTrigger id="provider_name">
									<SelectValue />
								</SelectTrigger>
								<SelectContent>
									<SelectItem value="regex">Regex matcher</SelectItem>
								</SelectContent>
							</Select>
						</div>
						<div className="grid gap-2">
							<Label htmlFor="patterns">Regex Patterns (One per line)</Label>
							<Textarea
								id="patterns"
								value={patternText}
								onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) => setPatternText(e.target.value)}
								placeholder="[A-Z]{5}[0-9]{4}[A-Z]"
								className="font-mono text-sm"
								rows={4}
								data-testid="guardrails-provider-patterns-input"
							/>
						</div>
						<div className="grid gap-2">
							<Label htmlFor="pattern_description">Violation Reason (Optional)</Label>
							<Input
								id="pattern_description"
								value={patternDescription}
								onChange={(e) => {
									setPatternDescription(e.target.value);
									setDescriptionTouched(true);
								}}
								placeholder="e.g. PAN Card Number (leave blank for default)"
								data-testid="guardrails-provider-description-input"
							/>
						</div>
						<div className="flex items-center justify-between rounded-md border px-3 py-2">
							<div>
								<Label htmlFor="case-insensitive-switch" className="text-sm font-medium">
									Case-insensitive matching (<code>i</code>)
								</Label>
								<p className="text-muted-foreground text-xs">Disable for exact case-sensitive regex patterns.</p>
							</div>
							<Switch
								id="case-insensitive-switch"
								checked={caseInsensitive}
								onCheckedChange={(checked) => {
									setCaseInsensitive(checked);
									setFlagsTouched(true);
								}}
								data-testid="guardrails-provider-case-insensitive-switch"
							/>
						</div>
						{formError ? <p className="text-destructive text-xs">{formError}</p> : null}
					</div>
					<DialogFooter>
						<Button variant="outline" onClick={() => setIsModalOpen(false)}>
							Cancel
						</Button>
						<Button
							onClick={() => void handleSaveProvider()}
							disabled={!!formError || !canMutateProviders}
							data-testid="guardrails-provider-save-button"
						>
							Save Provider
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>

			<Dialog open={!!deletingProvider} onOpenChange={(open) => { if (!open && !isDeleting) setDeletingProvider(null); }}>
				<DialogContent className="sm:max-w-md">
					<DialogHeader>
						<DialogTitle>Delete Guardrail Provider</DialogTitle>
						<DialogDescription>
							Are you sure you want to delete <span className="font-semibold text-foreground">{deletingProvider?.provider_name} ({deletingProvider?.policy_name})</span>? This action cannot be undone.
						</DialogDescription>
					</DialogHeader>
					<DialogFooter className="gap-2 sm:gap-0">
						<Button variant="outline" disabled={isDeleting} onClick={() => setDeletingProvider(null)}>
							Cancel
						</Button>
						<Button
							variant="destructive"
							disabled={isDeleting || !canMutateProviders}
							onClick={async () => {
								if (!deletingProvider) return;
								setIsDeleting(true);
								try {
									const ok = await handleDeleteProvider(deletingProvider.id);
									if (ok) {
										setDeletingProvider(null);
									}
								} finally {
									setIsDeleting(false);
								}
							}}
						>
							{isDeleting ? "Deleting..." : "Delete"}
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>
		</div>
	);
}
