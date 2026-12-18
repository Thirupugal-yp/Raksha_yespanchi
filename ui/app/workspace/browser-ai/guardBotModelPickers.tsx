import React, { useMemo } from "react";
import { ComboboxSelect } from "@/components/ui/combobox";
import { useGetModelsQuery } from "@/lib/store/apis/providersApi";
import { useGetOllamaStatusQuery } from "@/lib/store/apis/browserAiApi";
import type { GuardBotModelPickerProps } from "./browserAiTypes";

const KNOWN_PROVIDER_MODELS: Record<string, string[]> = {
	openai: ["gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "gpt-3.5-turbo"],
	azure: ["gpt-4o", "gpt-4o-mini", "gpt-4", "gpt-35-turbo"],
	anthropic: ["claude-3-5-sonnet-latest", "claude-3-5-haiku-latest", "claude-3-opus-latest", "claude-3-haiku-20240307"],
	google: ["gemini-1.5-pro", "gemini-1.5-flash", "gemini-1.0-pro"],
	gemini: ["gemini-1.5-pro", "gemini-1.5-flash", "gemini-1.0-pro"],
	groq: ["llama-3.3-70b-versatile", "llama-3.1-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b-32768"],
	deepseek: ["deepseek-chat", "deepseek-coder", "deepseek-reasoner"],
	cohere: ["command-r-plus", "command-r", "command-light"],
	mistral: ["mistral-large-latest", "mistral-small-latest", "codestral-latest"],
	together: ["meta-llama/Meta-Llama-3.1-70B-Instruct-Turbo", "meta-llama/Meta-Llama-3.1-8B-Instruct-Turbo"],
	openrouter: ["anthropic/claude-3.5-sonnet", "openai/gpt-4o", "google/gemini-flash-1.5"],
	perplexity: ["llama-3.1-sonar-large-128k-online", "llama-3.1-sonar-small-128k-online"],
	xai: ["grok-2-latest", "grok-beta"],
	aws: ["anthropic.claude-3-5-sonnet-20240620-v1:0", "anthropic.claude-3-haiku-20240307-v1:0"],
	bedrock: ["anthropic.claude-3-5-sonnet-20240620-v1:0", "anthropic.claude-3-haiku-20240307-v1:0"],
};

export function GuardBotOutsourceModelPicker({ provider, value, onChange, disabled }: GuardBotModelPickerProps) {
	const { data, isFetching, isError } = useGetModelsQuery(
		{ provider: provider || undefined, limit: 1000, unfiltered: true },
		{ skip: !provider },
	);
	const { data: ollamaStatus } = useGetOllamaStatusQuery(undefined, {
		skip: (provider || "").toLowerCase().trim() !== "ollama",
	});
	const options = useMemo(() => {
		const pKey = (provider || "").toLowerCase().trim();
		if (pKey === "ollama") {
			const opts: { label: string; value: string }[] = [];
			const text = String(ollamaStatus?.text_model || "").trim();
			const image = String(ollamaStatus?.image_model || "").trim();
			if (text) {
				opts.push({ label: `${text} (OLLAMA_TEXT_MODEL)`, value: text });
			}
			if (image && image !== text) {
				opts.push({ label: `${image} (OLLAMA_IMAGE_MODEL)`, value: image });
			}
			const current = String(value || "").trim();
			if (current && !opts.some((o) => o.value === current)) {
				opts.unshift({ label: `${current} (.env)`, value: current });
			}
			return opts;
		}
		const seen = new Set<string>();
		const preferred: { label: string; value: string }[] = [];
		const rest: { label: string; value: string }[] = [];

		// 1. Add models returned by API
		for (const m of data?.models || []) {
			const name = String(m?.name || "").trim();
			if (!name || seen.has(name)) continue;
			seen.add(name);
			const low = name.toLowerCase();
			const weak = low.includes(":free") || low.includes("code") || low.includes("embed") || low.includes("whisper");
			const opt = { label: weak ? `${name} (not recommended for Guard)` : name, value: name };
			if (weak) rest.push(opt);
			else preferred.push(opt);
		}

		// 2. Fallback / supplement with well-known models for this provider
		const fallbacks = KNOWN_PROVIDER_MODELS[pKey] || [];
		for (const fb of fallbacks) {
			if (!seen.has(fb)) {
				seen.add(fb);
				preferred.push({ label: fb, value: fb });
			}
		}

		const opts = [...preferred, ...rest];
		const current = String(value || "").trim();
		if (current && !seen.has(current)) {
			opts.unshift({ label: current, value: current });
		}
		return opts;
	}, [data, value, provider, ollamaStatus?.text_model, ollamaStatus?.image_model]);

	React.useEffect(() => {
		if (provider && !value && options.length > 0) {
			const firstPreferred = options[0]?.value;
			if (firstPreferred) {
				onChange(firstPreferred);
			}
		}
	}, [provider, value, options, onChange]);

	return (
		<>
			<ComboboxSelect
				options={options}
				value={value || null}
				onValueChange={(v) => onChange(String(v || ""))}
				placeholder={!provider ? "Select provider first" : isFetching ? "Loading catalog models..." : isError ? "Could not load models" : "Select model"}
				hideClear
				disabled={disabled || !provider}
				emptyMessage={!provider ? "Pick a provider" : pKeyOllamaEmpty(provider, options.length)}
				searchPlaceholder="Search catalog models..."
				data-testid="browser-ai-guard-bot-outsource-model"
			/>
		</>
	);
}

function pKeyOllamaEmpty(provider: string | undefined, n: number): string {
	if ((provider || "").toLowerCase().trim() === "ollama") {
		return n === 0 ? "No Ollama models — set OLLAMA_TEXT_MODEL / OLLAMA_IMAGE_MODEL in .env" : "No models";
	}
	return "No models — add API keys under Model Providers";
}
