import { QueryErrorBanner } from "@/components/queryErrorBanner";
import React, { useMemo, useState } from "react";
import { Plus, Trash, Edit, ShieldAlert, Key, FileText } from "lucide-react";
import { toast } from "sonner";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { MultiItemScrollPopover } from "@/components/ui/multiItemScrollPopover";
import {
	useGetGuardrailsConfigQuery,
	useUpdateGuardrailRulesMutation,
	GuardrailRule,
} from "@/lib/store/apis/guardrailsApi";
import { getErrorMessage, useGetVirtualKeysQuery } from "@/lib/store";
import { useGetPromptsQuery } from "@/lib/store/apis/promptsApi";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { MultiSelect } from "@/components/ui/multiSelect";
import { DataTablePagination } from "@/components/table/dataTablePagination";
import {
	buildCelFromPromptSelection,
	collectGuardrailIds,
	formatLinkedProviders,
	formatRuleConnectionPreview,
	formatRuleTriggerSummary,
	GuardrailPromptScope,
	nextGuardrailId,
	parseCelPromptSelection,
	providerLabel,
} from "./utils";

function validateRuleForm(
	rule: Partial<GuardrailRule> | null,
	promptScope: GuardrailPromptScope,
	selectedPromptIds: string[],
): string | null {
	if (!rule?.name?.trim()) {
		return "Rule name is required";
	}
	if ((rule.provider_config_ids || []).length === 0) {
		return "Select at least one guardrail provider";
	}
	if (promptScope === "prompts" && selectedPromptIds.length === 0) {
		return "Select at least one prompt from the repository";
	}
	if (promptScope === "custom" && !rule.cel_expression?.trim()) {
		return "CEL expression is required for custom rules";
	}
	return null;
}

export default function GuardrailsConfigurationView() {
	const { data: config, isLoading, isError, error, refetch } = useGetGuardrailsConfigQuery();
	const { data: promptsData, isError: promptsFailed, error: promptsError } = useGetPromptsQuery();
	const { data: virtualKeysData, isError: vkFailed, error: vkError } = useGetVirtualKeysQuery();
	const canMutateRules = useRbacAny([RbacResource.GuardrailRules, RbacResource.GuardrailsConfig], RbacOperation.Update);
	const helperQueryFailed = promptsFailed || vkFailed;
	const helperQueryError = promptsError || vkError;
	const [updateRules] = useUpdateGuardrailRulesMutation();

	const [isModalOpen, setIsModalOpen] = useState(false);
	const [editingRule, setEditingRule] = useState<Partial<GuardrailRule> | null>(null);
	const [deletingRule, setDeletingRule] = useState<GuardrailRule | null>(null);
	const [isDeleting, setIsDeleting] = useState(false);
	const [promptScope, setPromptScope] = useState<GuardrailPromptScope>("all");
	const [selectedPromptIds, setSelectedPromptIds] = useState<string[]>([]);
	const [offset, setOffset] = useState(0);
	const [limit, setLimit] = useState(10);

	const rules = config?.guardrail_rules || [];
	const pagedRules = useMemo(() => rules.slice(offset, offset + limit), [rules, offset, limit]);
	const providers = config?.guardrail_providers || [];
	const isEnabled = rules.length > 0 && rules.some((r) => r.enabled);

	const promptNameById = useMemo(() => {
		const map = new Map<string, string>();
		for (const prompt of promptsData?.prompts || []) {
			map.set(prompt.id, prompt.name);
		}
		return map;
	}, [promptsData?.prompts]);

	const virtualKeyNameById = useMemo(() => {
		const map = new Map<string, string>();
		for (const vk of virtualKeysData?.virtual_keys || []) {
			map.set(vk.id, vk.name || vk.id);
		}
		return map;
	}, [virtualKeysData?.virtual_keys]);

	const promptOptions = useMemo(
		() =>
			(promptsData?.prompts || []).map((prompt) => ({
				label: prompt.name,
				value: prompt.id,
			})),
		[promptsData?.prompts],
	);

	const virtualKeyOptions = useMemo(
		() =>
			(virtualKeysData?.virtual_keys || []).map((vk) => ({
				label: vk.name ? `${vk.name} (${vk.id.slice(0, 8)}...)` : vk.id,
				value: vk.id,
			})),
		[virtualKeysData?.virtual_keys],
	);

	const providerOptions = useMemo(
		() =>
			providers.map((provider) => ({
				label: providerLabel(provider),
				value: String(provider.id),
			})),
		[providers],
	);

	const selectedProviderIds = (editingRule?.provider_config_ids || []).map(String);
	const formError = useMemo(
		() => validateRuleForm(editingRule, promptScope, selectedPromptIds),
		[editingRule, promptScope, selectedPromptIds],
	);

	if (isLoading) return <div className="p-4">Loading guardrails configuration...</div>;

	if (isError) {
		return (
			<div className="flex flex-col items-center justify-center gap-3 p-10 text-center">
				<p className="text-destructive text-sm font-medium">Failed to load guardrails rules</p>
				{error ? <p className="text-muted-foreground max-w-md text-xs">{getErrorMessage(error)}</p> : null}
				<Button type="button" variant="outline" size="sm" onClick={() => refetch()} data-testid="guardrails-rules-retry-btn">
					Retry
				</Button>
			</div>
		);
	}

	const handleToggleGuardrails = async (checked: boolean) => {
		if (!config || !canMutateRules) return;
		const updatedRules = rules.map((r) => ({ ...r, enabled: checked }));
		try {
			await updateRules({ guardrail_rules: updatedRules }).unwrap();
			toast.success(checked ? "All rules enabled" : "All rules disabled");
		} catch (error) {
			toast.error(getErrorMessage(error));
		}
	};

	const handleDeleteRule = async (ruleId: number): Promise<boolean> => {
		if (!config || !canMutateRules) return false;
		const updatedRules = rules.filter((r) => r.id !== ruleId);
		try {
			await updateRules({ guardrail_rules: updatedRules }).unwrap();
			toast.success("Rule deleted");
			return true;
		} catch (error) {
			toast.error(getErrorMessage(error));
			return false;
		}
	};

	const handleSaveRule = async () => {
		if (!config || !editingRule || !canMutateRules) return;

		const validationError = validateRuleForm(editingRule, promptScope, selectedPromptIds);
		if (validationError) {
			toast.error(validationError);
			return;
		}

		const celExpression =
			promptScope === "custom"
				? (editingRule.cel_expression || "").trim()
				: buildCelFromPromptSelection(promptScope, selectedPromptIds);

		const ruleToSave: GuardrailRule = {
			...(editingRule as GuardrailRule),
			name: editingRule.name!.trim(),
			description: editingRule.description?.trim() || "",
			cel_expression: celExpression,
			provider_config_ids: editingRule.provider_config_ids || [],
			virtual_key_ids: editingRule.virtual_key_ids || [],
			apply_to: editingRule.apply_to || "input",
			enabled: editingRule.enabled ?? true,
		};

		let updatedRules = [...rules];
		if (editingRule.id) {
			updatedRules = updatedRules.map((r) => (r.id === editingRule.id ? ruleToSave : r));
		} else {
			updatedRules.push({
				...ruleToSave,
				id: nextGuardrailId(collectGuardrailIds(rules, providers)),
			});
		}

		try {
			await updateRules({ guardrail_rules: updatedRules }).unwrap();
			toast.success(editingRule.id ? "Rule updated" : "Rule created");
			setIsModalOpen(false);
			setEditingRule(null);
		} catch (error) {
			toast.error(getErrorMessage(error));
		}
	};

	const openCreateRule = () => {
		setEditingRule({
			apply_to: "input",
			provider_config_ids: [],
			virtual_key_ids: [],
			enabled: true,
			cel_expression: "true",
		});
		setPromptScope("all");
		setSelectedPromptIds([]);
		setIsModalOpen(true);
	};

	const openEditRule = (rule: GuardrailRule) => {
		const parsed = parseCelPromptSelection(rule.cel_expression || "");
		setEditingRule(rule);
		setPromptScope(parsed.scope === "custom" ? "custom" : parsed.scope);
		setSelectedPromptIds(parsed.promptIds);
		setIsModalOpen(true);
	};

	return (
		<div className="flex h-full flex-col gap-6 p-6">
			<div className="flex items-center justify-between">
				<div>
					<h1 className="text-2xl font-bold tracking-tight">Guardrails Rules</h1>
					<p className="text-muted-foreground mt-1 text-sm">
						Configure CEL-based rules to scan and enforce input and output guardrails on LLM traffic.
					</p>
				</div>
				<div className="flex items-center gap-4">
					<div className="flex items-center gap-2">
						<Switch
							id="guardrails-enabled"
							checked={isEnabled}
							disabled={!canMutateRules}
							onCheckedChange={handleToggleGuardrails}
						/>
						<Label htmlFor="guardrails-enabled" className="font-medium">
							Enable all rules
						</Label>
					</div>
					{canMutateRules && (
						<Button onClick={openCreateRule} data-testid="guardrails-create-rule-button">
							<Plus className="mr-2 h-4 w-4" />
							Create Rule
						</Button>
					)}
				</div>
			</div>

			{helperQueryFailed ? (
				<QueryErrorBanner
					testId="guardrails-helper-query-error"
					message={getErrorMessage(helperQueryError) || "Failed to load prompts or virtual keys for rule forms."}
				/>
			) : null}

			<div className="bg-card rounded-md border">
				<Table>
					<TableHeader>
						<TableRow>
							<TableHead className="w-[70px]">On</TableHead>
							<TableHead>Rule Name</TableHead>
							<TableHead>Description</TableHead>
							<TableHead>Apply To</TableHead>
							<TableHead>Providers</TableHead>
							<TableHead>Virtual Keys</TableHead>
							<TableHead>Applies When</TableHead>
							<TableHead className="text-right">Actions</TableHead>
						</TableRow>
					</TableHeader>
					<TableBody>
						{rules.length === 0 ? (
							<TableRow>
								<TableCell colSpan={8} className="text-muted-foreground h-32 text-center">
									<div className="flex flex-col items-center justify-center">
										<ShieldAlert className="text-muted-foreground/50 mb-2 h-8 w-8" />
										<p>No guardrail rules configured yet.</p>
									</div>
								</TableCell>
							</TableRow>
						) : (
							pagedRules.map((rule) => (
								<TableRow key={rule.id}>
									<TableCell>
										<Switch
											checked={rule.enabled}
											disabled={!canMutateRules}
											aria-label={`Toggle rule ${rule.name}`}
											data-testid={`guardrails-rule-enabled-${rule.id}`}
											onCheckedChange={(checked) => {
												void (async () => {
													if (!config) return;
													const updatedRules = rules.map((r) => (r.id === rule.id ? { ...r, enabled: checked } : r));
													try {
														await updateRules({ guardrail_rules: updatedRules }).unwrap();
														toast.success(checked ? "Rule enabled" : "Rule disabled");
													} catch (err) {
														toast.error(getErrorMessage(err));
													}
												})();
											}}
										/>
									</TableCell>
									<TableCell className="font-medium">{rule.name}</TableCell>
									<TableCell>{rule.description}</TableCell>
									<TableCell className="capitalize">{rule.apply_to}</TableCell>
									<TableCell>
										{(() => {
											const linkedProviders = (rule.provider_config_ids || [])
												.map((id) => providers.find((p) => p.id === id))
												.filter((p): p is (typeof providers)[number] => p != null)
												.map((p) => ({
													id: p.id,
													label: p.policy_name,
												}));
											return (
												<MultiItemScrollPopover
													items={linkedProviders}
													pluralLabel="Providers"
													emptyText="None"
													popoverTitle="Configured Providers"
													icon={<ShieldAlert className="h-3 w-3 text-muted-foreground shrink-0" />}
												/>
											);
										})()}
									</TableCell>
									<TableCell className="max-w-[200px]">
										{(() => {
											const linkedVks = (rule.virtual_key_ids || []).map((vkId) => ({
												id: vkId,
												label: virtualKeyNameById.get(vkId) || vkId,
											}));
											return (
												<MultiItemScrollPopover
													items={linkedVks}
													pluralLabel="Virtual Keys"
													emptyText="All Keys"
													popoverTitle="Associated Virtual Keys"
													icon={<Key className="h-3 w-3 text-muted-foreground shrink-0" />}
												/>
											);
										})()}
									</TableCell>
									<TableCell className="max-w-[280px]">
										{(() => {
											const parsed = parseCelPromptSelection(rule.cel_expression || "");
											if (parsed.scope === "all") {
												return <span className="text-xs">All requests</span>;
											}
											if (parsed.scope === "prompts") {
												const linkedPrompts = parsed.promptIds.map((id) => ({
													id,
													label: promptNameById.get(id) || id,
												}));
												return (
													<MultiItemScrollPopover
														items={linkedPrompts}
														pluralLabel="Prompts"
														emptyText="Selected prompts"
														popoverTitle="Linked Prompts"
														icon={<FileText className="h-3 w-3 text-muted-foreground shrink-0" />}
													/>
												);
											}
											return (
												<span className="max-w-[260px] truncate text-xs font-mono block" title={rule.cel_expression}>
													{rule.cel_expression || "Custom expression"}
												</span>
											);
										})()}
									</TableCell>
									<TableCell className="text-right">
										{canMutateRules ? (
											<>
												<Button
													variant="ghost"
													size="icon"
													onClick={() => openEditRule(rule)}
												>
													<Edit className="h-4 w-4" />
												</Button>
												<Button
													variant="ghost"
													size="icon"
													onClick={() => setDeletingRule(rule)}
													title="Delete Rule"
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
					totalCount={rules.length}
					onOffsetChange={setOffset}
					onLimitChange={(newLimit) => {
						setLimit(newLimit);
						setOffset(0);
					}}
					itemLabel="rules"
					perPageLabel="Rules per page"
					dataTestId="guardrails-rules-pagination"
				/>
			</div>

			<Dialog open={isModalOpen} onOpenChange={setIsModalOpen}>
				<DialogContent className="sm:max-w-[560px]">
					<DialogHeader>
						<DialogTitle>{editingRule?.id ? "Edit Rule" : "Create Rule"}</DialogTitle>
					</DialogHeader>
					<div className="grid gap-4 py-4">
						<div className="grid gap-2">
							<Label htmlFor="name">Rule Name</Label>
							<Input
								id="name"
								value={editingRule?.name || ""}
								onChange={(e) => setEditingRule({ ...editingRule, name: e.target.value })}
								placeholder="e.g. Block PII"
								data-testid="guardrails-rule-name-input"
							/>
						</div>
						<div className="grid gap-2">
							<Label htmlFor="description">Description</Label>
							<Input
								id="description"
								value={editingRule?.description || ""}
								onChange={(e) => setEditingRule({ ...editingRule, description: e.target.value })}
								placeholder="e.g. Blocks sensitive information"
							/>
						</div>
						<div className="grid gap-2">
							<Label htmlFor="apply_to">Apply To</Label>
							<Select
								value={editingRule?.apply_to || "input"}
								onValueChange={(val: "input" | "output" | "both") => setEditingRule({ ...editingRule, apply_to: val })}
							>
								<SelectTrigger data-testid="guardrails-rule-apply-to-select">
									<SelectValue placeholder="Select target phase" />
								</SelectTrigger>
								<SelectContent>
									<SelectItem value="input">Input (Prompt)</SelectItem>
									<SelectItem value="output">Output (Response)</SelectItem>
									<SelectItem value="both">Both</SelectItem>
								</SelectContent>
							</Select>
						</div>
						<div className="grid gap-2">
							<Label>Providers</Label>
							{providerOptions.length === 0 ? (
								<p className="text-muted-foreground text-sm">Create a guardrail provider before adding rules.</p>
							) : (
								<MultiSelect
									options={providerOptions}
									defaultValue={selectedProviderIds}
									resetOnDefaultValueChange
									onValueChange={(values) =>
										setEditingRule({
											...editingRule,
											provider_config_ids: values.map((value) => Number.parseInt(value, 10)).filter(Number.isFinite),
										})
									}
									placeholder="Select providers to run when this rule matches"
									emptyIndicator="No guardrail providers configured."
									maxCount={2}
									className="border-input text-foreground hover:bg-accent hover:text-accent-foreground h-9 rounded-sm bg-transparent font-normal"
									popoverClassName="w-[var(--radix-popover-trigger-width)]"
									data-testid="guardrails-rule-providers-select"
								/>
							)}
							<p className="text-muted-foreground text-xs">
								Selected providers scan the prompt or response when the rule condition matches.
							</p>
						</div>
						<div className="grid gap-2">
							<div className="flex items-center justify-between">
								<Label>Virtual Keys (Optional)</Label>
								<span className="text-muted-foreground text-xs">
									{(editingRule?.virtual_key_ids || []).length === 0
										? "Applies to all keys"
										: `${editingRule?.virtual_key_ids?.length} key(s) linked`}
								</span>
							</div>
							{virtualKeyOptions.length === 0 ? (
								<p className="text-muted-foreground text-sm">No virtual keys available. Rules will apply to all requests.</p>
							) : (
								<MultiSelect
									options={virtualKeyOptions}
									defaultValue={editingRule?.virtual_key_ids || []}
									resetOnDefaultValueChange
									onValueChange={(values) =>
										setEditingRule({
											...editingRule,
											virtual_key_ids: values,
										})
									}
									placeholder="Select Virtual Keys (leave empty to apply to all keys)"
									emptyIndicator="No virtual keys found."
									maxCount={2}
									className="border-input text-foreground hover:bg-accent hover:text-accent-foreground h-9 rounded-sm bg-transparent font-normal"
									popoverClassName="w-[var(--radix-popover-trigger-width)]"
									data-testid="guardrails-rule-virtual-keys-select"
								/>
							)}
							<p className="text-muted-foreground text-xs">
								Optionally bind this rule to specific Virtual Key(s). When requests use these keys, this rule will watch and enforce guardrails. If unselected, it applies across all keys.
							</p>
						</div>
						<div className="grid gap-2">
							<Label htmlFor="prompt_scope">Apply When</Label>
							<Select
								value={promptScope}
								onValueChange={(value: GuardrailPromptScope) => {
									setPromptScope(value);
									if (value === "all") {
										setSelectedPromptIds([]);
									}
								}}
							>
								<SelectTrigger data-testid="guardrails-rule-prompt-scope-select">
									<SelectValue placeholder="Choose when this rule runs" />
								</SelectTrigger>
								<SelectContent>
									<SelectItem value="all">All requests</SelectItem>
									<SelectItem value="prompts">Selected prompts from repository</SelectItem>
									<SelectItem value="custom">Custom CEL expression (advanced)</SelectItem>
								</SelectContent>
							</Select>
						</div>
						{promptScope === "prompts" && (
							<div className="grid gap-2">
								<Label>Prompts</Label>
								{promptOptions.length === 0 ? (
									<p className="text-muted-foreground text-sm">No prompts found in the repository. Create prompts first.</p>
								) : (
									<MultiSelect
										options={promptOptions}
										defaultValue={selectedPromptIds}
										resetOnDefaultValueChange
										onValueChange={setSelectedPromptIds}
										placeholder="Select prompts from repository"
										emptyIndicator="No prompts found."
										maxCount={2}
										className="border-input text-foreground hover:bg-accent hover:text-accent-foreground h-9 rounded-sm bg-transparent font-normal"
										popoverClassName="w-[var(--radix-popover-trigger-width)]"
										data-testid="guardrails-rule-prompts-select"
									/>
								)}
								<p className="text-muted-foreground text-xs">
									Rule runs only when the request uses one of these prompts via <code>x-uf-prompt-id</code> header.
								</p>
							</div>
						)}
						{promptScope === "custom" && (
							<div className="grid gap-2">
								<Label htmlFor="expression">CEL Expression</Label>
								<Textarea
									id="expression"
									value={editingRule?.cel_expression || ""}
									onChange={(e) => setEditingRule({ ...editingRule, cel_expression: e.target.value })}
									placeholder="e.g. request.model.contains('gpt-4') || request.prompt_id == 'your-prompt-id' || request.virtual_key_id == 'your-vk-id'"
									className="font-mono text-sm"
									rows={4}
									data-testid="guardrails-rule-expression-input"
								/>
								<p className="text-muted-foreground text-xs">
									Advanced mode. Variables: <code>request.model</code>, <code>request.prompt_id</code>, <code>request.virtual_key_id</code>, <code>request.virtual_key_name</code>.
								</p>
							</div>
						)}
						<div
							className="bg-muted/40 rounded-md border p-3 text-xs leading-relaxed"
							data-testid="guardrails-rule-connection-preview"
						>
							<p className="text-foreground font-medium">Before you save — where this connects</p>
							<p className="text-muted-foreground mt-1">
								{formatRuleConnectionPreview({
									applyTo: editingRule?.apply_to || "input",
									promptScope,
									selectedPromptIds,
									promptNameById,
									providerLabels: selectedProviderIds
										.map((id) => providers.find((p) => String(p.id) === id))
										.filter((p): p is NonNullable<typeof p> => p != null)
										.map((p) => providerLabel(p)),
									selectedVirtualKeyIds: editingRule?.virtual_key_ids || [],
									virtualKeyNameById,
								})}
							</p>
						</div>
						{formError ? <p className="text-destructive text-xs">{formError}</p> : null}
					</div>
					<DialogFooter>
						<Button variant="outline" onClick={() => setIsModalOpen(false)}>
							Cancel
						</Button>
						<Button
							onClick={() => void handleSaveRule()}
							disabled={!!formError || providerOptions.length === 0 || !canMutateRules}
							data-testid="guardrails-rule-save-button"
						>
							Save Rule
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>

			<Dialog open={!!deletingRule} onOpenChange={(open) => { if (!open && !isDeleting) setDeletingRule(null); }}>
				<DialogContent className="sm:max-w-md">
					<DialogHeader>
						<DialogTitle>Delete Guardrail Rule</DialogTitle>
						<DialogDescription>
							Are you sure you want to delete <span className="font-semibold text-foreground">{deletingRule?.name}</span>? This action cannot be undone.
						</DialogDescription>
					</DialogHeader>
					<DialogFooter className="gap-2 sm:gap-0">
						<Button variant="outline" disabled={isDeleting} onClick={() => setDeletingRule(null)}>
							Cancel
						</Button>
						<Button
							variant="destructive"
							disabled={isDeleting || !canMutateRules}
							onClick={async () => {
								if (!deletingRule) return;
								setIsDeleting(true);
								try {
									const ok = await handleDeleteRule(deletingRule.id);
									if (ok) {
										setDeletingRule(null);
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
