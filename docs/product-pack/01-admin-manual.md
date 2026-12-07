<!--
Document: YP-Raksha Administrator Manual
Product: YP-Raksha
Version: 1.5
Audience: Platform administrators and sub-administrators
-->

# YP-Raksha Administrator Manual

This document is the **client-delivery Administrator Manual** for **YP-Raksha** version **1.5**. It is written for **platform administrators** (`admin`) and **delegated operators** (`sub_admin`) who configure governance, models, gateway guardrails, Browser AI, MCP, observability, and platform settings from the **Workspace** console. End-user guidance lives in the **YP-Raksha User Manual**; infrastructure runbooks live in **YP-Raksha Technical Documentation**.

**UI conventions used in this manual**

| Convention | Meaning |
|------------|---------|
| **Bold label** | Exact control text in the Workspace UI |
| `monospace route` | Browser path appended to your deployment base URL |
| **Sidebar → Item** | Navigate via the left navigation tree |
| Numbered lists | Click order; do not skip prerequisite steps |

**Network ports (standard installs)**

| Service | Default port | Typical use |
|---------|----------------|-------------|
| Workspace UI | **3100** | Browser console (`/login`, `/workspace/...`) |
| Gateway API | **6000** | OpenAI-compatible inference (`/v1/chat/completions`, MCP) |

Replace hostnames with your production URL (for example `https://raksha.company.com`). Application teams call the gateway; administrators configure the gateway and console.

---

## Table of Contents

1. [Introduction](#1-introduction)
2. [Getting started checklist](#2-getting-started-checklist)
3. [Sign in and account security](#3-sign-in-and-account-security)
4. [Administrator roles and Workspace Access](#4-administrator-roles-and-workspace-access)
5. [Create and manage customers](#5-create-and-manage-customers)
6. [Create and manage business units](#6-create-and-manage-business-units)
7. [Create and manage teams](#7-create-and-manage-teams)
8. [Create and manage users](#8-create-and-manage-users)
9. [Create and manage virtual keys](#9-create-and-manage-virtual-keys)
10. [Configure model providers and API keys](#10-configure-model-providers-and-api-keys)
11. [Model Catalog: overview and attributes](#11-model-catalog-overview-and-attributes)
12. [Budgets and model limits](#12-budgets-and-model-limits)
13. [Routing rules and advanced routing](#13-routing-rules-and-advanced-routing)
14. [Gateway guardrails (LLM traffic)](#14-gateway-guardrails-llm-traffic)
15. [Browser AI overview and scope sidebar](#15-browser-ai-overview-and-scope-sidebar)
16. [Browser AI: target websites](#16-browser-ai-target-websites)
17. [Browser AI: target apps](#17-browser-ai-target-apps)
18. [Browser AI: guard rules](#18-browser-ai-guard-rules)
19. [Browser AI: prompt logs, search logs, agents, and insights](#19-browser-ai-prompt-logs-search-logs-agents-and-insights)
20. [Browser AI: setup, sync, uninstall key, and IT rollout](#20-browser-ai-setup-sync-uninstall-key-and-it-rollout)
21. [MCP Gateway: library, catalog, sessions, and OAuth](#21-mcp-gateway-library-catalog-sessions-and-oauth)
22. [Platform settings and plugins](#22-platform-settings-and-plugins)
23. [Observability: dashboard, logs, connectors, retention](#23-observability-dashboard-logs-connectors-retention)
24. [End-to-end verification](#24-end-to-end-verification)
25. [Troubleshooting reference](#25-troubleshooting-reference)
26. [Document control and related documentation](#26-document-control-and-related-documentation)

---


## 1. Introduction

### 1.1 What YP-Raksha provides

YP-Raksha is an enterprise **AI control plane**. It sits between your applications, agents, IDE extensions, and employees’ browsers on one side, and upstream LLM vendors on the other. A single deployment typically delivers:

- **Governed inference** — virtual keys, entity attribution, budgets, routing, and gateway **Guardrails** on LLM requests and responses.
- **Operational visibility** — LLM logs, dashboards, MCP tool traces, and audit records.
- **MCP Gateway** — curated Model Context Protocol servers with virtual-key assignment and OAuth session management.
- **Browser AI** — endpoint agent and browser extension that governs use of public AI websites and desktop AI clients through **Target Websites**, **Target Apps**, and **Guard Rules** (distinct from gateway Guardrails).

Administrators spend most of their time in the **Workspace** sidebar: **Governance**, **Models**, **Guardrails**, **MCP Gateway**, **Observability**, **Browser AI**, **Prompt Repository**, **Skills Repository**, **Settings**, and **Plugins**. What appears in the sidebar depends on **role**, **RBAC**, **Workspace Access** grants, and **feature flags**.

### 1.2 Who should read this manual

| Reader | Use this manual to… |
|--------|---------------------|
| **Platform admin (`admin`)** | Bootstrap tenants, providers, keys, policies, and Browser AI rollout. |
| **Sub-administrator (`sub_admin`)** | Operate only the sidebar sections explicitly granted under **Workspace Access**. |
| **Security / GRC lead** | Map gateway Guardrails vs Browser AI Guard Rules, logging, and retention. |
| **IT endpoint team** | Deploy Browser AI packages, MDM, uninstall procedures, and agent health. |

This manual is **not** a substitute for database backup, Kubernetes sizing, or TLS certificate procedures — see **YP-Raksha Technical Documentation**.

### 1.3 Gateway Guardrails vs Browser AI Guard Rules

| Dimension | **Gateway Guardrails** (§14) | **Browser AI Guard Rules** (§18) |
|-----------|------------------------------|----------------------------------|
| Traffic | API traffic through port **6000** | Employee browser / desktop AI clients |
| UI location | **Guardrails** sidebar section | **Browser AI** → **Guard Rules** tab |
| Policy engines | Rule providers, built-in detectors, CEL **Apply When** | RE2 **Regex Pattern**, severity, BLOCK/REDACT/WARN |
| Logs | **Observability → LLM Logs** | **Browser AI → Prompt Logs** / **Search Logs** |
| Typical owner | Platform / application security | Endpoint DLP / workforce AI governance |

Configure both layers when you govern **in-house apps** and **public AI websites**.

### 1.4 How procedures are structured

Every major procedure in this manual follows the same pattern:

1. **Prerequisites** — access, data, or upstream configuration required first.
2. **Steps** — numbered clicks with exact UI labels.
3. **Expected result** — what you should see when the step succeeded.
4. **Common mistakes** — frequent misconfiguration and how to recover.

---

## 2. Getting started checklist

Complete these tasks **in order** on a new deployment or greenfield tenant. Skipping steps (for example creating a virtual key before a provider) produces confusing errors in logs or empty Model Catalog screens.

| Step | Task | Section |
|------|------|---------|
| 1 | Sign in at `/login`; complete **Set New Password** if prompted | [§3](#3-sign-in-and-account-security) |
| 2 | Review **Settings → Security** (password policy, sessions, Super Admin) | [§3](#3-sign-in-and-account-security), [§22](#22-platform-settings-and-plugins) |
| 3 | Create **Customer** → **Business Unit** → **Team** hierarchy | [§5](#5-create-and-manage-customers)–[§7](#7-create-and-manage-teams) |
| 4 | **Models → Model Providers**: add vendor + **Add new key** → **Save** | [§10](#10-configure-model-providers-and-api-keys) |
| 5 | Confirm models appear under **Models → Model Catalog** (Overview tab) | [§11](#11-model-catalog-overview-and-attributes) |
| 6 | **Governance → Virtual Keys**: create key, copy secret, assign entities | [§9](#9-create-and-manage-virtual-keys) |
| 7 | **Governance → Users**: pilot user, role, team, virtual key, grants | [§8](#8-create-and-manage-users) |
| 8 | Optional: **Models → Budgets & Limits** and entity budgets | [§12](#12-budgets-and-model-limits) |
| 9 | Optional: **Guardrails** rules on gateway traffic | [§14](#14-gateway-guardrails-llm-traffic) |
| 10 | Optional: **Browser AI** targets, rules, **Setup** packages | [§15](#15-browser-ai-overview-and-scope-sidebar)–[§20](#20-browser-ai-setup-sync-uninstall-key-and-it-rollout) |
| 11 | Optional: **MCP Gateway → MCP Library** install + catalog VK assignment | [§21](#21-mcp-gateway-library-catalog-sessions-and-oauth) |
| 12 | **Verify** via Prompt Repository playground and `curl` | [§24](#24-end-to-end-verification) |

**First-day tip:** Keep one test customer (for example **Acme Corp**), one business unit, one team, one virtual key, and one pilot user until step 12 succeeds. Expand hierarchy, budgets, and Browser AI scope only after you have a green end-to-end test. Document the pilot virtual key ID (not the secret) in your change ticket.

---

## 3. Sign in and account security

### 3.1 Sign in to the Workspace

**Prerequisites:** Valid username or email and password; browser access to the Workspace URL (port **3100** in default installs).

1. Open **`/login`** (for example `https://raksha.company.com/login`).
2. On **Sign In**, enter **Username or email**.
3. Enter **Password**.
4. Click **Sign In**.

**Expected result:** You land in the Workspace home or the section allowed by your role and grants.

**Common mistakes:** Typing email in a field that expects username only on third-party IdP skins — YP-Raksha’s native form label is **Username or email**. Using the gateway port **6000** in the browser — that serves APIs, not the console.

### 3.2 Temporary password and first login

**Prerequisites:** Account provisioned with a temporary password (email from **Create User**).

1. After **Sign In**, if prompted, read the banner that you signed in with a temporary password.
2. On **Set New Password**, enter **New Password** and **Confirm New Password** per policy.
3. Click **Set Password & Continue**.

**Expected result:** Password change succeeds; you are redirected into the Workspace without repeating the temp-password gate.

**Common mistakes:** Closing the browser before **Set Password & Continue** — next login may loop until the change completes. Weak password rejected by policy — check **Settings → Security** for minimum length and complexity.

### 3.3 Forgot password (OTP / verification code)

**Prerequisites:** Self-service reset enabled; email on file for the account.

1. On **`/login`**, follow the forgot-password link on the **Sign In** form.
2. On **Forgot Password**, enter the same identifier you use to sign in (email or username).
3. Click **Send Verification Code**.
4. Retrieve the code from email (or SMS if integrated).
5. Complete the **Reset Password** flow with the code and a new password.

**Expected result:** **Reset Password** confirms success; you can **Sign In** with the new password.

**Common mistakes:** Requesting reset while the account is **locked out** — wait for lockout expiry or ask an admin to unlock. Spam-filtered OTP — whitelist the YP-Raksha mail sender from **Settings → Security**.

### 3.4 Account lockout

YP-Raksha applies **per-account lockout** after repeated failed sign-in attempts (default behavior: three failures for database-backed users). The built-in **Super Admin** configured under **Settings → Security** is exempt from account lockout (per-IP throttling may still apply).

**Prerequisites:** Admin access to **Governance → Users** or wait for lockout timer.

1. If you are locked out, note the countdown on **Sign In** if shown.
2. An administrator opens **Governance → Users** (**`/workspace/governance/users`**).
3. Open **Edit User Settings** for the affected user.
4. Clear lockout or trigger **Reset password** per your runbook.

**Expected result:** User can **Sign In** again after lockout clears or admin intervention.

**Common mistakes:** Confusing API **401** with dashboard lockout — API keys do not use the same counter as UI login.

### 3.5 Security settings (platform policy)

**Prerequisites:** `admin` or sub-admin with **Settings → Security** grant and RBAC update on Security.

1. Open **Settings → Security** (**`/workspace/config/security`**).
2. Configure password rules, session idle/absolute timeouts, CORS, inference authentication (`enforce_auth_on_inference`), SMTP for security mail, and Super Admin credentials.
3. Save using the page primary save control (**Save Changes** or equivalent).
4. Optional: **Governance → Audit Logs** (**`/workspace/audit-logs`**) to verify changes.

**Expected result:** New sessions honor updated timeouts; password changes enforce new rules.

**Common mistakes:** Locking yourself out by disabling dashboard auth without bootstrap access — keep Super Admin credentials in your vault.

---

## 4. Administrator roles and Workspace Access

### 4.1 Built-in roles

| Role | UI label (typical) | Summary |
|------|-------------------|---------|
| **admin** | **Admin (full workspace access)** | Full configuration unless limited by custom RBAC roles. |
| **sub_admin** | **Sub-Admin (scoped workspace access)** | Same tools as admin **only** in granted sidebar sections. |
| **user** | **User** | End-user; **Prompt Repository** is always available. |

Custom roles from **Governance → Roles & Permissions** (**`/workspace/governance/rbac`**) appear in the **Role** dropdown on **Add New User**. **Access Profiles** (**`/workspace/governance/access-profiles`**) bundle RBAC permissions for repeatable templates — use them when onboarding many sub-admins with identical rights.

### 4.2 Workspace Access: admin vs sub_admin

**Workspace Access** is a checkbox group on **Add New User** / **Edit User Settings**. Each checkbox maps to a sidebar section key (for example `governance`, `models/routing-rules`, `browser-ai/setup`).

| Situation | Sidebar behavior |
|-----------|------------------|
| **admin** with **no** grants stored (empty `allowed_sections`) | **Unrestricted** — all workspace sections appear (subject to RBAC and feature flags). |
| **admin** with explicit grants | Only checked sections appear — rare, used for break-glass delegated admins. |
| **sub_admin** with **empty** grants | **No manageable sections** — user may see “no sections assigned” after login. |
| **sub_admin** with explicit grants | Only granted sections (plus universal APIs needed for bootstrap). |
| **user** | **Prompt Repository** always on; extra checkboxes add more sections. |

**RBAC vs Workspace Access:** Grants control **visibility** and route guards; RBAC controls **mutations** inside a page. A sub-admin can see **Virtual Keys** but fail to create one without **VirtualKey** create permission.

### 4.3 Grant Workspace Access to a sub-administrator

**Prerequisites:** Your account can edit users and assign grants.

1. **Governance → Users** → **Add New User** or **Edit User Settings**.
2. Set **Role** to **Sub-Admin (scoped workspace access)**.
3. Expand **Workspace Access**; check required sections (for example **Governance**, **Models**, **Browser AI** and children such as **Setup**).
4. Click **Create User** or save the dialog.
5. Ask the delegate to sign out and sign in.

**Expected result:** Sidebar lists only granted areas.

**Common mistakes:** Saving sub_admin with zero checkboxes — empty sidebar. Granting **Settings → Security** to every delegate — split duties instead.

### 4.4 Scoped Browser AI administration

1. Grant **Browser AI** or specific children (**Target Websites**, **Guard Rules**, **Prompt Logs**, **Setup**).
2. On Browser AI pages, use the **scope sidebar** to filter **Customer**, **Business Unit**, **Team**, or **User** before editing policy.

**Expected result:** Changes apply only to the selected scope slice.

---

## 5. Create and manage customers

Customers are the top of the governance hierarchy (MSP multi-tenant or multi-entity enterprise).

### 5.1 Field reference (customer sheet)

| Field | Required | Notes |
|-------|----------|-------|
| **Customer Name** | Yes | Display name in scope pickers and logs. |
| Budget / token / request limits | No | Envelope for all descendants unless overridden. |
| **Calendar aligned** budgets | No | When enabled, budget resets snap to calendar boundaries — see warning below. |

### 5.2 Create a customer (worked example: Acme Corp)

**Prerequisites:** **Governance → Customers** access.

1. **Governance → Customers** (**`/workspace/governance/customers`**).
2. Click **Add Customer**.
3. In **Create Customer**, enter **Customer Name**: `Acme Corp`.
4. Set monthly **budget** caps if your deployment exposes them.
5. Click **Create Customer**.

**Expected result:** **Acme Corp** appears in the table and scope sidebar.

**Common mistakes:** Duplicate names — use a distinct legal suffix in **Customer Name** for MSPs.

### 5.3 Edit, view, or delete

1. Click the customer row → **Edit Customer** or **View Customer**.
2. Adjust limits → **Update Customer**.
3. To delete: select row(s), use delete action, confirm **Delete Selected Customers** when prompted — ensure no active virtual keys depend on the customer.

### 5.4 Calendar alignment warnings

When you enable **calendar aligned** on a customer (or inherited entities), YP-Raksha may **reset current budget usage** to zero at calendar boundaries. The virtual key sheet shows a warning when enabling alignment on an existing key: enabling calendar alignment resets budget usage and may reset rate-limit counters. Treat alignment changes as **change-window** operations and notify FinOps.

**Common mistakes:** Enabling calendar alignment mid-month without expecting usage counters to jump — coordinate with finance before toggling.

---

## 6. Create and manage business units

Business units (BUs) sit under customers for cost-center reporting and budget envelopes.

### 6.1 Create a business unit

**Prerequisites:** At least one customer (for example **Acme Corp**).

1. **Governance → Business Units** (**`/workspace/governance/business-units`**).
2. Click **New unit**.
3. Enter **Name** (for example `Engineering`).
4. Select **Customer** = **Acme Corp**.
5. Set BU limits if shown.
6. In **Teams** multiselect, associate existing teams or leave empty and attach later.
7. Click **Create**.

**Expected result:** BU listed under the customer.

**Common mistakes:** Creating a BU without linking a customer — scope filters in Browser AI will not align.

### 6.2 Delete business units

1. Select BU row(s) → delete → confirm **Delete Selected Business Units**.

**Prerequisites:** Move or delete dependent keys/users first.

---

## 7. Create and manage teams

Teams group users for attribution, virtual keys, and Browser AI scope.

### 7.1 Create a team

1. **Governance → Teams** (**`/workspace/governance/teams`**).
2. Click **Add Team**.
3. Enter **Team Name** (required).
4. Select **Customer** (and BU if shown).
5. Set team **budget** — must not exceed customer available envelope when enforced.
6. Click **Create Team**.

**Expected result:** Team visible under governance; team budgets roll up to customer dashboards.

**Common mistakes:** Setting team budget higher than parent customer cap — saves may fail or warnings appear in FinOps exports.

### 7.2 Add members

1. Open team → **Team members**.
2. **Select a user** → **Add**.
3. **Update Team**.

**Expected result:** Users inherit team attribution in logs.

---

## 8. Create and manage users

Users bridge human identity to teams, virtual keys, prompt libraries, and optional Workspace sections. Provisioning is usually automated from HR for production, but pilots are created manually as below.

### 8.1 Add New User — field reference

| Field | Required | Notes |
|-------|----------|-------|
| **Username** | Yes | Unique login identifier. |
| **Email (required for welcome mail / OTP)** | Yes | Welcome mail and forgot-password OTP. |
| **Role** | Yes | Admin / Sub-Admin / User / custom RBAC role. |
| **Team** | Often | Drives attribution and Browser AI scope. |
| **Virtual Key** | Optional | Default API attribution for the user. |
| **Workspace Access** | Sub-admin / optional user | Section checkboxes — see §4.2. |
| **Allowed Prompt Repositories** | Optional | Restricts prompt folders for users. |
| **Budget Limit (USD / Month)** | Optional | User-level spend cap. |
| **Rate Limit (RPM)** | Optional | Requests per minute cap. |

### 8.2 Create a user (procedure)

**Prerequisites:** Team and virtual key exist for pilot users.

1. **Governance → Users** → **Add New User**.
2. Fill username, email, role, team, virtual key.
3. For **sub_admin**, check **Workspace Access** explicitly.
4. Set **Allowed Prompt Repositories** if using scoped prompt libraries.
5. Click **Create User**.

**Expected result:** Email with **temporary password**; user completes §3.2.

**Common mistakes:** Forgetting email — OTP and welcome mail fail. Sub-admin with no grants.

### 8.3 Edit and reset password

**Prerequisites:** Administrator with user update permission.

1. **Governance → Users** → locate the row.
2. Open **Edit User Settings**.
3. Adjust **Role**, **Team**, **Virtual Key**, **Workspace Access**, **Allowed Prompt Repositories**, or budget/rate fields.
4. Save the dialog.

**Expected result:** User attributes update immediately in governance APIs; sidebar changes after refresh or re-login.

**Reset password procedure:**

1. From **Edit User Settings** or the row actions menu, choose **Reset password** (label may read **Send password reset** depending on deployment).
2. Confirm the action.
3. Inform the user to check email for the temporary password.

**Expected result:** Email dispatched; user follows §3.2 on next **Sign In**.

**Common mistakes:** Resetting password while user is mid-session — old sessions may persist until idle timeout from **Settings → Security**. Changing **Role** to **sub_admin** without grants — user sees empty sidebar.

### 8.4 Allowed Prompt Repositories in depth

When **Prompt Repository** hosts multiple folders (production prompts, HR-sensitive prompts, engineering experiments), restrict visibility per user:

1. On **Add New User** or **Edit User Settings**, locate **Allowed Prompt Repositories**.
2. Select only the repository IDs the user may open.
3. Save.

**Expected result:** User sees solely assigned folders in **Prompt Repository**; others are hidden.

**Common mistakes:** Assuming denying Governance blocks Prompt Repository — standard **user** role always retains baseline Prompt Repository access; use repository allowlists for fine control.

### 8.5 Approve pending registrations

If **public signup** or self-registration is enabled:

1. **Governance → Users** → pending registrations tab (exact label varies).
2. Review request → approve (creates user) or reject.
3. Alternatively deny self-service and use **Add New User** exclusively.

**Expected result:** Approved users receive credentials workflow identical to admin-created users.

---

## 9. Create and manage virtual keys

Virtual keys are application credentials: `Authorization: Bearer <secret>` to the gateway on port **6000**.

### 9.1 Create Virtual Key (full form)

**Prerequisites:** Model providers configured; entity hierarchy for attribution.

1. **Governance → Virtual Keys** (**`/workspace/governance/virtual-keys`**).
2. **Add Virtual Key** → sheet **Create Virtual Key**.
3. **Name**, **Description**, active toggle, **Expiry** if needed.
4. **Provider Configurations** — attach allowed providers/models.
5. **Entity Assignment** — **Customer**, **Business Unit**, **Team**, **User**.
6. Budget and rate fields; note **calendar aligned** warning when toggling.
7. Click **Create**.
8. Click **Copy** on the revealed secret — store in vault.

**Expected result:** Key row active; secret not shown again.

**Common mistakes:** Losing secret before copy — rotate by creating a new key. Wrong entity assignment — logs attribute spend to another BU.

### 9.2 Quick create: Settings → API Keys

1. **Settings → API Keys** (**`/workspace/config/api-keys`**).
2. **Create key** — automation keys with lighter assignment.
3. Copy secret immediately.

### 9.3 Rotate and view logs

**Prerequisites:** Maintenance window or dual-key overlap tolerated by applications.

1. **Add Virtual Key** — duplicate **Name** with suffix `-rotated`, same **Entity Assignment** and **Provider Configurations**.
2. Click **Create** → **Copy** new secret to vault.
3. Update each application, CI secret store, and IDE configuration to the new bearer token.
4. Monitor **View logs** on the new key until traffic stabilizes.
5. Deactivate or delete the superseded key.

**Expected result:** **LLM Logs** show zero new entries on old key ID; spend attributes to same entities.

**View logs:**

1. On **Virtual Keys** table, open the row action menu.
2. Click **View logs**.

**Expected result:** Browser navigates to **Observability → LLM Logs** with virtual key filter prefilled.

**Common mistakes:** Deleting old key before all clients updated — production outage. Assigning key to wrong **Team** — chargeback reports skewed.

### 9.4 Entity assignment reference

| Entity field | Typical use |
|--------------|-------------|
| **Customer** | MSP tenant boundary; roll-up dashboards. |
| **Business Unit** | Cost center within customer. |
| **Team** | Engineering vs finance attribution. |
| **User** | Personal dev key tied to one employee. |

You may combine fields; precedence for display is defined in your FinOps export settings. When in doubt, assign at **Team** level for departmental keys and **User** for individual sandbox keys.

### 9.5 Provider Configurations on keys

**Provider Configurations** restrict which upstream vendors and model families a key may call. Even if **Model Catalog** lists a model, a request fails when the virtual key does not include that provider attachment.

**Procedure:** On **Create Virtual Key**, expand **Provider Configurations** → select providers or model groups per sheet → **Create**.

**Expected result:** API calls outside attachment return policy errors visible in **LLM Logs**.

---

## 10. Configure model providers and API keys

### 10.1 Add OpenAI provider (worked example)

**Prerequisites:** Valid OpenAI API key; outbound HTTPS to vendor (or proxy §10.3).

1. **Models → Model Providers** (**`/workspace/providers`**).
2. **Add New Provider** → select **OpenAI** (or vendor).
3. Open provider detail → **Add new key**.
4. Paste API key → **Save**.
5. Optional: **Test** or verify in §24.

**Expected result:** Provider healthy; models sync to **Model Catalog**.

**Common mistakes:** Saving key without **Save** on the key form — key not persisted.

### 10.2 Custom provider

1. **Add New Provider** → **Custom** / OpenAI-compatible endpoint.
2. Enter base URL and compatibility flags (**Settings → Compatibility** if needed).
3. **Add new key** → **Save**.

### 10.3 Network and proxy (gear icon)

1. On provider row, open **Network** / **Proxy** (gear).
2. Set corporate proxy host, TLS, egress rules.
3. **Save Network Configuration** / **Save Proxy Configuration**.

### 10.4 Multiple keys per provider

Large enterprises often attach more than one upstream API key for rotation or regional accounts.

**Prerequisites:** Provider already exists.

1. Open the provider detail from **Model Providers**.
2. Click **Add new key** again.
3. Paste the second credential → **Save**.
4. Optionally label keys using alias fields if exposed.

**Expected result:** Load balancing or failover across keys per gateway logic.

**Common mistakes:** Assuming second key replaces first — both remain until deleted.

### 10.5 Test via Prompt Repository playground

**Prerequisites:** Pilot user or admin with Prompt Repository access; virtual key with provider attachment.

1. **Prompt Repository** (**`/workspace/prompt-repo`**).
2. Open or create a test prompt in an allowed folder.
3. Launch the playground / run action.
4. Pick a model ID shown for your pilot key.
5. Submit a one-line prompt.
6. Open **Observability → LLM Logs** filtered by time and user.

**Expected result:** Log row with success status and model ID.

**Common mistakes:** Playground model list empty — user’s **Virtual Key** lacks provider configuration even though **Model Catalog** shows models globally.

---

## 11. Model Catalog: overview and attributes

The **Model Catalog** is **not** an enable/disable toggle page for models. After you configure **Model Providers** and save API keys, YP-Raksha discovers models and lists them here. If no providers exist, the empty state shows **No providers configured yet** with **Configure Providers**.

**Route:** **Models → Model Catalog** (**`/workspace/model-catalog`**).

### 11.1 Overview tab

Shows providers, linked keys, model IDs, and usage-oriented metrics (for example 24-hour stats when telemetry is available). Use the provider filter to narrow rows.

**Prerequisites:** At least one provider with a saved key.

**Expected result:** Table of models per provider — these are the IDs clients pass as `"model"` in API calls (subject to virtual key provider configuration).

**Common mistakes:** Expecting toggles to “enable” models — access is controlled by **virtual key provider configuration** and routing, not catalog switches. Empty catalog with providers present — run provider health check or wait for sync; verify keys on **Model Providers**.

### 11.2 Attributes tab

The **Attributes** tab edits **metadata** on catalog rows: display-friendly fields, descriptions, capability metadata, and **additional_attributes** used by clients and analytics. It does not remove upstream models from the vendor — it shapes how YP-Raksha exposes and bills them.

**Procedure:**

1. Open **Model Catalog** → **Attributes** tab.
2. Search or filter by provider.
3. Click **Edit** on a model row.
4. Update description, attributes, or pricing-related metadata per sheet fields.
5. Save the attribute sheet.

**Expected result:** Updated metadata appears in catalog queries and FinOps exports.

**Common mistakes:** Confusing Attributes edits with provider keys — keys stay on **Model Providers**. Editing attributes before first provider sync — sheet may be empty.

### 11.3 How clients consume catalog data

Application developers call `GET /v1/models` (or deployment-equivalent) through the gateway with a virtual key. The response reflects discovered models minus policy filters. The **model-catalog-resolver** plugin (always enabled — see **Plugins**) participates in resolving catalog entries at inference time. Administrators should treat **Model Catalog** as the **source of truth for display IDs** while **Model Providers** remains the **source of truth for credentials**.

### 11.4 FinOps alignment

Use **Attributes** to attach internal cost-center codes or chargeback labels via **additional_attributes** when your FinOps team requires metadata beyond vendor defaults. Pair with **Models → Pricing Overrides** (**`/workspace/custom-pricing/overrides`**) when invoice rates differ from list price.

---

## 12. Budgets and model limits

### 12.1 Entity budgets (rollup)

Customers, business units, teams, users, and virtual keys expose budget and rate fields on their create/edit sheets. **Team** budgets should remain within customer envelopes when your deployment enforces rollup.

### 12.2 Add Model Limit

**Prerequisites:** Provider and model ID from **Model Catalog** Overview.

1. **Models → Budgets & Limits** (**`/workspace/model-limits`**).
2. **Add Model Limit**.
3. Select **Provider**.
4. Enter **Model Name** (exact upstream ID).
5. Choose **Scope** (customer, BU, team, user, virtual key).
6. Set threshold, rate, concurrency, reset duration; note **(calendar)** indicator when calendar alignment applies.
7. Click **Create Limit**.

**Expected result:** Limit row in table; breaches return policy errors in LLM Logs.

### 12.3 Edit limit

1. Click row → adjust → **Save Changes** or delete via row actions.

**Common mistakes:** Model name typo — limit never matches traffic.

### 12.4 Model limit field reference

| Field | Purpose |
|-------|---------|
| **Provider** | Vendor namespace for the model ID. |
| **Model Name** | Exact string sent in API `model` field. |
| **Scope** | Which entity bucket the limit applies to. |
| Threshold / budget | Spend or token ceiling before block or warn. |
| Rate / concurrency | Burst control for hot models. |
| Reset duration | Rolling window vs calendar (see **(calendar)** suffix in table). |

### 12.5 Coordinating entity and model limits

Use **customer** sheets for executive envelopes, **virtual key** sheets for application sandboxes, and **model limits** for expensive models (for example high-context or image models). When both apply, the stricter policy wins — test with a deliberate overrun in staging and read the error body in **LLM Logs**.

---

## 13. Routing rules and advanced routing

### 13.1 Routing Rules (CEL)

**Prerequisites:** Destination models exist in catalog; virtual keys allowed to use them.

1. **Models → Routing Rules** (**`/workspace/routing-rules`**).
2. **New Rule**.
3. **Rule Name** (required).
4. Build **CEL** conditions (headers, virtual key metadata, time, payload attributes).
5. **Routing Targets** — provider/model destinations.
6. **Scope** if required (team, BU, customer, user, virtual key).
7. **Save Rule**.
8. Higher **priority** rules should be more specific — use drag handles if enabled.

**Expected result:** Matching requests route per rule; **LLM Logs** show selected model.

**Tree view:** **Routing Rules** tree (**`/workspace/routing-rules/tree`**) visualizes parent/child relationships.

**Common mistakes:** Broad rule above specific rule — traffic never reaches intended target.

**Worked CEL example (conceptual):** Route all requests where virtual key metadata tag `environment` equals `prod` to your Azure OpenAI deployment, while staging keys remain on OpenAI commercial. Build the condition in the **CEL builder**, assign targets, set priority **10** for prod and **100** for default — lower numbers evaluate first when the UI sorts by priority ascending (confirm sort order on your build).

### 13.2 Complexity Router

**Models → Complexity Router** (**`/workspace/complexity-router`**) classifies requests (light vs heavy) and routes to economical vs capable models using thresholds. Use when you want automatic tiering without hand-authored CEL for every app.

### 13.3 Circuit Breaker

**Models → Circuit Breaker** (**`/workspace/circuit-breaker`**) sheds traffic to unhealthy provider/model pairs with cooldown and half-open retry. Monitor during vendor outages — users may see errors while breakers are open.

### 13.4 Adaptive Routing

**Adaptive Routing** dashboard (**`/workspace/adaptive-routing`**) and settings (**`/workspace/adaptive-routing/settings`**) optimize cost vs quality using observed performance. Requires feature flag `section.adaptive-routing`. Pair with **Observability → Dashboard** when tuning goals.

---

## 14. Gateway guardrails (LLM traffic)

Gateway **Guardrails** apply to inference through the gateway — not to Browser AI regex rules (§18).

### 14.1 Rule providers

1. **Guardrails → Rule Providers** (**`/workspace/guardrails/providers`**).
2. Register third-party moderation/DLP engines.
3. Save credentials and timeouts; document fail-open vs fail-closed behavior.

### 14.2 Create Rule

1. **Guardrails → Rules** (**`/workspace/guardrails/configuration`**).
2. **Create Rule**.
3. **Rule Name**, **Apply To** (**Input** / **Output** / **Both**).
4. Select **Providers** and optional **Virtual Keys**.
5. **Apply When** (CEL).
6. **Save Rule**.

**Expected result:** Violations appear in **LLM Logs** with guardrail outcome.

### 14.3 Cluster configuration

**Guardrails → Cluster Config** (**`/workspace/cluster`**) — peer addresses and secrets for HA guardrail nodes. Verify heartbeat before production cutover.

### 14.4 Testing gateway guardrails safely

1. Create a rule on **Input** with **WARN** or log-only outcome if your deployment supports it.
2. Use **Prompt Repository** or `curl` (§24) with a test string that should match **Apply When**.
3. Inspect **LLM Logs** detail pane for guardrail plugin span.

**Expected result:** Matching requests show guardrail hit without surprising production block.

**Common mistakes:** Applying **BLOCK** on **Both** for a broad CEL expression during first deploy — start narrow (single virtual key scope).

### 14.5 Contrasting with Browser AI Guard Rules again

Gateway **Guardrails** see tokenized API payloads. Browser **Guard Rules** see browser DOM capture and may include upload scanning when `browser.file_scan` is enabled. A complete program configures API policies for in-house apps and Browser policies for SaaS AI sites employees visit directly.

---

## 15. Browser AI overview and scope sidebar

**Route:** **`/workspace/browser-ai`** with tabs: `overview`, `targets`, `target-apps`, `rules`, `logs`, `search-logs`, `agents`, `telemetry`, `setup`, `settings`.

Browser AI extends policy to employee browsers and desktop AI apps via **YP_Raksha Guard** agent and extension. Use the **scope sidebar** on every tab to choose **Customer**, **Business Unit**, **Team**, or **User** before editing targets or rules.

**Overview** summarizes active agents, policy hits, and links to **Setup**.

**Prerequisites:** `browser-ai` Workspace Access grant for sub-admins; endpoint packages for employees (§20).

### 15.1 Identity binding (primary vs secondary)

Browser AI correlates the **Guard dashboard user** (primary email from enrollment) with **secondary** emails such as Chrome profile logins on AI sites. Document this for helpdesk: an employee may enroll as `jane@acme.com` but use `jane.personal@gmail.com` on a site — secondary identity mapping affects log correlation.

### 15.2 Feature flags affecting Browser AI

Review **Settings → Feature Flags** for `section.browser-ai`, `browser.prompt_guard`, and `browser.file_scan`. Disabling prompt guard reduces **Prompt Logs** volume but also reduces forensic value — align with legal before turning off in production.

### 15.3 License and seat limits

**Guard Agents** enforces browser AI seat licensing on new enrollments. If installs fail with license errors, contact your YP-Raksha account team or adjust entitlements per deployment contract before mass rollout.

---

## 16. Browser AI: target websites

### 16.1 Add Target Domain (example: chat.openai.com)

**Prerequisites:** Scope sidebar set (for example **Acme Corp** → pilot team).

1. **Browser AI** → **Target Websites** tab.
2. **Add Target Domain**.
3. **Domain Name**: `chat.openai.com` (hostname only).
4. **Platform Name**: `ChatGPT Web` (reporting label).
5. **Host role** / related hosts if shown (CDN aliases).
6. Toggle **Block entire website** only if policy requires full block rather than governed proxy.
7. **Add Domain**.

**Expected result:** Domain listed for scoped population; agent enforces on next policy sync.

### 16.2 Import Targets

**Import Targets** — CSV/Excel bundle from prior environment. Review rows after import.

**Common mistakes:** Including `https://` in **Domain Name** — use hostname only. Scope mismatch — rule exists globally but agent enrolled under different team.

---

## 17. Browser AI: target apps

1. **Target Apps** tab → **Add app**.
2. **Name**, **Primary domain**, **Aliases**, **Platform** (OS), **App key**, **Description**.
3. **Create**.
4. Row toggles **Enable** / **Block** without deleting the record.

**Expected result:** Desktop client matched by agent using OS-level hooks.

---

## 18. Browser AI: guard rules

### 18.1 Create guard rule

1. **Guard Rules** tab → **Create Guard Rule**.
2. **Rule Name**.
3. **Severity**: **CRITICAL**, **HIGH**, or **MEDIUM**.
4. **Action**: **BLOCK**, **REDACT**, or **WARN**.
5. **Regex Pattern** (RE2, required).
6. **Create Guard Rule**.

### 18.2 Live regex test (before save)

The create/edit sheet states: paste a prompt below the pattern to see **BLOCK**, **REDACT**, or **WARN** before you save. **Live traffic is not sent to the model** for this test — only the regex engine evaluates your sample text.

### 18.3 Import Rules

**Import Rules** — Excel (`.xlsx`, `.xls`) or CSV aligned to the export template. Review scoped rules count in header (**DLP Guard Rules (N in scope)**).

**Common mistakes:** Using PCRE-only syntax — YP-Raksha uses RE2. Testing only in UI but not on pilot laptop with real extension.

---

## 19. Browser AI: prompt logs, search logs, agents, and insights

| Tab | Route hint | What to look for |
|-----|------------|------------------|
| **Prompt Logs** | `?tab=logs` | Intercepted prompts when `browser.prompt_guard` flag enabled |
| **Search Logs** | `?tab=search-logs` | Search-box queries on governed sites |
| **Guard Agents** | `?tab=agents` | Installed agents: version, last seen, connected |
| **Guard Insights** | `?tab=telemetry` | Aggregate blocks, policy hits, usage charts |

**Prerequisites:** Agents installed (§20); scope sidebar matches enrolled identity.

**Prompt Logs:** Filter time range and severity; correlate with **Guard Rules** name in row metadata.

**Guard Agents:** **Installed** and **Connected** expected within minutes of enrollment. Offline agents — see §25.

**Guard Insights:** Use for leadership reporting; export or forward via platform logging connectors (§23).

**Retention:** **Browser AI → Browser Settings** and policy panels configure `prompt_log_retention`, `search_log_retention`, and attachment auto-purge — align with legal/HR policy.

---

## 20. Browser AI: setup, sync, uninstall key, and IT rollout

### 20.1 Downloads

1. **Setup** tab (`?tab=setup`).
2. Confirm **server URL** matches public hostname employees reach.
3. Download **Windows** (`YP_Raksha_Setup.exe` or ZIP) and/or **macOS** (`YP_Raksha_macOS.zip`).
4. Distribute via MDM/SCCM/internal software center — not unencrypted email.

### 20.2 Configure sync

After server URL or TLS changes, use **Configure** / sync control on **Setup** to publish configuration. Agents refresh on heartbeat — verify in **Guard Agents**.

### 20.3 Uninstall key

1. **Browser Settings** tab (`?tab=settings`) → **Uninstall Key** card.
2. **Set uninstall key** (or edit/rotate) — minimum **12 characters**.
3. **Save**.

**Expected result:** Service desk can authorize local uninstall; optional remote uninstall from **Guard Agents**.

### 20.4 IT rollout checklist

| # | Task |
|---|------|
| 1 | Pilot **Target Websites** + **Guard Rules** in WARN mode |
| 2 | Package signed binaries; AV whitelist |
| 3 | MDM deploy + reboot policy |
| 4 | Verify **Guard Agents** Connected for pilot OU |
| 5 | Promote BLOCK rules after false-positive review |
| 6 | Document uninstall key in secure IT vault |
| 7 | Train helpdesk on cert warnings and quarantine (§25) |

---

## 21. MCP Gateway: library, catalog, sessions, and OAuth

### 21.1 Install from MCP Library

1. **MCP Gateway → MCP Library** (**`/workspace/mcp-registry/library`**).
2. Find server → **Install**.
3. **Install MCP server** — **Server name**, command/URL, headers.
4. **Install** or **Continue** for OAuth.

### 21.2 MCP Catalog — assign virtual keys

1. **MCP Gateway → MCP Catalog** (**`/workspace/mcp-registry`**).
2. Select server → assign **Virtual Keys** entitled to call tools.
3. Optional: **Tool Groups** (**`/workspace/mcp-tool-groups`**) for bulk assignment.

### 21.3 Auth Sessions and OAuth Grants

| Page | Route | Purpose |
|------|-------|---------|
| **Auth Sessions** | `/workspace/mcp-sessions` | Active MCP connections; revoke stuck sessions |
| **OAuth Grants** | `/workspace/oauth-grants` | Per-user grants; revoke to force re-consent |
| **MCP Settings** | `/workspace/mcp-settings` | Global OAuth, TTL, timeouts |

**Expected result:** **Observability → MCP Logs** shows tool calls for entitled keys.

**Common mistakes:** OAuth redirect URI mismatch — fix IdP callback URLs. Duplicate server name install lockout — resolve conflicting install before retry.

---

## 22. Platform settings and plugins

Walk through these pages once per environment after infrastructure cutover. **Settings** base: **`/workspace/config`**. Sub-admins need **settings** grants plus RBAC on each page.

| Page | Route | Administrator actions |
|------|-------|-------------------------|
| **Client Settings** | `/workspace/config/client-settings` | Public UI URL, branding hooks → **Save Changes** |
| **Compatibility** | `/workspace/config/compatibility` | OpenAI/Azure quirks, streaming |
| **Caching** | `/workspace/config/caching` | Response cache TTLs (`cache.responses` flag) |
| **Security** | `/workspace/config/security` | Super Admin, CORS, inference auth, SMTP |
| **Proxy** | `/workspace/config/proxy` | Global outbound proxy |
| **API Keys** | `/workspace/config/api-keys` | Static gateway keys (§9.2) |
| **Performance Tuning** | `/workspace/config/performance-tuning` | Workers, timeouts, body size limits |
| **Feature Flags** | `/workspace/config/feature-flags` | Toggle `section.*`, `browser.*`, adaptive routing |

**Logging** (if exposed under Settings): retention and scrubbing for platform logs.

### 22.1 Client Settings walkthrough

**Prerequisites:** Known public URL employees use.

1. Open **Client Settings**.
2. Set public UI URL / hostname hints so emailed links resolve correctly.
3. **Save Changes**.
4. Ask a pilot user to hard-refresh.

**Common mistakes:** Internal-only hostname in client settings while users work remotely — broken links in emails.

### 22.2 Compatibility and caching

**Compatibility** — enable legacy header aliases when migrating from another gateway. **Caching** — enable response caching only when applications tolerate cache keys; otherwise latency improves but stale answers may appear.

### 22.3 Security, proxy, performance

Tune **Security** before go-live (§3.5). **Proxy** applies when all providers and MCP egress share one forward proxy. **Performance Tuning** — raise body size limits before enabling large document ingestion use cases.

### 22.4 Feature Flags admin

Use **Feature Flags** to stage features: disable **Adaptive Routing** in prod until staging validates; disable entire **Browser AI** section in data-center-only deployments without endpoints.

### Plugins page

**Plugins** (**`/workspace/plugins`**) lists gateway pipeline plugins (including built-ins such as **model-catalog-resolver**). Custom `.so` plugins reorder among customs — schedule changes in maintenance windows because ordering affects all inference traffic.

**Expected result after reorder:** **LLM Logs** plugin trace ordering matches new sequence — verify with test request.

---

## 23. Observability: dashboard, logs, connectors, retention

### 23.1 Dashboard

**Observability → Dashboard** (**`/workspace/dashboard`**) — volume, errors, spend, top models. **Export** for CSV slices (customer/BU rankings).

### 23.2 LLM Logs

**Observability → LLM Logs** (**`/workspace/logs`**) — filter by customer, BU, team, user, virtual key, model, time. Row detail: correlation ID, routed model, **gateway guardrail** outcome, latency.

### 23.3 MCP Logs

**Observability → MCP Logs** (**`/workspace/mcp-logs`**) — tool name, session, errors.

### 23.4 Connectors

**Observability → Connectors** (**`/workspace/logs/connectors`** or **`/workspace/observability`**) — configure forwarding to SIEM/webhooks; tune span filters per connector plugin.

### 23.5 Retention

Combine **Settings → Logging** (platform) with Browser AI retention controls (§19). Document chosen periods for compliance audits.

**Governance → Audit Logs** (**`/workspace/audit-logs`**) for configuration changes (users, keys, providers).

### 23.6 Investigation playbooks

**Spend spike:** Dashboard → export top models → filter **LLM Logs** by virtual key → check for new automation job.

**Single user Browser AI leak:** **Prompt Logs** with user scope → identify rule → tune regex or escalate to WARN.

**MCP tool failure:** **MCP Logs** by session ID from client error → **Auth Sessions** → revoke and re-OAuth.

### 23.7 Correlation IDs

Copy correlation ID from **LLM Logs** detail into support tickets. Pair with **Audit Logs** timestamp when the change preceded the incident (for example routing rule edit).

---

## 24. End-to-end verification

### 24.1 Prompt Repository playground

1. **Prompt Repository** → select test prompt.
2. Run playground with model available to pilot **Virtual Key**.
3. Submit: `Reply with the word OK`.
4. **LLM Logs** — locate request by time/user.

**Expected result:** Successful completion message in UI.

### 24.2 curl with Bearer virtual key

```bash
export RAKSHA_API="https://raksha.company.com:6000"
export VIRTUAL_KEY="vk-your-secret-from-vault"

curl -s "${RAKSHA_API}/v1/chat/completions" \
  -H "Authorization: Bearer ${VIRTUAL_KEY}" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "messages": [{"role": "user", "content": "Reply with the word OK"}]
  }'
```

Use a **model** ID listed on **Model Catalog** Overview for your configured provider and allowed on the virtual key. **200** with `choices[0].message.content` confirms provider, routing, and key assignment.

### 24.3 Browser AI pilot

Install from **Setup** → visit `chat.openai.com` (if targeted) → confirm **Guard Agents** **Connected** → **Prompt Logs** entry when logging enabled.

---

## 25. Troubleshooting reference

### 25.1 Authentication and Workspace Access

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| Sub-admin empty sidebar | No **Workspace Access** checkboxes | **Users** → **Edit User Settings** → grant sections → save; re-login |
| Admin sees subset only | Explicit grants stored on admin | Clear grants for full access or add missing sections |
| **Sign In** lockout message | Failed attempts | Wait timer or admin unlock in **Users** |
| Forgot-password OTP never arrives | SMTP misconfigured / spam | **Settings → Security** mail settings; whitelist sender |
| Temp password loop | Skipped **Set Password & Continue** | Complete §3.2 |
| API **401** | Wrong/expired virtual key | Rotate key; update `Authorization: Bearer` |
| Page visible, action denied | RBAC without permission | **Roles & Permissions** / Access Profile |

### 25.2 Customers, teams, budgets

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| Budget exceeded | Entity or model limit | Raise **Budgets & Limits** or entity sheet; check Dashboard |
| Team spend not rolling up | Wrong customer link | Edit team/customer association |
| Calendar budget reset surprise | Calendar alignment enabled | Review alignment toggles on VK/team/customer |
| Cannot delete customer | Dependent keys/users | Reassign then delete |

### 25.3 Providers and Model Catalog

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| Catalog empty “No providers” | No providers/keys | **Model Providers** → **Add New Provider** → **Add new key** → **Save** |
| Model not in API response | Key lacks provider config | Edit **Virtual Key** provider attachments |
| Upstream **401/403** | Bad vendor key | Re-paste key; check IP allowlists |
| Upstream **5xx** | Vendor outage | **Circuit Breaker** status; failover routing |
| Stale model list | Sync delay | Refresh provider; check gateway logs |

### 25.4 Virtual keys and routing

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| **Model not found** | Typo or key not allowed | Catalog ID + VK provider config |
| Wrong model in logs | CEL rule order | **Routing Rules** priority / tree view |
| **429** rate limit | RPM/concurrency cap | User/VK/model limits |
| No logs for key | Traffic on different key | **View logs** from key row; verify app config |

### 25.5 Gateway guardrails

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| All requests blocked | **Both** phase strict rule | Narrow **Apply When** or disable rule |
| PII in output | Input-only rule | Set **Apply To** **Output** or **Both** |
| Provider timeout | Rule provider down | Fix **Rule Providers**; decide fail-open vs closed |
| HA inconsistent | Cluster not synced | **Cluster Config** peers and secrets |

### 25.6 Browser AI

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| Agent **offline** in **Guard Agents** | Service stopped / sleep / AV | Restart agent; MDM policy; whitelist binary |
| Rules not firing | Scope mismatch | Scope sidebar vs enrolled user/team |
| No **Prompt Logs** | `browser.prompt_guard` off | **Feature Flags** / Browser Settings |
| Cert warnings in browser | TLS inspection | Install corporate root; update server URL |
| AV quarantine | Unsigned/suspect binary | Vendor whitelist path from **Setup** |
| Cannot uninstall | Missing uninstall key | **Browser Settings** → ≥12 chars → **Save** |
| Import rules failed | Bad template columns | Use **Import Rules** template from export |

### 25.7 MCP

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| Tools empty for client | VK not in catalog | **MCP Catalog** assignment |
| OAuth loop | Redirect URI | **OAuth Grants** + IdP app registration |
| Install **disconnected** | OAuth incomplete | **Continue** install flow |
| Duplicate name lockout | Prior partial install | Remove duplicate server record |

### 25.8 Platform and observability

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| UI loads, API **502** | Gateway down | Restart API service; DB connectivity |
| Stale UI | Cache | Hard refresh; sign out/in |
| Connector silent | Filter misconfig | **Connectors** plugin tracing sheet |
| MCP install fail (generic) | Network/proxy | **Settings → Proxy**; egress allowlist |

### 25.9 Certificate and TLS issues

| Symptom | Likely cause | Remediation |
|---------|----------------|-------------|
| Browser AI extension SSL errors | Corporate MITM proxy | Distribute root CA via MDM; update **Setup** server URL to match cert name |
| Gateway TLS handshake failures from apps | Incomplete chain on load balancer | Fix ingress cert per Technical Documentation |
| `curl` works, browser fails | Mixed content or wrong port | Use **6000** for API, **3100** (or public 443) for UI |

### 25.10 Antivirus and endpoint protection

Endpoint agents may quarantine **YP_Raksha** binaries or block browser extension sideload.

1. Collect SHA256 from **Setup** package metadata or your security team.
2. Add exclusion paths documented in **YP-Raksha Technical Documentation**.
3. Reinstall from **Setup** after exclusion.
4. Confirm **Guard Agents** shows current version.

**Common mistakes:** Excluding only the installer but not the running service binary — agent goes offline after first update.

### 25.11 Performance degradation after policy growth

Large **Guard Rules** imports or thousands of **Target Websites** rows increase agent sync payload.

1. Scope policies per BU instead of one global mega-list when possible.
2. Archive unused targets instead of leaving enabled.
3. Use **Setup → Configure** off-peak to publish bulk changes.

When contacting YP-Raksha support, provide: version **1.5**, correlation ID from **LLM Logs**, virtual key ID (never secret), redacted rule screenshots, and agent logs for Browser AI pilots.

---

## 26. Document control and related documentation

| Field | Value |
|-------|--------|
| Product | YP-Raksha |
| Document | Administrator Manual |
| Version | 1.5 |
| Audience | Platform administrators and sub-administrators |
| Companion | YP-Raksha User Manual, Technical Documentation, Product Datasheet, Feature Document |

| Related topic | Document |
|---------------|----------|
| Employee Browser AI install | YP-Raksha User Manual |
| API reference, HA, backup | YP-Raksha Technical Documentation |
| Feature flags and grant keys | YP-Raksha Feature Document |
| Sales positioning | YP-Raksha Product Datasheet |

**Change control:** Record manual revision, deployment URL, and pilot virtual key IDs in your CMDB when promoting from staging to production. Re-run §24 checklist after every major upgrade.

---

*© YP-Raksha — Administrator Manual v1.5. Procedures reflect the Workspace UI as shipped in product version 1.5.*
