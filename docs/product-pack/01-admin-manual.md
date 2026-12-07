<!--
Document: YP-Raksha Administrator Manual
Product: YP-Raksha
Version: 1.5
Audience: Platform administrators and sub-administrators
-->

# YP-Raksha Administrator Manual

This document is the client-delivery operations guide for **YP-Raksha** version **1.5**. It is written for **platform administrators** and **sub-administrators** who configure governance, models, guardrails, Browser AI, and MCP from the Workspace console. Every procedure below uses **numbered click paths** with the **exact UI labels** and **routes** shown in the product.

**Convention:** Routes are relative to your deployment base URL (for example `https://raksha.company.com`). The Workspace UI typically runs on port **3100** in standard installs; the gateway API on port **6000**. Replace the host with yours.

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
11. [Set model budgets and limits](#11-set-model-budgets-and-limits)
12. [Create routing rules](#12-create-routing-rules)
13. [Configure guardrails](#13-configure-guardrails)
14. [Browser AI: target websites](#14-browser-ai-target-websites)
15. [Browser AI: target apps](#15-browser-ai-target-apps)
16. [Browser AI: guard rules](#16-browser-ai-guard-rules)
17. [Browser AI: setup, downloads, and uninstall key](#17-browser-ai-setup-downloads-and-uninstall-key)
18. [MCP Gateway library and catalog](#18-mcp-gateway-library-and-catalog)
19. [Platform settings](#19-platform-settings)
20. [Observability: LLM logs and Browser AI prompt logs](#20-observability-llm-logs-and-browser-ai-prompt-logs)
21. [Verify access with Prompt Repository or API](#21-verify-access-with-prompt-repository-or-api)
22. [Troubleshooting](#22-troubleshooting)
23. [Document information](#23-document-information)

---

## 1. Introduction

YP-Raksha is an enterprise AI control plane: it routes LLM traffic through a governed gateway, applies budgets and guardrails, exposes MCP tools under policy, records observability traces, and optionally protects employee use of public AI websites and desktop apps through **Browser AI**.

As an administrator, you work almost entirely in the **Workspace** sidebar. Primary areas include **Governance**, **Models**, **Guardrails**, **MCP Gateway**, **Observability**, **Browser AI**, **Prompt Repository**, **Skills Repository**, **Settings**, and **Plugins**. Sub-administrators see only the sections you grant under **Workspace Access** when creating or editing a user.

This manual does not replace infrastructure runbooks (Docker, Kubernetes, backups). Those topics are covered in **YP-Raksha Technical Documentation** supplied with your deployment pack. Here the focus is **practical how-to** configuration in the UI.

---

## 2. Getting started checklist

Complete these steps **in order** on a fresh deployment or new tenant. Each step links to the detailed section in this manual.

| Step | Task | Section |
|------|------|---------|
| 1 | **Login** — sign in and change a temporary password if prompted | [§3](#3-sign-in-and-account-security) |
| 2 | **Security / auth** — password policy, sessions, MFA hooks if required | [§3](#3-sign-in-and-account-security), [§19](#19-platform-settings) |
| 3 | **Create Customer → Business Unit → Team** — establish governance hierarchy | [§5](#5-create-and-manage-customers), [§6](#6-create-and-manage-business-units), [§7](#7-create-and-manage-teams) |
| 4 | **Add Model Provider + API key** — connect upstream LLM vendors | [§10](#10-configure-model-providers-and-api-keys) |
| 5 | **Create Virtual Key** — issue the credential applications will use | [§9](#9-create-and-manage-virtual-keys) |
| 6 | **Create User** — assign team, virtual key, and Workspace Access | [§8](#8-create-and-manage-users) |
| 7 | **Budgets / limits** — cap spend and rate as needed | [§11](#11-set-model-budgets-and-limits), entity budgets in §5–§9 |
| 8 | **Guardrails** (optional) — input/output policies on gateway traffic | [§13](#13-configure-guardrails) |
| 9 | **Browser AI** — targets, guard rules, setup ZIPs, uninstall key | [§14](#14-browser-ai-target-websites)–[§17](#17-browser-ai-setup-downloads-and-uninstall-key) |
| 10 | **MCP library install** (optional) — curated servers and VK assignment | [§18](#18-mcp-gateway-library-and-catalog) |
| 11 | **Verify** — Prompt Repository playground or API call | [§21](#21-verify-access-with-prompt-repository-or-api) |

**First-day tip:** Keep a single test customer, one business unit, one team, one admin virtual key, and one pilot user until step 11 succeeds. Expand hierarchy and policies after you have a green end-to-end test.

---

## 3. Sign in and account security

### 3.1 Sign in to the Workspace

1. Open your browser and navigate to **`/login`** (for example `https://raksha.company.com/login`).
2. On the **Sign In** screen, enter **Username or email** (required).
3. Enter **Password** (required).
4. Click **Sign In**.
5. If your account uses a temporary password, the UI shows **Set New Password** with the message that you signed in with a temporary password and must set a permanent one.
6. Enter **New Password** and **Confirm New Password** as prompted.
7. Click **Set Password & Continue**.
8. You are redirected into the Workspace (default landing depends on role and Workspace Access grants).

### 3.2 Forgot password (self-service)

1. On **`/login`**, use the forgot-password link on the **Sign In** form.
2. On **Forgot Password**, enter your email or username.
3. Click **Send Verification Code**.
4. Complete verification and set a new password on the **Reset Password** flow.

### 3.3 Configure security policy (recommended after first admin login)

1. In the sidebar, open **Settings** (route prefix **`/workspace/config`**).
2. Click **Security** (**`/workspace/config/security`**).
3. Adjust password rules, session idle/absolute timeouts, and MFA integration settings per your organization.
4. Save changes using the page’s primary save control.
5. Optional: open **Governance → Audit Logs** (**`/workspace/audit-logs`**) and confirm your login and security changes are recorded.

### 3.4 Lock or reset a user

1. Go to **Governance → Users** (**`/workspace/governance/users`**).
2. Locate the user in the table or use filters.
3. Open the row menu or **Edit User Settings**.
4. Block the account, trigger password reset, or change role as required.
5. Confirm the action; the user receives email when a temporary password is issued on create or reset.

---

## 4. Administrator roles and Workspace Access

### 4.1 Built-in roles

| Role | UI label (typical) | Capability summary |
|------|-------------------|-------------------|
| **admin** | Admin (full workspace access) | Full platform configuration unless restricted by custom RBAC. |
| **sub_admin** | Sub-Admin (scoped workspace access) | Same tools as admin **only** in granted sidebar sections. |
| **user** | User | End-user access; **Prompt Repository** is always available. |

Custom roles from **Governance → Roles & Permissions** (**`/workspace/governance/rbac`**) can be selected in the **Role** dropdown when creating users.

### 4.2 Workspace Access (section grants)

**Workspace Access** is a set of checkboxes on the user create/edit dialog. Each checkbox maps to a sidebar area (for example Governance, Models, Browser AI → Setup).

**Rules administrators must know:**

- **Admin with no grants stored:** An **admin** with an empty `allowed_sections` value is treated as **unrestricted**—all workspace sections appear.
- **Sub-admin with no grants:** An empty grant list means **no manageable sections**. Always select explicit checkboxes for sub-admins.
- **User role:** Users always receive **Prompt Repository**. Additional checkboxes add more sections alongside Prompt Repository.

### 4.3 Grant Workspace Access to a sub-administrator

1. Go to **Governance → Users** (**`/workspace/governance/users`**).
2. Click **Add New User** or open **Edit User Settings** for an existing sub-admin.
3. Set **Role** to **Sub-Admin (scoped workspace access)**.
4. In **Workspace Access**, check each section the delegate needs (for example **Governance**, **Models**, **Browser AI**, child items such as **Setup**).
5. Click **Create User** or save the edit dialog.
6. Ask the sub-admin to sign out and sign in again; the sidebar should list only granted sections.

### 4.4 Scoped Browser AI administration

To delegate only Browser AI policy for one business unit:

1. Grant **Browser AI** parent or specific children (for example **Target Websites**, **Guard Rules**, **Prompt Logs**, **Setup**).
2. On Browser AI pages, use the **scope sidebar** to filter by **Customer**, **Business Unit**, **Team**, or **User** so the sub-admin works within their org slice.

---

## 5. Create and manage customers

Customers are the top level of the governance hierarchy (common for MSPs or multi-entity enterprises).

### 5.1 Create a customer

1. In the sidebar, open **Governance → Customers** (**`/workspace/governance/customers`**).
2. Click **Add Customer** (or **Add Customer** on the empty state).
3. In the sheet titled **Create Customer**, enter **Customer Name** (required).
4. Optionally set **budget**, **token**, and **request** limits on the customer record if your deployment exposes those fields.
5. Click **Create Customer**.
6. Verify the customer appears in the customers table.

### 5.2 Edit or view a customer

1. On **Governance → Customers**, click the customer row.
2. The sheet shows **Edit Customer** if you have permission, otherwise **View Customer**.
3. Adjust limits or metadata as needed.
4. Click **Update Customer** to save.

### 5.3 When to skip customers

Single-entity deployments may use one default customer. You still need **teams** and **users**; business units are optional but recommended for cost-center reporting.

---

## 6. Create and manage business units

Business units (BUs) sit under customers and carry budget envelopes.

### 6.1 Create a business unit

1. Open **Governance → Business Units** (**`/workspace/governance/business-units`**).
2. Click **New unit**.
3. Enter **Name**.
4. Select **Customer** (parent).
5. Set BU-level limits if shown (budget, tokens, requests).
6. Optionally associate **Teams** during create or later.
7. Click **Create** (or the sheet’s save action for new units).
8. Confirm the BU appears in the list.

### 6.2 Assign teams to a business unit

1. Open the BU from **Business Units**.
2. Use **Edit** to add or move teams, or create teams under the BU from **Governance → Teams** (see §7).

### 6.3 Delete business units

1. Select one or more BUs in the table.
2. Use the delete action and confirm **Delete Selected Business Units** when prompted.
3. Ensure no critical virtual keys or users depend on the BU before deletion.

---

## 7. Create and manage teams

Teams group users for attribution, virtual key assignment, and Browser AI scope.

### 7.1 Create a team

1. Open **Governance → Teams** (**`/workspace/governance/teams`**).
2. Click **Add Team**.
3. In the sheet, enter **Team Name** (required).
4. Optionally select **Customer** (and business unit if the UI presents hierarchy).
5. Set team **budget** fields if available.
6. Click **Create Team**.
7. Verify the team in the table.

### 7.2 Add members to a team

1. On **Governance → Teams**, open a team (click row or **Edit Team**).
2. Go to the **Team members** section.
3. Use **Select a user** (or equivalent picker) to choose an existing user.
4. Click **Add**.
5. Repeat for each member.
6. Click **Update Team** if the sheet requires a final save.

### 7.3 Edit team limits

1. Open **Edit Team** for the team.
2. Adjust budgets or metadata.
3. Click **Update Team**.

---

## 8. Create and manage users

### 8.1 Create a new user

1. Open **Governance → Users** (**`/workspace/governance/users`**).
2. Click **Add New User**.
3. In the **Add New User** dialog:
   - Enter **Username** (required).
   - Enter **Email (required for welcome mail / OTP)** (required).
4. Set **Role** to **Admin (full workspace access)**, **Sub-Admin (scoped workspace access)**, or **User** (or a custom role).
5. If applicable, select **Team** membership from the team picker.
6. If applicable, select **Virtual Key** for default API attribution.
7. For **sub_admin** or **user**, expand **Workspace Access** and check allowed sections.
8. Optionally set **Allowed Prompt Repositories** for users who need specific prompt folders.
9. For roles that support it, set **Budget Limit** (USD / Month) and **Rate Limit** (RPM).
10. Click **Create User**.
11. The platform emails a **temporary password**; instruct the user to sign in at **`/login`** and complete **Set New Password** (§3).

### 8.2 Edit an existing user

1. On **Governance → Users**, open **Edit User Settings** for the user.
2. Change **Role**, **Team**, **Virtual Key**, **Workspace Access**, prompt repositories, or budget/rate fields.
3. Save the dialog.
4. Have the user refresh the browser or sign in again to see sidebar changes.

### 8.3 Approve pending registrations

If self-registration is enabled:

1. On **Governance → Users**, open the pending or registration tab (label varies by deployment).
2. Approve or reject requests, or use **Add New User** to provision accounts directly.

### 8.4 Promote a user to sub-administrator safely

1. Edit the user; set **Role** to **Sub-Admin (scoped workspace access)**.
2. Select **at least one** **Workspace Access** checkbox—never leave grants empty for sub-admins.
3. Avoid granting **Settings → Security** to delegates unless policy requires it.
4. Save and verify the user’s sidebar.

---

## 9. Create and manage virtual keys

Virtual keys are the primary credentials for application and agent traffic (`Authorization: Bearer <key>` and compatible headers).

### 9.1 Create a virtual key (full form)

1. Open **Governance → Virtual Keys** (**`/workspace/governance/virtual-keys`**).
2. Click **Add Virtual Key**.
3. The sheet opens titled **Create Virtual Key**.
4. Enter **Name** (required).
5. Enter **Description** if desired.
6. Ensure the key is **active** (toggle on if shown).
7. Set **Expiry** if the key is time-bound.
8. Under **Provider Configurations**, attach model/provider access the key may use.
9. Under **Entity Assignment**, link **Customer**, **Business Unit**, **Team**, and/or **User** for attribution and policy scope.
10. Set **budget** and rate fields on the key if displayed.
11. Click **Create** at the bottom of the sheet.
12. When the UI displays the secret, click **Copy** and store it in your vault—secrets may not be shown again.

### 9.2 Quick create from Settings → API Keys

1. Open **Settings → API Keys** (**`/workspace/config/api-keys`**).
2. Use **Create key** (quick path) when you need a platform or automation key without full entity assignment—follow on-screen fields.
3. Copy and secure the secret immediately.

### 9.3 Rotate a virtual key

1. Create a new virtual key with the same entity assignments and provider configuration.
2. Update applications to the new secret.
3. Deactivate or delete the old key from **Governance → Virtual Keys**.
4. Optionally filter **Observability → LLM Logs** by virtual key to confirm traffic moved.

### 9.4 View usage from a virtual key row

1. On **Virtual Keys**, open the row action menu.
2. Use the link to **LLM Logs** pre-filtered by that key when available.

---

## 10. Configure model providers and API keys

### 10.1 Add a model provider and store an API key

1. In the sidebar, open **Models → Model Providers** (**`/workspace/providers`**).
2. Click **Add New Provider** (or **Add provider** on empty state).
3. Select the **vendor** from the list (OpenAI, Anthropic, Azure OpenAI, AWS Bedrock, Google Vertex, custom, etc.).
4. In the provider detail view, click **Add new key** (or open the key management area).
5. In the key form, paste the upstream **API Key**.
6. Click **Save** (key form uses the **Save** button with save icon).
7. Run a connectivity test from the provider page if your deployment offers **Test** or send a chat request via a virtual key (§21).

### 10.2 Optional network and proxy settings

1. On **Model Providers**, open the provider row.
2. Click the **gear** icon or open **Network** / **Proxy** configuration fragments.
3. Set outbound proxy host, TLS, or corporate egress rules as required.
4. Click **Save Network Configuration** or **Save Proxy Configuration** on the respective form.
5. Re-test provider connectivity.

### 10.3 Model catalog (expose models to keys)

1. Open **Models → Model Catalog** (**`/workspace/model-catalog`**).
2. Enable models your virtual keys should call.
3. Disable retired model IDs so routing rules do not target unavailable endpoints.

---

## 11. Set model budgets and limits

### 11.1 Create a model limit

1. Open **Models → Budgets & Limits** (**`/workspace/model-limits`**).
2. Click **Add Model Limit**.
3. Select **Provider**.
4. Enter **Model Name** (exact ID as upstream).
5. Choose **Scope** (customer, business unit, team, user, virtual key—options depend on form).
6. Set threshold, rate, or concurrency fields as presented.
7. Click **Create Limit**.
8. Confirm the limit appears in the table.

### 11.2 Edit or remove a limit

1. Click the limit row on **Budgets & Limits**.
2. Adjust values and click **Save Changes**, or delete the limit per row actions.

### 11.3 Entity-level budgets

Customers, business units, teams, users, and virtual keys can carry budget fields in their create/edit sheets (§5–§9). **Model limits** add finer control per model and scope. Use both when finance requires rollup at customer/BU level and hard stops at model level.

---

## 12. Create routing rules

Routing rules steer requests by metadata using **CEL** (Common Expression Language).

### 12.1 Create a routing rule

1. Open **Models → Routing Rules** (**`/workspace/routing-rules`**).
2. Click **New Rule**.
3. Enter **Rule Name** (required).
4. Build conditions in the **CEL builder** (for example route by customer tag, model family, or header).
5. Under **Routing Targets**, select provider/model destinations when the rule matches.
6. Set **Scope** if the form requires Team, Business Unit, Customer, User, or Virtual Key.
7. Click **Save Rule**.
8. Test with a known virtual key and inspect **LLM Logs** for the chosen route.

### 12.2 Edit rule order

1. On **Routing Rules**, use drag handles or priority controls if enabled.
2. Place more specific rules above broad defaults.
3. Click **Update Rule** when editing an existing rule.

### 12.3 Tree view (optional)

1. Open **Routing Rules** tree view (**`/workspace/routing-rules/tree`**) if your deployment links it from the rules page.
2. Visualize parent/child rule relationships and navigate back to the list with **Routing Rules**.

---

## 13. Configure guardrails

Gateway guardrails inspect LLM **input**, **output**, or **both** before/after upstream calls.

### 13.1 Add a rule provider (if needed)

1. Open **Guardrails → Rule Providers** (**`/workspace/guardrails/providers`**).
2. Register third-party moderation or DLP engines per vendor instructions.
3. Save provider credentials and timeouts.
4. Document whether failed provider calls should fail open or closed per your risk policy.

### 13.2 Create a guardrail rule

1. Open **Guardrails → Rules** (**`/workspace/guardrails/configuration`**).
2. Click **Create Rule**.
3. In **Create Rule**, enter **Rule Name**.
4. Set **Apply To** to **Input**, **Output**, or **Both**.
5. Select **Providers** (built-in detectors and any rule providers from §13.1).
6. Optionally restrict to specific **Virtual Keys**.
7. Configure **Apply When** conditions (CEL or UI builder).
8. Click **Save Rule**.
9. Send a test prompt that should trigger the rule; confirm block, redact, or log behavior in **LLM Logs**.

### 13.3 Cluster configuration (multi-node)

1. Open **Guardrails → Cluster Config** (**`/workspace/cluster`**).
2. Enter peer addresses and shared secrets for HA deployments.
3. Verify heartbeat health on each gateway node before production cutover.

---

## 14. Browser AI: target websites

Browser AI intercepts configured hostnames in employee browsers via the YP-Raksha agent and extension.

### 14.1 Add a target domain

1. Open **Browser AI** (**`/workspace/browser-ai`**).
2. Select the **Target Websites** tab.
3. Click **Add Target Domain**.
4. Enter **Domain Name** (hostname only, for example `chat.openai.com`).
5. Set **Host role** and **related hosts** if the form exposes them (certificate SANs, CDN aliases).
6. Enter **Platform Name** for reporting.
7. Toggle **Block entire website** if the site must be fully blocked rather than proxied.
8. Click **Add Domain**.
9. Repeat for each AI website your workforce uses.

### 14.2 Import targets (bulk)

1. On **Target Websites**, use **Import Targets** when you have a CSV or bundle from a prior environment.
2. Review imported rows and adjust scope with the Browser AI **scope sidebar** (customer, BU, team, user).

### 14.3 Scope policies

1. On any Browser AI tab, use the left **scope sidebar**.
2. Select **Customer**, **Business Unit**, **Team**, or **User** filter before editing targets so changes apply to the correct population.

---

## 15. Browser AI: target apps

Target apps cover desktop AI clients on macOS and Windows.

### 15.1 Add a target app

1. On **Browser AI**, open the **Target Apps** tab.
2. Click **Add app**.
3. Enter **Name**.
4. Enter **Primary domain** and **Aliases** used by the application.
5. Select **Platform** (OS).
6. Set **App key** and **Description** for agent matching.
7. Click **Create**.
8. Use **Enable** / **Block** toggles on each app row to control enforcement without deleting the record.

---

## 16. Browser AI: guard rules

Guard rules apply DLP-style patterns on Browser AI traffic (distinct from gateway **Guardrails** in §13).

### 16.1 Create a guard rule

1. On **Browser AI**, open **Guard Rules**.
2. Click **Add Rule** (or use the create flow that opens the rule form).
3. Enter **Rule Name**.
4. Set **Severity** to **CRITICAL**, **HIGH**, or **MEDIUM**.
5. Set **Action** to **BLOCK**, **REDACT**, or **WARN**.
6. Enter **Regex Pattern** (required).
7. Click **Create Guard Rule**.
8. Test from a pilot laptop on a **Target Website**; check **Browser AI → Prompt Logs** (§20).

### 16.2 Tune severity and actions

1. Start with **WARN** on new patterns in pilot.
2. Promote to **BLOCK** or **REDACT** after false-positive review.
3. Use **CRITICAL** for patterns that indicate credential exfiltration or regulated data.

---

## 17. Browser AI: setup, downloads, and uninstall key

### 17.1 Download installer packages

1. On **Browser AI**, open the **Setup** tab.
2. Confirm the **server URL** employees must reach matches your public hostname.
3. Download **Windows** (`YP_Raksha_Setup.exe` or ZIP) and/or **macOS** (`YP_Raksha_macOS.zip`) packages shown on the page.
4. Distribute via MDM, SCCM, or secure internal software center—not unencrypted email.

### 17.2 Set the uninstall key

1. On **Browser AI**, open **Browser Settings** (tab or sub-nav within Browser AI).
2. Locate the **Uninstall Key** card.
3. In **Set uninstall key** (or **Edit / rotate uninstall key** if one exists), enter at least **12 characters**.
4. Click **Save**.
5. Communicate the uninstall procedure to the service desk; employees need this key to remove the agent locally unless you trigger remote uninstall from **Guard Agents**.

### 17.3 Push configuration to agents

1. After changing `.env` or public URLs on the server, use **Setup → Configure** (or equivalent sync control) on the Setup tab to publish config.
2. Agents pick up changes on the next heartbeat; confirm in **Browser AI → Guard Agents**.

### 17.4 macOS install outline (employee-facing summary)

Packages include **Install_YP_Raksha.command** and browser extensions. Administrators verify **Guard Agents** shows **Installed** and **Connected** after pilot installs.

---

## 18. MCP Gateway library and catalog

### 18.1 Install a server from MCP Library

1. Open **MCP Gateway → MCP Library** (**`/workspace/mcp-registry/library`**).
2. Browse or search for a curated server.
3. Click **Install** on the server card.
4. In **Install MCP server**, enter **Server name** and connection parameters (command, URL, headers).
5. Click **Install** (or **Continue** for OAuth or per-user header flows).
6. Wait for status **Installed** or **Installed (disconnected)** if OAuth is still required.

### 18.2 Assign virtual keys in MCP Catalog

1. Open **MCP Gateway → MCP Catalog** (**`/workspace/mcp-registry`**).
2. Select the installed server.
3. Assign allowed **Virtual Keys** so only entitled keys can invoke tools.
4. Prefer named **Tool Groups** (**`/workspace/mcp-tool-groups`**) for bulk assignment when you expose many tools.

### 18.3 Monitor MCP sessions and logs

1. **MCP Gateway → Auth Sessions** (**`/workspace/mcp-sessions`**) lists active connections.
2. **Observability → MCP Logs** (**`/workspace/mcp-logs`**) shows tool invocations for support.

---

## 19. Platform settings

Open **Settings** at **`/workspace/config`**. Common pages:

| Page | Route | Typical administrator action |
|------|-------|------------------------------|
| **API Keys** | `/workspace/config/api-keys` | Quick automation keys (§9.2). |
| **Client Settings** | `/workspace/config/client-settings` | Public UI URL, CORS; click **Save Changes**. |
| **Security** | `/workspace/config/security` | Password policy, sessions (§3.3). |
| **Proxy** | `/workspace/config/proxy` | Global outbound proxy for gateway. |
| **Logging** | `/workspace/config/logging` | Log retention and scrubbing. |
| **Compatibility** | `/workspace/config/compatibility` | OpenAI/Azure API compatibility modes. |
| **MCP Gateway** | `/workspace/config/mcp-gateway` | Gateway-wide MCP limits. |

### 19.1 Update client-facing settings

1. Go to **Settings → Client Settings**.
2. Edit fields per your deployment guide.
3. Click **Save Changes**.
4. Have users hard-refresh the browser if URLs or branding change.

---

## 20. Observability: LLM logs and Browser AI prompt logs

### 20.1 View LLM Logs

1. Open **Observability → LLM Logs** (**`/workspace/logs`**).
2. Use filters in the sidebar: **Customer**, **Business Unit**, **Team**, **User**, **Virtual Key**, **Model**, time range.
3. Click a log row to open the detail sheet (request metadata, routed model, guardrail outcome, correlation ID).
4. Export or copy correlation IDs for tickets.

### 20.2 View MCP Logs

1. Open **Observability → MCP Logs** (**`/workspace/mcp-logs`**) or the MCP tab under logs if nested.
2. Filter by virtual key or session ID.
3. Inspect tool name, latency, and error messages.

### 20.3 View Browser AI Prompt Logs

1. Open **Browser AI → Prompt Logs** (tab on **`/workspace/browser-ai`**).
2. Set **scope sidebar** to the pilot team or user.
3. Search by time and severity.
4. Align retention with HR/legal policy—configure logging under **Settings** if retention is adjustable.

### 20.4 Dashboard summary

1. Open **Observability → Dashboard** (**`/workspace/dashboard`**).
2. Review volume, error rate, spend, and top models.
3. Use **Export** popover for CSV slices (customer rankings, BU rankings, etc.) when finance needs reports.

---

## 21. Verify access with Prompt Repository or API

### 21.1 Verify in Prompt Repository playground

1. Open **Prompt Repository** (**`/workspace/prompt-repo`**).
2. Select or create a test prompt.
3. Open the **playground** or run action (label varies by folder permissions).
4. Choose a model available to your test **Virtual Key**.
5. Submit a short prompt; confirm a successful completion.
6. Open **Observability → LLM Logs** and locate the request by time or user.

### 21.2 Verify with an API call

Use your gateway base URL (port **6000** by default) and a test virtual key:

```bash
curl -s "${RAKSHA_API}/v1/chat/completions" \
  -H "Authorization: Bearer ${VIRTUAL_KEY}" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "messages": [{"role": "user", "content": "Reply with the word OK"}]
  }'
```

Replace `model` with an ID enabled in **Model Catalog** for that key. A `200` response and content in `choices[0].message` confirms provider, routing, and key assignment.

### 21.3 Verify Browser AI (pilot)

1. Install agent from **Setup** (§17) on one laptop.
2. Visit a **Target Website** and submit harmless test text.
3. Confirm **Guard Agents** shows the endpoint connected.
4. Confirm **Prompt Logs** captures the session when policy allows logging.

---

## 22. Troubleshooting

### 22.1 Authentication and access

| Symptom | Likely cause | What to do |
|---------|----------------|------------|
| Sub-admin sees an empty sidebar | No **Workspace Access** grants | **Governance → Users** → **Edit User Settings** → check sections → save. |
| User lands only on Prompt Repository | Role is **User** with no extra grants | Expected; add grants if they need more. |
| **Sign In** fails with lockout | Too many failures | Wait for countdown or unlock in **Users**. |
| API returns 401 | Wrong or expired virtual key | Create new key; update `Authorization` header. |
| Temporary password loop | User did not complete **Set Password & Continue** | Complete §3.1 steps 5–7. |

### 22.2 Governance and keys

| Symptom | Likely cause | What to do |
|---------|----------------|------------|
| Budget exceeded errors | Entity or model limit | Raise limit in **Budgets & Limits** or entity sheet; check dashboards. |
| User not in team | Membership missing | **Teams** → **Team members** → **Add**. |
| Attribution wrong in logs | Virtual key entity assignment | Edit key **Entity Assignment** (§9). |

### 22.3 Models and routing

| Symptom | Likely cause | What to do |
|---------|----------------|------------|
| 429 rate limit | RPM or concurrency cap | **Budgets & Limits** or user rate fields. |
| Upstream 5xx | Provider outage or bad key | **Model Providers** → re-save key; check vendor status. |
| Unexpected model | CEL rule order | **Routing Rules** → reorder; trace in **LLM Logs**. |
| Model not found | Catalog disabled | **Model Catalog** → enable model ID. |

### 22.4 Guardrails

| Symptom | Likely cause | What to do |
|---------|----------------|------------|
| All requests blocked | Strict rule on **Both** | Temporarily disable rule or narrow **Apply When**. |
| PII not redacted | Rule on wrong phase | Set **Apply To** to **Output** or **Both**. |
| Provider timeout | Rule provider down | **Rule Providers** → fix credentials; decide fail-open vs closed. |

### 22.5 MCP

| Symptom | Likely cause | What to do |
|---------|----------------|------------|
| Tools not listed | VK not assigned | **MCP Catalog** → assign virtual keys. |
| OAuth loop | Redirect URI mismatch | Fix IdP callback; check **OAuth Grants**. |
| Install stuck disconnected | OAuth not completed | **Install MCP server** → **Continue** OAuth flow. |

### 22.6 Browser AI

| Symptom | Likely cause | What to do |
|---------|----------------|------------|
| Agent offline in **Guard Agents** | Agent not running or AV block | Reinstall from **Setup**; whitelist binary. |
| Rules not applied | Scope mismatch | Match user/team/BU in scope sidebar to agent identity. |
| Cannot uninstall locally | Missing uninstall key | **Browser Settings** → **Set uninstall key** (≥12 chars) → **Save**. |
| Stale agent config | Server URL changed | **Setup → Configure**; republish installers if needed. |

### 22.7 Platform

| Symptom | Likely cause | What to do |
|---------|----------------|------------|
| UI loads, API 502 | Gateway service down | Restart API container; verify database connectivity. |
| Changes not visible | Browser cache | Hard refresh; sign out and in. |
| Audit need | Compliance request | **Governance → Audit Logs** + **LLM Logs** export by time range. |

When escalating to YP-Raksha support, include: deployment version **1.5**, correlation ID from **LLM Logs**, virtual key ID (not secret), redacted screenshots of routing/guardrail rules, and agent logs from pilot endpoints when Browser AI is involved.

---

## 23. Document information

| Field | Value |
|-------|--------|
| Product | YP-Raksha |
| Document | Administrator Manual |
| Version | 1.5 |
| Audience | Platform administrators and sub-administrators |
| Companion docs | User Manual, Technical Documentation, Product Datasheet (product pack) |

For API reference, network diagrams, high-availability topology, and backup procedures, use **YP-Raksha Technical Documentation** in your enterprise deployment pack. For end-user Browser AI installation steps, use the **YP-Raksha User Manual**.

---

*© YP-Raksha — Administrator Manual v1.5. Procedures reflect the Workspace UI as shipped in product version 1.5.*