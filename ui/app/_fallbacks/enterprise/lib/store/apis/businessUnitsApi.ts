import { BusinessUnit } from "@enterprise/lib/types/workspace";
import { baseApi } from "@/lib/store/apis/baseApi";

export interface BusinessUnitTeam {
	id: string;
	name: string;
}

export interface BusinessUnitWrite {
	name: string;
	customer_id?: string;
	budget?: { max_limit: number; reset_duration: string };
	rate_limit?: {
		token_max_limit?: number;
		token_reset_duration?: string;
		request_max_limit?: number;
		request_reset_duration?: string;
	};
}

export const businessUnitsApi = baseApi.injectEndpoints({
	endpoints: (builder) => ({
		getBusinessUnits: builder.query<{ business_units: BusinessUnit[]; total: number }, void>({
			// all=true: every page and picker that lists BUs needs the full set (it was capped at 100).
			query: () => ({ url: "/governance/business-units", params: { all: true } }),
			providesTags: ["BusinessUnits"],
		}),
		createBusinessUnit: builder.mutation<{ business_unit: BusinessUnit }, BusinessUnitWrite>({
			query: (body) => ({ url: "/governance/business-units", method: "POST", body }),
			invalidatesTags: ["BusinessUnits", "Teams", "Customers", "VirtualKeys"],
		}),
		updateBusinessUnit: builder.mutation<{ business_unit: BusinessUnit }, BusinessUnitWrite & { id: string }>({
			query: ({ id, name, customer_id, budget, rate_limit }) => ({
				url: `/governance/business-units/${id}`,
				method: "PUT",
				body: { name, customer_id, budget, rate_limit },
			}),
			invalidatesTags: ["BusinessUnits", "Teams", "Customers", "VirtualKeys"],
		}),
		deleteBusinessUnit: builder.mutation<void, string>({
			query: (id) => ({ url: `/governance/business-units/${id}`, method: "DELETE" }),
			invalidatesTags: ["BusinessUnits", "Teams", "Customers", "VirtualKeys"],
		}),
		getBusinessUnitTeams: builder.query<{ teams: BusinessUnitTeam[]; total: number }, string>({
			query: (id) => ({ url: `/governance/business-units/${id}/teams` }),
			providesTags: (_result, _error, id) => [{ type: "BusinessUnits", id }],
		}),
		assignBusinessUnitTeam: builder.mutation<void, { id: string; team_id: string }>({
			query: ({ id, team_id }) => ({
				url: `/governance/business-units/${id}/teams`,
				method: "POST",
				body: { team_id },
			}),
			invalidatesTags: (_result, _error, { id }) => [
				"BusinessUnits",
				{ type: "BusinessUnits", id },
				"Teams",
				"Customers",
				"VirtualKeys",
			],
		}),
		removeBusinessUnitTeam: builder.mutation<void, { id: string; team_id: string }>({
			query: ({ id, team_id }) => ({
				url: `/governance/business-units/${id}/teams/${team_id}`,
				method: "DELETE",
			}),
			invalidatesTags: (_result, _error, { id }) => [
				"BusinessUnits",
				{ type: "BusinessUnits", id },
				"Teams",
				"Customers",
				"VirtualKeys",
			],
		}),
	}),
});

export const {
	useGetBusinessUnitsQuery,
	useCreateBusinessUnitMutation,
	useUpdateBusinessUnitMutation,
	useDeleteBusinessUnitMutation,
	useGetBusinessUnitTeamsQuery,
	useAssignBusinessUnitTeamMutation,
	useRemoveBusinessUnitTeamMutation,
} = businessUnitsApi;
