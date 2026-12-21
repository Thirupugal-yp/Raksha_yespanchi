import type { ModelParams } from "@/lib/types/prompts";

// Let the provider choose its default output limit for playground requests.
export function withoutResponseTokenLimit(params: ModelParams): ModelParams {
	const {
		max_tokens: _maxTokens,
		max_completion_tokens: _maxCompletionTokens,
		max_output_tokens: _maxOutputTokens,
		...rest
	} = params;
	return rest;
}
