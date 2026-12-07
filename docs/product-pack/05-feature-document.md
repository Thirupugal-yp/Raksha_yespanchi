# YP-Raksha Feature Document

| Field | Value |
| --- | --- |
| **Document** | CLIENT-DELIVERY Feature Document |
| **Product** | YP-Raksha |
| **Version** | 1.5 |
| **Audience** | Customer administrators, security teams, platform operators, and power users responsible for deploying, governing, and operating YP-Raksha in production |

This document describes every major capability exposed in the YP-Raksha workspace console and the platform behavior behind it. It is intended for client delivery: use it to plan rollouts, assign access, and align operational runbooks with what the product actually does.

For a high-level view of how components connect, see the architecture diagram:

![YP-Raksha Architecture](../_shared/assets/yp-raksha-architecture.svg)

---

## Table of Contents

1. [Authentication & Access](#1-authentication--access)
2. [Governance & Organizations](#2-governance--organizations)
3. [Prompt Repository](#3-prompt-repository)
4. [Skills Repository](#4-skills-repository)
5. [Observability & Analytics](#5-observability--analytics)
6. [Models & Routing](#6-models--routing)
7. [MCP Gateway](#7-mcp-gateway)
8. [Guardrails & Clustering](#8-guardrails--clustering)
9. [Browser AI](#9-browser-ai)
10. [Plugins](#10-plugins)
11. [Platform Settings](#11-platform-settings)
12. [Feature Flags & Section Grants](#12-feature-flags--section-grants)

---

## 1. Authentication & Access

### Purpose / business value

Authentication and access control are the foundation of YP-Raksha’s enterprise posture. They ensure that only approved identities can reach the workspace and inference APIs, that credentials meet policy, and that each role sees only the console areas and backend routes aligned with their job function. Together, login, sessions, password lifecycle, lockout protections, and workspace grants reduce credential theft impact, support auditability, and let you delegate administration without handing every sub-admin full platform control.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Capability | Super Admin (`admin`) | Sub Admin (`sub_admin`) | End User (`user`) |
| --- | --- | --- | --- |
| Login / logout | Yes | Yes | Yes |
| Change own password | Yes (unless SSO-only enterprise) | Yes | Yes |
| Configure Security settings (dashboard auth, origins, inference auth) | Yes, with RBAC *Security* or *Settings* update | Only if granted RBAC + *Settings* section | No |
| Workspace section visibility | All sections when `allowed_sections` is empty (unrestricted admin) | Only explicitly granted sections in Workspace Access | Prompt Repository always; additional sections only if granted |
| API inference with session | Per Security / virtual key policy | Same | Same |

**RBAC** applies to mutating actions inside granted sections (for example creating virtual keys, updating providers). **Workspace Access** (`allowed_sections`) is a comma-separated list of section keys (for example `governance`, `models/routing-rules`) stored on the user record. It gates sidebar visibility and matching `/api` routes. Custom RBAC roles can further refine resource × operation permissions within Governance.

**Super Admin** is the built-in administrator configured under **Settings → Security** (username/password) or environment bootstrap. That account is exempt from account-level login lockout (per-IP limits still apply). Database-backed admin users are subject to normal lockout rules.

**Sub-admin** with empty Workspace Access can sign in but sees a “no sections assigned” state; only bootstrap APIs (config, permissions, preferences, WebSocket ticket, temporary password change) are available until an admin assigns sections.

**End users** always retain access to **Prompt Repository** even when no other Workspace Access checkboxes are selected; granting additional sections adds capabilities on top of that baseline.

### UI paths

| Area | Path |
| --- | --- |
| Login | `/login` |
| Self-service signup (when enabled) | `/signup` |
| Forgot password / username | Linked from login |
| Security & dashboard auth | `/workspace/config/security` |
| User password change (forced temporary password) | Presented automatically after login when `must_change_password` is set |

### Capabilities & key settings (complete)

**Login**

- Session-based authentication using HTTP-only session cookies after successful credential validation.
- Supports built-in Super Admin credentials (Security settings) and database users (Governance → Users).
- Login accepts username or email aliases where configured; lockout counters normalize to the canonical stored username.
- Optional **dashboard authentication disabled** (`auth_config.is_enabled`): workspace may be reachable without login in controlled environments (not recommended for production).
- Enterprise deployments may use **SSO**; when SSO is active, local password sections in Security may be hidden.

**Signup (self-registration)**

- Public route `/signup` posts to `/api/session/register` with email verification via OTP (`/api/session/register/verify`, resend with cooldown).
- Registrations can require admin **approval** before the account can sign in (`isApproved` gate on session).
- Optional signup **team** selection from publicly listed teams (`/api/session/teams`).
- Rate limits protect registration and demo request endpoints (per-hour caps at the gateway).

**Sessions**

- Sessions expire based on server configuration; invalid or expired tokens are rejected for protected APIs.
- `/api/session/is-auth-enabled` returns auth state, role, `allowed_sections`, and `must_change_password` for the UI router.
- WebSocket connectivity uses short-lived **WS tickets** (`/api/session/ws-ticket`) for authenticated streaming where applicable.
- Logout clears the session server-side.

**Password change**

- Users with **temporary passwords** (admin-provisioned users) must call `/api/session/change-temporary-password` before any other workspace API is allowed.
- **Forgot password** flow: OTP email, tokenized reset (`verify-otp`, `reset-password`), with cooldowns and per-target hourly limits.
- Password policy for new passwords: minimum 8 characters, uppercase, lowercase, digit, and special character (enforced in Security UI and server validation).

**Lockout & brute-force protection**

- **Per-account lockout** after repeated failed login attempts (default behavior: three failures trigger lockout for database users and non-bootstrap admins).
- **Per-IP** rate limiting on login and forgot-password flows; responses include retry-after guidance in minutes.
- Built-in Super Admin is exempt from account lockout but not from abusive IP throttling.
- Forgot-password attempts respect active lockout on username and email identifiers.

**MFA**

- YP-Raksha **1.5** does not ship a standalone TOTP/MFA enrollment inside the dashboard. Multi-factor authentication is typically provided by **enterprise SSO** (OIDC/SAML) or external IdP policies when `authType` is SSO. Plan IdP-enforced MFA for regulated environments.

**Workspace grants (preview)**

- Stored per user as `allowed_sections`; expanded to URL prefixes for route guards. See [Chapter 12](#12-feature-flags--section-grants) for the full grant model.

**Inference authentication (related)**

- **Settings → Security**: `enforce_auth_on_inference` requires validated credentials on LLM/MCP traffic; `allow_direct_keys` controls whether provider API keys may bypass gateway governance when permitted.

### Related behaviors

- Unapproved or disabled users receive 403 on session use even with a valid cookie.
- CORS and header policies in Security (`allowed_origins`, `allowed_headers`, `required_headers`, `whitelisted_routes`) apply to browser clients calling gateway APIs.
- SMTP or Microsoft Outlook email configuration in Security enables login notifications, user-create emails, and password reset delivery.
- Product **user seat limits** (license) may block creation of additional dashboard users across roles; Browser AI agent seats are licensed separately (see Browser AI chapter).

### Limitations / notes

- MFA is IdP-driven in enterprise SSO mode, not a first-class YP-Raksha TOTP feature in v1.5.
- Disabling dashboard auth exposes the console to anyone who can reach the URL; pair with network controls.
- Sub-admins without grants cannot perform operational work until Workspace Access is assigned.
- Session auth cache on the client is short-lived (~30s); role or grant changes may require refresh or re-login to propagate everywhere.

---

## 2. Governance & Organizations

### Purpose / business value

Governance centralizes **who** may consume AI capacity, **how much** they may spend, and **what** organizational context applies to usage logging and policy. Virtual keys connect applications to meters and limits; users, teams, business units, and customers model the org chart; SCIM automates provisioning; RBAC and access profiles express fine-grained permissions; audit logs provide a tamper-evident trail of administrative change.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Child area | Typical operators | Workspace grant key | Additional RBAC resources |
| --- | --- | --- | --- |
| Virtual Keys | Admin, sub-admin with governance | `governance` or `governance/virtual-keys` | *VirtualKeys* view/create/update/delete |
| Users | Admin | `governance/users` | *Users* |
| Teams | Admin | `governance/teams` | *Teams* |
| Business Units | Admin | `governance/business-units` | *BusinessUnits* (flag `section.business-units`) |
| Customers | Admin | `governance/customers` | *Customers* |
| User Provisioning (SCIM) | Admin | `governance/user-provisioning` + `section.scim` | *SCIM* |
| Roles & Permissions | Admin | `governance/roles-permissions` | *RBAC* |
| Access Profiles | Admin | `governance/access-profiles` + `section.access-profiles` | *AccessProfiles* |
| Audit Logs | Admin, security | `governance/audit-logs` + `section.audit-logs` | *AuditLogs* view |

End users generally **do not** manage governance entities; they receive **virtual keys**, **budgets**, and **prompt repository** scopes assigned by admins. Users may self-check key usage on designated self-service endpoints where enabled.

### UI paths

| Area | Path |
| --- | --- |
| Governance home | `/workspace/governance` |
| Virtual Keys | `/workspace/governance/virtual-keys` |
| Users | `/workspace/governance/users` |
| Teams | `/workspace/governance/teams` |
| Business Units | `/workspace/governance/business-units` |
| Customers | `/workspace/governance/customers` |
| User Provisioning (SCIM) | `/workspace/scim` |
| Roles & Permissions | `/workspace/governance/rbac` |
| Access Profiles | `/workspace/governance/access-profiles` |
| Audit Logs | `/workspace/audit-logs` |

Legacy redirects: `/workspace/virtual-keys` → governance virtual keys; `/workspace/rbac` → governance RBAC.

### Capabilities & key settings (complete)

#### Virtual Keys

- Issue **virtual keys (VKs)** as gateway credentials mapping to budgets, rate limits, teams, customers, model allow lists, and metadata.
- Rotate, revoke, and scope keys per environment or application.
- Attach keys to **teams** and **business units** for data-access classification (DAC) in RBAC (`own-data`, `team-data`, `all-data`).
- Optional linking to **access profiles** for multi-entity permission bundles.
- Export and auditing of key mutations appear in audit logs when enabled.

#### Users

- Create, approve, disable, and delete dashboard users with roles: `admin`, `sub_admin`, `user`, or custom RBAC role names.
- Set **Workspace Access** and per-user **allowed prompt repositories** where prompt scoping is required.
- Assign **budgets** and **rate limits** at user level; sync to live governance meters.
- Provision with **temporary password** emailed to the user; force password change on first login.
- Filter and review **pending registrations** from self-signup flows.

#### Teams

- Group users for metering, RBAC DAC, and signup team selection.
- Associate virtual keys and usage rollups at team granularity.

#### Business Units

- Higher-level org grouping above teams for enterprise structuring and policy (feature-flagged `section.business-units`).

#### Customers

- Represent external tenants or client orgs for MSP / multi-customer gateways; tie keys and reporting to customer records.

#### User Provisioning (SCIM)

- SCIM 2.0 endpoints for automated user and group sync from corporate directories (Active Directory, Okta, Entra ID, Google Workspace, Keycloak, Zitadel, etc.).
- Map directory attributes to roles, teams, and business units per Helm/value or UI-provisioned configuration.
- Gated by `section.scim`; disabled flag hides UI and rejects SCIM APIs.

#### Roles & Permissions (RBAC)

- Define custom roles as sets of **resource × operation** permissions (view/create/update/delete) across gateway resources (providers, plugins, guardrails, MCP, users, virtual keys, settings, feature flags, prompts, skills, browser AI, etc.).
- Assign RBAC roles to users; combine with Workspace Access so API enforcement matches UI visibility.
- Built-in Super Admin with empty custom RBAC and empty section restriction remains **unrestricted** on APIs.

#### Access Profiles

- Reusable policy objects attaching permissions across entities (keys, teams, models) for complex enterprises (`section.access-profiles`).

#### Audit Logs

- Record administrative actions: user/role changes, virtual key lifecycle, configuration mutations, and other governed events.
- Can be disabled globally via audit settings (not recommended); when disabled, middleware skips write amplification (`section.audit-logs`).

### Related behaviors

- Virtual key usage feeds **Observability** dashboards and **Models** budget enforcement.
- Deleting or disabling users invalidates ongoing governance meters after sync.
- RBAC middleware maps each `/api` route to required permissions and optional section keys; missing mapping denies non-read calls for scoped admins.
- Helm charts can seed default governance roles for GitOps-driven installs.

### Limitations / notes

- Workspace Access without matching RBAC permission still blocks mutations even if a page is visible.
- SCIM, access profiles, business units, and audit logs are independently feature-flagged; turning off a flag hides UI and rejects APIs even if grants exist.
- End users cannot access governance pages unless explicitly granted (unusual).

---

## 3. Prompt Repository

### Purpose / business value

The Prompt Repository gives organizations a **curated library** of approved prompts—versioned, searchable, and shareable—so application teams and end users draw from consistent, compliant templates instead of ad-hoc strings. It integrates with the prompts plugin in the gateway request path and supports folder organization and per-user repository scoping for large enterprises.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Role | Access |
| --- | --- |
| **user** | Always has `prompt-repository` section; may be limited to **allowed prompt repos** list on their user record |
| **sub_admin** | Visible when `prompt-repository` or parent grant is in Workspace Access; RBAC *PromptRepository* for edit |
| **admin** | Full access by default |

RBAC operations typically include view/create/update/delete on prompts and folders.

### UI paths

| Area | Path |
| --- | --- |
| Prompt Repository | `/workspace/prompt-repo` |

### Capabilities & key settings (complete)

- **Folders and prompts**: hierarchical organization with create, rename, move, delete (subject to RBAC).
- **Prompt content**: store system/user template text, metadata, and tags for discovery.
- **Files attachment dialog**: associate auxiliary files with repository entries where enabled in UI.
- **Runtime resolution**: built-in **prompts** plugin (always-on) can inject repository content into governed inference requests based on configuration.
- **Per-user scoping**: admins assign `allowed_prompt_repos` on users to restrict which repository IDs appear.
- **Cache reload**: user lifecycle hooks can reload prompt plugin caches after provisioning changes.

### Related behaviors

- Feature flag `section.prompt-repository` can disable the section platform-wide.
- Default post-login path for **user** role is `/workspace/prompt-repo`.
- Prompt changes may affect Browser AI and connector flows that reference repository IDs.

### Limitations / notes

- Users always see Prompt Repository in Workspace Access UI as checked and non-optional—this is intentional product policy.
- If the section flag is off, APIs and UI hide the repository even for users.

---

## 4. Skills Repository

### Purpose / business value

Skills Repository stores **agent skill definitions** (structured instructions and assets) centrally so Cursor-style or gateway-mediated agents load consistent capabilities from the workspace instead of from local ungoverned files. This supports standardization, review, and Git-backed workflows where integrated.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Role | Access |
| --- | --- |
| **admin / sub_admin** | Full management when `skills-repository` granted and RBAC allows |
| **user** | Typically read-only or no access unless explicitly granted the section |

### UI paths

| Area | Path |
| --- | --- |
| Skills Repository | `/workspace/skills-repo` |

### Capabilities & key settings (complete)

- Upload, edit, and delete **skill** packages and metadata stored in workspace configuration store.
- **Reserved name validation** and routing integration for Git smart HTTP where skills sync from repositories is configured.
- Serve skills to authorized clients through gateway APIs aligned with product skill consumption patterns.

### Related behaviors

- Gated by `section.skills-repository`.
- Complements Prompt Repository: prompts are conversational templates; skills are procedural agent capabilities.

### Limitations / notes

- Skill consumption depends on client integration (IDE/agent) supporting workspace skill URLs.
- Large skill artifacts may require performance tuning and caching settings (Platform Settings).

---

## 5. Observability & Analytics

### Purpose / business value

Observability turns gateway traffic into **actionable insight**: latency, cost, errors, model mix, MCP tool usage, and connector health. Operators detect regressions after routing changes, prove compliance with retention policies, and feed FinOps with token and spend analytics.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Child area | Grant key | RBAC |
| --- | --- | --- |
| Dashboard | `observability` or `observability/dashboard` | *Observability* view |
| LLM Logs | `observability/llm-logs` | *Logs* |
| MCP Logs | `observability/mcp-logs` | *MCPLogs* |
| Connectors | `observability/connectors` | *Connectors* |
| Logs Settings | `observability/logs-settings` | *Logging* update |

### UI paths

| Area | Path |
| --- | --- |
| Dashboard | `/workspace/dashboard` |
| LLM Logs | `/workspace/logs` |
| MCP Logs | `/workspace/mcp-logs` |
| Connectors | `/workspace/observability` |
| Logs Settings | `/workspace/config/logging` |

### Capabilities & key settings (complete)

#### Dashboard

- Aggregated KPIs: request volume, token usage, cost estimates, error rates, top models, and time-series charts.
- Filters by time range, virtual key, team, model, and status.

#### LLM Logs

- Request/response metadata for governed inference (prompt hashes, model, latency, status, governance IDs).
- Drill-down for troubleshooting provider failures and guardrail blocks.

#### MCP Logs

- Tool invocations across MCP Gateway: server, tool name, duration, errors, session correlation.

#### Connectors

- Health and configuration overview for observability **connectors** plugin (always-on) exporting to external systems (webhooks, SIEM, metrics backends—per deployment configuration).

#### Logs Settings

- Retention, sampling, PII redaction toggles, and storage parameters for logstore.
- Control verbosity and whether bodies vs metadata are persisted.

### Related behaviors

- **Logging** plugin is built-in and always-on; disabling observability via feature flag hides UI but does not stop minimal operational logging unless separately configured.
- Browser AI prompt/search logs are managed under Browser AI tabs but may correlate with LLM logs via shared IDs where integrated.
- Pricing displays depend on **Models → Pricing** configuration.

### Limitations / notes

- High-cardinality deployments should tune retention and sampling in Logs Settings to control storage cost.
- `section.observability` off hides all child areas and rejects related APIs.

---

## 6. Models & Routing

### Purpose / business value

Models & Routing is the **control plane for intelligence**: connect providers, curate the model catalog, enforce budgets, route requests by complexity or CEL rules, protect availability with circuit breakers, and override pricing for showback/chargeback. Adaptive Routing adds closed-loop optimization based on observed performance and cost.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Child area | Grant key |
| --- | --- |
| Model Providers | `models` or `models/model-providers` |
| Model Catalog | `models/model-catalog` |
| Budgets & Limits | `models/budgets-limits` |
| Complexity Router | `models/complexity-router` |
| Routing Rules | `models/routing-rules` |
| Circuit Breaker | `models/circuit-breaker` |
| Pricing Overrides | `models/pricing-overrides` |
| Model Settings | `models/model-settings` |
| Adaptive Routing | `adaptive-routing` (separate section) |

### UI paths

| Area | Path |
| --- | --- |
| Model Providers | `/workspace/providers` |
| Model Catalog | `/workspace/model-catalog` |
| Budgets & Limits | `/workspace/model-limits` |
| Complexity Router | `/workspace/complexity-router` |
| Routing Rules | `/workspace/routing-rules` |
| Circuit Breaker | `/workspace/circuit-breaker` |
| Pricing Overrides | `/workspace/custom-pricing/overrides` |
| Model Settings | `/workspace/custom-pricing` |
| Adaptive Routing Dashboard | `/workspace/adaptive-routing` |
| Adaptive Routing Settings | `/workspace/adaptive-routing/settings` |

### Capabilities & key settings (complete)

#### Model Providers

- Configure upstream LLM providers (OpenAI-compatible, Anthropic, Azure, Bedrock, local OpenAI-compatible endpoints, etc.).
- Store API keys as secrets; health-check and balance across multiple credentials.

#### Model Catalog

- Enable/disable models per provider; set display names, context limits, and capability flags exposed to clients.

#### Budgets & Limits

- Global and per-entity budgets (virtual key, user, team) with token or cost ceilings; soft/hard enforcement behaviors tied to governance meters.

#### Complexity Router

- Classify incoming requests (lightweight vs heavy) and route to economical vs capable models using router configuration and thresholds.

#### Routing Rules (CEL)

- **Common Expression Language** rules for request-time model selection based on headers, metadata, virtual key, time, or payload attributes.

#### Circuit Breaker

- Automatically shed traffic to unhealthy provider/model combinations; cooldown and half-open retry semantics.

#### Pricing Overrides / Model Settings

- Define custom per-model unit pricing for analytics when provider invoices differ from defaults; override hierarchies for FinOps accuracy.

#### Adaptive Routing

- Dashboard: live view of routing decisions, savings, and SLA impact.
- Settings: goals (cost vs quality), exploration rate, and constraints paired with observability feedback loops.
- Feature flag `section.adaptive-routing`.

### Related behaviors

- **model-catalog-resolver** plugin (always-on) participates in catalog resolution at inference.
- Guardrails and plugins run after model selection in the plugin chain order.
- Feature flag `section.models` gates the entire models menu family except Adaptive Routing (separate flag).

### Limitations / notes

- Misconfigured CEL rules can drop requests; test in staging with shadow traffic.
- Circuit breaker trips appear as user-visible errors—monitor dashboards during provider outages.
- Path matching treats `/workspace/custom-pricing/overrides` distinctly from `/workspace/custom-pricing` to avoid grant misrouting.

---

## 7. MCP Gateway

### Purpose / business value

The MCP Gateway operationalizes **Model Context Protocol** servers as managed enterprise tools: register catalogs, install from library templates, group tools for least privilege, track OAuth sessions, and apply gateway-level auth and rate policies. It lets AI clients use tools without exposing raw server credentials to every user.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Child area | Grant key |
| --- | --- |
| MCP Catalog | `mcp-gateway` or `mcp-gateway/mcp-catalog` |
| MCP Library | `mcp-gateway/mcp-library` |
| Tool Groups | `mcp-gateway/tool-groups` |
| Auth Sessions | `mcp-gateway/auth-sessions` |
| OAuth Grants | `mcp-gateway/oauth-grants` |
| MCP Settings | `mcp-gateway/mcp-settings` |

End users may complete **per-user OAuth** flows when installing library servers that require individual consent, if admins permit.

### UI paths

| Area | Path |
| --- | --- |
| MCP Catalog | `/workspace/mcp-registry` |
| MCP Library | `/workspace/mcp-registry/library` |
| Tool Groups | `/workspace/mcp-tool-groups` |
| Auth Sessions | `/workspace/mcp-sessions` |
| OAuth Grants | `/workspace/oauth-grants` |
| MCP Settings | `/workspace/mcp-settings` |
| OAuth callback (public) | `/workspace/oauth`, `/workspace/mcp-sessions/auth*` |

Legacy `/workspace/mcp-gateway` redirects to MCP Catalog.

### Capabilities & key settings (complete)

#### MCP Catalog

- Register MCP servers (stdio, HTTP/SSE) with command, args, env secrets, headers, and transport options.
- Enable/disable servers; view live status and recent errors.

#### MCP Library

- Install curated templates with guided forms for OAuth (authorize URL, token URL, client ID, redirect URI, dynamic registration URL).
- Supports RFC 7591 dynamic client registration when provider publishes `registration_endpoint`.

#### Tool Groups

- Bundle tools into named groups; assign groups to virtual keys or roles for least-privilege tool exposure.

#### Auth Sessions

- View and revoke active MCP auth sessions; troubleshoot user-specific tool failures.
- Optional **anonymous session** modes controlled in MCP Settings (generally disabled in production).

#### OAuth Grants

- Inventory issued OAuth grants per user and server; revoke to force re-consent.

#### MCP Settings

- Global MCP behavior: default auth mode (headers vs OAuth), session TTL, whether inference may use MCP without dashboard session, tool timeout caps, and OAuth hardening options.

### Related behaviors

- MCP traffic appears in **MCP Logs** and Observability dashboards.
- Feature flag `section.mcp-gateway` controls section availability.
- Duplicate server names may trigger install lockouts until resolved (administrative escape hatch documented in server handlers).

### Limitations / notes

- OAuth providers without dynamic registration require manual client ID/secret creation in the vendor console.
- Public OAuth callback routes are intentionally reachable without sidebar grants but still validate state tokens.

---

## 8. Guardrails & Clustering

### Purpose / business value

Guardrails enforce **safety and compliance policies** on prompts and responses (PII, toxicity, jailbreak patterns, custom regex, external classifier providers). Cluster configuration supports **multi-node** deployments with load-aware routing and high availability for large enterprise footprints.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Child area | Grant key |
| --- | --- |
| Rules | `guardrails` or `guardrails/rules` |
| Rule Providers | `guardrails/providers` |
| Cluster Config | `guardrails/cluster-config` or legacy `cluster-config` |

### UI paths

| Area | Path |
| --- | --- |
| Rules | `/workspace/guardrails/configuration` |
| Rule Providers | `/workspace/guardrails/providers` |
| Cluster Config | `/workspace/cluster` |

### Capabilities & key settings (complete)

#### Rules

- Define guardrail pipelines: input/output stages, block vs log vs anonymize actions.
- Order rules and set severity; attach to global default or per virtual key routes via plugin config.

#### Rule Providers

- Integrate third-party moderation/classification APIs with failover and API keys.
- Map provider responses to gateway decisions.

#### Cluster Config

- Configure node registry, health checks, load balancer affinity, and HA failover parameters (`section.cluster` / `section.guardrails`).
- Legacy grants using top-level `cluster-config` still unlock cluster navigation under Guardrails.

### Related behaviors

- **guardrails** plugin is always-on in the gateway process; disabling the UI section does not remove enforcement unless rules are emptied and plugin config disables checks.
- Guardrail blocks surface in LLM Logs with explicit statuses.
- Browser AI **Guard Rules** are separate browser-side policies (see Chapter 9) but may align with the same organizational standards.

### Limitations / notes

- External providers add latency; use Performance Tuning and circuit breaking where needed.
- Cluster features require infrastructure outside single-node compose installs.

---

## 9. Browser AI

### Purpose / business value

Browser AI extends YP-Raksha protection to **employee browsers and desktop AI applications**: monitor and govern interactions with public AI websites (ChatGPT, Claude, Gemini, etc.) and native AI apps through a managed **YP_Raksha Guard** agent and browser extension. Security teams gain prompt visibility, data-loss prevention style rules, agent inventory, and telemetry without blocking productivity outright.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Child tab | Grant key |
| --- | --- |
| Overview | `browser-ai` or `browser-ai/overview` |
| Target Websites | `browser-ai/targets` |
| Target Apps | `browser-ai/target-apps` |
| Guard Rules | `browser-ai/rules` |
| Prompt Logs | `browser-ai/logs` |
| Search Logs | `browser-ai/search-logs` |
| Guard Agents | `browser-ai/agents` |
| Guard Insights | `browser-ai/telemetry` |
| Setup | `browser-ai/setup` |
| Browser Settings | `browser-ai/settings` |

Legacy grant `observability/browser-ai` normalizes to `browser-ai`. RBAC resources cover browser AI configuration and log export where assigned.

**Scoping**: Browser AI policies can target URL patterns, desktop app binaries, organizational units via agent enrollment, and identity correlation (primary Guard user email vs secondary Chrome/AI login emails).

### UI paths

All primary navigation uses a single route with tab query parameters:

`/workspace/browser-ai?tab=overview|targets|target-apps|rules|logs|search-logs|agents|telemetry|setup|settings`

### Capabilities & key settings (complete)

#### Overview

- Posture summary: active agents, blocked/allowed events, top targets, license seat utilization, and quick links to setup.

#### Target Websites

- Define **URL patterns** (domains, paths) where the extension injects governance hooks.
- Enable or disable monitoring per target; associate default guard rule sets.

#### Target Apps (desktop AI apps)

- Register **desktop applications** (Electron/native clients) the Guard agent watches via OS-level integrations.
- Package-specific hooks for major AI clients as provided in release channels.

#### Guard Rules

- Browser-side DLP-style policies: block submit, warn, redact, or log when prompts or uploads match patterns (PII, secrets, keywords).
- Map rules to targets; precedence and exceptions per business unit where configured.

#### Prompt Logs

- Capture prompt submissions intercepted by Guard (when `browser.prompt_guard` feature flag enabled).
- If `browser.prompt_guard` is off, prompts forward without storage in Prompt Logs.

#### Search Logs

- Record on-page search queries on governed sites where search instrumentation is active—useful for leakage via search boxes.

#### Guard Agents

- Inventory laptops/desktops running **YP_Raksha** agent or extension; last seen, version, policy bundle, uninstall state.
- Seat enforcement against **browser AI license** limits for new agent registrations.

#### Guard Insights (telemetry)

- Aggregate charts: policy hits, blocks, active users, geographic or OU breakdowns as configured.
- Export or connect to SIEM via platform logging integrations.

#### Setup

- Distribution artifacts: macOS universal app, Windows installer (`/VERYSILENT` enterprise flags), portable executable, browser extension sideload instructions, MDM deployment guidance.
- Company config payload the agent pulls on enroll.

#### Browser Settings

- Global toggles: default policy mode, update channel, extension vs agent precedence, file upload scanning (`browser.file_scan` flag), telemetry opt-in/out, identity binding rules.

### Related behaviors

- Feature flags: `section.browser-ai`, `browser.prompt_guard`, `browser.file_scan` (see Chapter 12).
- Identity model: **Primary** = Guard dashboard user email; **Secondary** = Chrome profile / AI site login emails for correlation.
- Public signup and agent enroll respect **PRODUCT_USER_LIMIT** and browser seat licensing errors with vendor contact messaging.
- Prompt/file events may be omitted entirely when respective browser.* flags are disabled (fail-open forward behavior).

### Limitations / notes

- Browser AI requires endpoint software deployment; web-only gateway installs do not replace agents.
- macOS/Windows releases are platform-specific; verify CPU architecture packages in Setup.
- File scan and prompt guard off modes improve privacy/minimal logging but reduce forensic value—document choices for legal/compliance stakeholders.
- Sub-admins need explicit `browser-ai` grants; it is no longer nested under Observability in new configurations.

---

## 10. Plugins

### Purpose / business value

Plugins are the gateway’s **extensibility layer**: hook into the inference pipeline for governance, logging, transformations, and custom enterprise logic. YP-Raksha ships built-ins that always participate in the runtime, plus optional custom shared objects (`.so`) whose order determines execution sequence.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Role | Access |
| --- | --- |
| **admin / sub_admin** | `plugins` section; RBAC *Plugins* create/update for custom plugins |
| **user** | No access |

### UI paths

| Area | Path |
| --- | --- |
| Plugins | `/workspace/plugins` |

### Capabilities & key settings (complete)

#### Built-in always-on plugins

The console displays these as running inside the gateway process; they cannot be disabled from the UI:

| Plugin | Role |
| --- | --- |
| `governance` | Meters, budgets, virtual key validation |
| `logging` | Observability log emission |
| `prompts` | Prompt repository resolution |
| `guardrails` | Policy enforcement |
| `connectors` | External observability connectors |
| `compat` | API compatibility shims |
| `model-catalog-resolver` | Catalog resolution |

#### Custom plugins

- Upload/load **custom `.so`** plugins with JSON configuration per plugin.
- **Enable/disable** toggles persist configuration; disabled plugins show grey status even if previously loaded until restart/reload cycles complete.
- **Plugin order** editor (`PluginSequenceSheet`) defines pipeline ordering relative to built-ins and other customs.
- View runtime status: `active`, `disabled`, `error` with recent logs in UI.
- Add new plugin wizard validates name collisions and config schema.

### Related behaviors

- Feature flag `section.plugins` gates the Plugins page and management APIs.
- Ordering changes affect all traffic—schedule changes during maintenance windows.
- Failed custom plugins report `error` status without crashing the gateway (built-ins remain active).

### Limitations / notes

- Custom `.so` must match gateway OS/arch and ABI; test in staging before production rollout.
- Built-ins cannot be reordered out of the process; only custom plugins participate in user-defined sequencing among customs.

---

## 11. Platform Settings

### Purpose / business value

Platform Settings centralize **cross-cutting runtime configuration**: branding/client behavior, API compatibility modes, caching strategy, security hardening, egress proxy, static API keys, performance knobs, and experimental/feature toggles. Changes here affect every workspace section and all inference/MCP traffic patterns.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Child area | Grant key | Notes |
| --- | --- | --- |
| Client Settings | `settings` or `settings/client-settings` | **Settings section is never feature-flagged off** |
| Compatibility | `settings/compatibility` | |
| Caching | `settings/caching` | |
| Security | `settings/security` | |
| Proxy | `settings/proxy` | |
| API Keys | `settings/api-keys` | |
| Performance Tuning | `settings/performance-tuning` | |
| Feature Flags | `settings/feature-flags` | |

Sub-admins require both **settings** Workspace Access and RBAC on *Settings* / *Security* / *FeatureFlags* as appropriate.

### UI paths

| Area | Path |
| --- | --- |
| Client Settings | `/workspace/config/client-settings` |
| Compatibility | `/workspace/config/compatibility` |
| Caching | `/workspace/config/caching` |
| Security | `/workspace/config/security` |
| Proxy | `/workspace/config/proxy` |
| API Keys | `/workspace/config/api-keys` |
| Performance Tuning | `/workspace/config/performance-tuning` |
| Feature Flags | `/workspace/config/feature-flags` |

### Capabilities & key settings (complete)

#### Client Settings

- Product branding hooks, default client identifiers, public URL hints, and workspace UX defaults (within YP-Raksha branding constraints for client delivery).

#### Compatibility

- OpenAI-compatible API quirks, header aliases, streaming behavior, and legacy client support toggles.

#### Caching

- Response cache (`cache.responses` flag) for direct and semantic caching policies, TTLs, and cache key rules.

#### Security

- Dashboard authentication enablement and Super Admin credentials.
- CORS `allowed_origins`, allowed/required headers, route whitelist for unauthenticated access.
- `enforce_auth_on_inference` and `allow_direct_keys`.
- SMTP / Microsoft Outlook for security emails; login and user-create notification toggles.

#### Proxy

- HTTP/HTTPS forward proxy for upstream provider and MCP egress from restricted networks.

#### API Keys

- Manage static gateway API keys separate from virtual keys where deployments use dual authentication modes.

#### Performance Tuning

- Worker pools, timeouts, max body sizes, connection limits, and provider concurrency caps.

#### Feature Flags

- UI to toggle registered flags (see Chapter 12); enterprise-only flags may appear disabled in OSS builds.

**Related dedicated config pages outside Settings parent but operated by same roles:**

- **Logging** (Observability): `/workspace/config/logging`
- **MCP Settings**: `/workspace/mcp-settings`

### Related behaviors

- Security changes may require gateway restart or hot reload depending on field.
- Caching interacts with Models routing and Observability cost charts.
- Proxy misconfiguration surfaces as provider health failures in Model Providers.

### Limitations / notes

- Settings section visibility is not gated by `section.*` flags so operators can recover from mis-flagged installs.
- Secrets display as redacted placeholders; re-save requires providing new secret values when rotating.

---

## 12. Feature Flags & Section Grants

### Purpose / business value

Feature flags let operators **gradually roll out** or **emergency-disable** entire product areas without redeploying binaries. Workspace Access (section grants) complements flags by scoping which admins and users see which areas. Together they implement defense in depth: flags are global; grants are per identity.

### Who can use it (admin / sub_admin / user + RBAC / Workspace Access)

| Mechanism | Who manages | Who affected |
| --- | --- | --- |
| Feature flags (`section.*`, `browser.*`, `cache.*`) | Super Admin / admins with *FeatureFlags* update | All users—menus and APIs hide when off |
| Workspace Access picker | Admins in Governance → Users | `sub_admin`, `user`, custom roles; admin unrestricted when empty |

### UI paths

| Area | Path |
| --- | --- |
| Feature Flags admin | `/workspace/config/feature-flags` |
| Workspace Access picker | Governance → Users → create/edit user (Workspace Access panel) |

### Capabilities & key settings (complete)

#### Built-in `section.*` flags (default **enabled** on fresh install)

| Flag ID | Gated capability |
| --- | --- |
| `section.observability` | Observability section and APIs |
| `section.browser-ai` | Browser AI section |
| `section.models` | Models section |
| `section.mcp-gateway` | MCP Gateway section |
| `section.plugins` | Plugins section |
| `section.governance` | Governance section (core) |
| `section.guardrails` | Guardrails section |
| `section.adaptive-routing` | Adaptive Routing section |
| `section.prompt-repository` | Prompt Repository |
| `section.skills-repository` | Skills Repository |
| `section.cluster` | Cluster Config capabilities |
| `section.scim` | SCIM provisioning |
| `section.audit-logs` | Audit Logs |
| `section.access-profiles` | Access Profiles |
| `section.business-units` | Business Units |

**Settings** (`settings` section key) is **never** gated by a `section.*` flag so operators retain a recovery path.

#### Additional platform flags (examples)

| Flag ID | Effect |
| --- | --- |
| `browser.prompt_guard` | Store/evaluate browser prompts; off = forward without Prompt Logs storage |
| `browser.file_scan` | Scan uploads in Browser AI agents |
| `cache.responses` | Honor Caching settings on inference |

Custom flags may be registered in code with IDs matching `^[a-z0-9]+([._-][a-z0-9]+)*$`; stale DB rows without registration show UI warnings.

#### Workspace Access picker behavior

- Lists **parent sections** and expandable **child items** from the workspace catalog.
- Selecting all children auto-collapses to parent key on save (compact storage).
- Partial child selection stores granular keys like `models/routing-rules`.
- **Admin** with all parents checked stores **empty string** meaning unrestricted.
- **Sub-admin** must have explicit keys; empty means no sections (bootstrap only).
- **User** role: Prompt Repository checkbox is **forced on** and disabled in UI; additional sections optional.
- **Legacy**: `cluster-config` grant maps to cluster item under Guardrails; `observability/browser-ai` maps to `browser-ai`.

**Grant expansion**

- Parent grant adds all child paths.
- Child grant adds only that path; section default route may still load if any child granted.
- Browser AI tabs match on full path including `?tab=` for fine-grained grants.
- Longest-prefix path matching avoids `/workspace/custom-pricing` swallowing `/overrides`.

**API enforcement**

- RBAC middleware checks `SectionRequirementFor` on `/api` routes in addition to resource permissions.
- Feature flag off rejects APIs even if user has grant—flags win globally.

### Related behaviors

- Sidebar hides sections when flag off **or** grant missing.
- `getDefaultPathForSections` sends users to first granted section; users default to Prompt Repository.
- Enterprise-only flags show disabled toggles with Enterprise badge in OSS builds (`IsEnabled` false).

### Limitations / notes

- Turning off `section.governance` can lock out user management—use break-glass Super Admin and config file overrides if needed.
- Grants do not override disabled feature flags.
- Sub-admin partial grants are easy to misconfigure; document intended grant templates per job role (FinOps, Security, MCP admin).

---

## Document control

| Version | Date | Summary |
| --- | --- | --- |
| 1.5 | 2026 | Full client-delivery feature catalog aligned to YP-Raksha workspace sections, RBAC, and feature-flag registry |

For implementation-level API references and deployment guides, use companion documents in the YP-Raksha product pack and architecture deliverables.