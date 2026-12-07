import { baseApi } from "./baseApi";

export interface GuardrailRule {
	id: number;
	name: string;
	description: string;
	cel_expression: string;
	apply_to: "input" | "output" | "both";
	enabled: boolean;
	provider_config_ids: number[]; // List of provider IDs
	virtual_key_ids?: string[]; // Optional list of Virtual Key IDs
}

export interface GuardrailProvider {
	id: number;
	provider_name: "regex";
	policy_name: string;
	enabled: boolean;
	config: Record<string, any>;
}

export interface GuardrailsConfig {
	guardrail_rules: GuardrailRule[];
	guardrail_providers: GuardrailProvider[];
}

export const guardrailsApi = baseApi.injectEndpoints({
	endpoints: (builder) => ({
		getGuardrailsConfig: builder.query<GuardrailsConfig, void>({
			query: () => ({
				url: "/guardrails/config",
			}),
			providesTags: ["Guardrails"],
		}),
		updateGuardrailsConfig: builder.mutation<null, GuardrailsConfig>({
			query: (data) => ({
				url: "/guardrails/config",
				method: "PUT",
				body: data,
			}),
			invalidatesTags: ["Guardrails"],
		}),
		updateGuardrailRules: builder.mutation<null, Pick<GuardrailsConfig, "guardrail_rules">>({
			query: (data) => ({
				url: "/guardrails/rules",
				method: "PUT",
				body: data,
			}),
			invalidatesTags: ["Guardrails"],
		}),
		updateGuardrailProviders: builder.mutation<null, Pick<GuardrailsConfig, "guardrail_providers">>({
			query: (data) => ({
				url: "/guardrails/providers",
				method: "PUT",
				body: data,
			}),
			invalidatesTags: ["Guardrails"],
		}),
		createGuardrailRule: builder.mutation<null, Partial<GuardrailRule>>({
			query: (body) => ({ url: "/guardrails/rules", method: "POST", body }),
			invalidatesTags: ["Guardrails"],
		}),
		updateGuardrailRuleById: builder.mutation<null, GuardrailRule>({
			query: (body) => ({ url: `/guardrails/rules/${body.id}`, method: "PUT", body }),
			invalidatesTags: ["Guardrails"],
		}),
		deleteGuardrailRuleById: builder.mutation<null, number>({
			query: (id) => ({ url: `/guardrails/rules/${id}`, method: "DELETE" }),
			invalidatesTags: ["Guardrails"],
		}),
		createGuardrailProvider: builder.mutation<null, Partial<GuardrailProvider>>({
			query: (body) => ({ url: "/guardrails/providers", method: "POST", body }),
			invalidatesTags: ["Guardrails"],
		}),
		updateGuardrailProviderById: builder.mutation<null, GuardrailProvider>({
			query: (body) => ({ url: `/guardrails/providers/${body.id}`, method: "PUT", body }),
			invalidatesTags: ["Guardrails"],
		}),
		deleteGuardrailProviderById: builder.mutation<null, number>({
			query: (id) => ({ url: `/guardrails/providers/${id}`, method: "DELETE" }),
			invalidatesTags: ["Guardrails"],
		}),
	}),
});

export const {
	useGetGuardrailsConfigQuery,
	useUpdateGuardrailsConfigMutation,
	useUpdateGuardrailRulesMutation,
	useUpdateGuardrailProvidersMutation,
	useCreateGuardrailRuleMutation,
	useUpdateGuardrailRuleByIdMutation,
	useDeleteGuardrailRuleByIdMutation,
	useCreateGuardrailProviderMutation,
	useUpdateGuardrailProviderByIdMutation,
	useDeleteGuardrailProviderByIdMutation,
} = guardrailsApi;
