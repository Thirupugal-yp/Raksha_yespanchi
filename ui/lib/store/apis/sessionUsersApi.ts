import { baseApi } from "./baseApi";

export interface SessionUser {
	id: string;
	username: string;
	email?: string;
	role: string;
	status?: string;
	/** True until first permanent password is set (admin temp password or post-registration). */
	must_change_password?: boolean;
	budget: number;
	rate_limit: number;
	budget_id?: string | null;
	rate_limit_id?: string | null;
	budget_current_usage?: number;
	rate_limit_current_usage?: number;
	token_current_usage?: number;
	request_current_usage?: number;
	allowed_prompt_repos?: string;
	allowed_sections?: string;
	/** Per-user RBAC raises (comma-separated permission catalog IDs). */
	rbac_permission_ids?: string;
	created_at: string;
	reviewed_at?: string | null;
	updated_at?: string;
	email_sent?: boolean;
	email_error?: string;
}

export interface ProductUserQuota {
	users: number;
	admins: number;
	sub_admins: number;
	others: number;
	used: number;
	max: number;
	remaining: number;
	limited: boolean;
}

export interface SessionUserPayload {
	username: string;
	email?: string;
	password?: string;
	send_temporary_password?: boolean;
	role: string;
	budget?: number;
	rate_limit?: number;
	allowed_prompt_repos?: string;
	allowed_sections?: string;
	rbac_permission_ids?: string;
	auto_create_prompt?: boolean;
}

export const sessionUsersApi = baseApi.injectEndpoints({
	overrideExisting: false,
	endpoints: (builder) => ({
		getSessionUsers: builder.query<SessionUser[], void>({
			query: () => ({ url: "/session/users" }),
			// Keep Governance → Users in sync when sign-ups land while the page is open.
			keepUnusedDataFor: 30,
			providesTags: ["Users"],
		}),
		getProductUserQuota: builder.query<ProductUserQuota, void>({
			query: () => ({ url: "/session/users/quota" }),
			providesTags: ["Users"],
		}),
		createSessionUser: builder.mutation<SessionUser, SessionUserPayload>({
			query: (body) => ({ url: "/session/users", method: "POST", body }),
			invalidatesTags: ["Users", "Roles", "Permissions", "RBACScopeGrants", "Prompts", "Folders"],
		}),
		updateSessionUser: builder.mutation<SessionUser, { id: string; updates: SessionUserPayload }>({
			query: ({ id, updates }) => ({ url: `/session/users/${id}`, method: "PUT", body: updates }),
			invalidatesTags: ["Users", "Roles", "Permissions", "RBACScopeGrants", "Prompts", "Folders"],
		}),
		deleteSessionUser: builder.mutation<void, string>({
			query: (id) => ({ url: `/session/users/${id}`, method: "DELETE" }),
			invalidatesTags: ["Users", "Roles", "Permissions", "RBACScopeGrants", "Prompts", "Folders"],
		}),
		approveSessionUser: builder.mutation<SessionUser, string>({
			query: (id) => ({ url: `/session/users/${id}/approve`, method: "POST" }),
			invalidatesTags: ["Users", "Roles", "Permissions", "RBACScopeGrants", "Prompts", "Folders"],
		}),
		rejectSessionUser: builder.mutation<Pick<SessionUser, "id" | "status" | "email_sent" | "email_error"> & { message?: string }, string>({
			query: (id) => ({ url: `/session/users/${id}/reject`, method: "POST" }),
			invalidatesTags: ["Users", "Roles", "Permissions", "RBACScopeGrants"],
		}),
		blockSessionUser: builder.mutation<{ message: string; id: string; status: string; email_sent?: boolean; email_error?: string }, string>({
			query: (id) => ({ url: `/session/users/${id}/block`, method: "POST" }),
			invalidatesTags: ["Users", "Roles", "Permissions", "RBACScopeGrants"],
		}),
		unblockSessionUser: builder.mutation<{ message: string; id: string; status: string; email_sent?: boolean; email_error?: string }, string>({
			query: (id) => ({ url: `/session/users/${id}/unblock`, method: "POST" }),
			invalidatesTags: ["Users", "Roles", "Permissions", "RBACScopeGrants"],
		}),
	}),
});

export const {
	useGetSessionUsersQuery,
	useGetProductUserQuotaQuery,
	useCreateSessionUserMutation,
	useUpdateSessionUserMutation,
	useDeleteSessionUserMutation,
	useApproveSessionUserMutation,
	useRejectSessionUserMutation,
	useBlockSessionUserMutation,
	useUnblockSessionUserMutation,
} = sessionUsersApi;
