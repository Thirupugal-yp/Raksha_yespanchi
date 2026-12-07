<!--
Document: YP-Raksha Technical Document
Product: YP-Raksha
Version: 1.5
Audience: Solution Architects, DevOps, Platform Engineering, Security Engineering
-->

# YP-Raksha Technical Document

**Version 1.5** · Client delivery · YesPanchi

---

## Table of contents

1. [System overview](#1-system-overview)
2. [Architecture](#2-architecture)
3. [Request paths](#3-request-paths)
4. [Authentication, sessions, and RBAC](#4-authentication-sessions-and-rbac)
5. [Plugin lifecycle and extensibility](#5-plugin-lifecycle-and-extensibility)
6. [Data stores and configuration persistence](#6-data-stores-and-configuration-persistence)
7. [Environment and configuration](#7-environment-and-configuration)
8. [Deployment](#8-deployment)
9. [Browser Guard (endpoint agent)](#9-browser-guard-endpoint-agent)
10. [Ports, health checks, logging, and clustering](#10-ports-health-checks-logging-and-clustering)
11. [Security and data flow](#11-security-and-data-flow)
12. [Build and version reference](#12-build-and-version-reference)

---

## 1. System overview

**YP-Raksha** is an enterprise AI gateway and governance platform designed for regulated and on-premises deployments. It unifies access to large language model (LLM) providers, Model Context Protocol (MCP) tool servers, and employee-facing browser or desktop AI applications under a single policy, audit, and routing layer.

The platform comprises:

| Component | Responsibility |
| --- | --- |
| **Admin workspace (UI)** | Web console for governance, guardrails, routing, MCP, observability, Browser AI policies, RBAC, and cluster settings |
| **HTTP gateway** | Primary API entry for OpenAI-compatible REST, WebSocket streaming, session management, and admin APIs |
| **Core orchestration** | Provider fan-out, fallbacks, MCP client lifecycle, and plugin pipeline execution |
| **Framework services** | Authentication, RBAC enforcement, relational persistence, log store, config store, and migrations |
| **Built-in plugins** | Governance, guardrails, logging, prompts, telemetry, OpenTelemetry export, semantic cache, and related extensions |
| **Browser Guard** | Per-endpoint agent (Windows/macOS) with local TLS MitM proxy, PAC server, browser extension pairing, file DLP, and telemetry back to the backend |

Typical deployment places the YP-Raksha backend and database inside the customer network (data center, private cloud, or air-gapped segment). LLM traffic may leave the network only according to configured providers and guardrails. Browser Guard intercepts employee AI usage on laptops without requiring all traffic to traverse a shared datacenter proxy.

**Design goals for v1.5:**

- **Policy-first:** Virtual keys, teams, budgets, routing rules, and DLP apply before upstream calls.
- **Observable by default:** Request logging, analytics, MCP traces, and Browser AI prompt/file audit.
- **Extensible:** Native Go plugins hook PreRequest, PreLLM, and PostLLM phases (plus HTTP transport and MCP hooks).
- **Deploy-flexible:** Docker Compose for production-style stacks; Helm for Kubernetes; SQLite for labs; PostgreSQL as the production Compose default.

---

## 2. Architecture

The full platform architecture diagram is maintained as a single source asset and embedded below for print and PDF pipelines.

![YP-Raksha Full Architecture](../_shared/assets/yp-raksha-architecture.svg)

*Figure 1 — YP-Raksha full architecture (layers, data flows, and Browser Guard integration).*

### Layer legend

| Layer | Code path | Description |
| --- | --- | --- |
| **UI** | `ui/` | React-based admin workspace: login, governance, models, guardrails, MCP, prompts, observability, Browser AI, settings, and RBAC screens. Built artifacts are embedded into the HTTP transport static bundle at deploy time. |
| **Transport** | `transports/gateway-http` | HTTP and WebSocket entrypoint: routing to handlers, middleware (auth, RBAC, CORS), health endpoints, Browser AI APIs, session APIs, and LLM/MCP proxy routes. |
| **Core** | `core/` | Request orchestration, provider registry, fallback chains, streaming, MCP `ClientManager` (connect, health monitors, tool sync), and plugin pipeline invocation. |
| **Framework** | `framework/` | Cross-cutting platform services: auth/session store, RBAC enforcement, `configstore` and `logstore`, database migrations (including cluster advisory locks), encryption helpers, and Browser AI server-side logic. |
| **Plugins** | `plugins/*` | Governance (virtual keys, budgets), guardrails (input/output DLP), logging (async log writer), prompts injection, telemetry counters, OTEL exporters, semantic cache, connectors, and compatibility shims. |
| **Browser Guard** | `apps/browser-guard` | Endpoint DLP agent: local MitM (`mitmproxy`), PAC HTTP server, Chromium/Firefox/Safari extension pairing, file-type prediction and text extraction, rule enforcement, heartbeat, and auto-update against the backend. |

Logical dependency flow: **UI → Transport → Core (+ Plugins) → upstream LLM/MCP**; **Browser Guard → Transport (Browser AI APIs)** for PAC, rules, logs, agent registration, and package distribution.

---

## 3. Request paths

YP-Raksha serves two primary traffic classes. They share the same backend policy engine but differ at the network edge.

### Path A — Client SDK, applications, and REST API

**Sources:** In-process Go SDK, OpenAI-compatible HTTP clients, automation, and internal services presenting a **Virtual Key** or session-backed credentials.

**Flow:**

1. Client sends HTTP(S) or WebSocket request to the YP-Raksha gateway (`APP_PORT`), typically with `Authorization: Bearer <virtual-key>` or session cookie for admin routes.
2. **HTTP transport plugins** (if any) may adjust headers or short-circuit.
3. **PreRequestHook** plugins resolve routing hints (provider, model, fallbacks).
4. **Governance** validates the virtual key, budgets, provider allow-lists, MCP tool allow-lists, and team scope.
5. **Guardrails** evaluate input policies (PII, moderation, custom rules).
6. **PreLLMHook** plugins may transform the request or short-circuit with a synthetic response.
7. **Core** invokes the selected provider (with fallbacks on failure) or **MCP** tool execution path (PreMCP / PostMCP hooks).
8. **PostLLMHook** plugins process output (redaction, logging, metrics).
9. Response returns to the client; **logging** persists audit records asynchronously.

```text
Client SDK / REST
    → gateway-http (auth, RBAC)
    → plugin pipeline (PreRequest → PreLLM)
    → governance + guardrails
    → provider(s) / MCP
    → plugin pipeline (PostLLM)
    → logging / telemetry
    → client response
```

### Path B — Employee browser and desktop AI (Browser Guard)

**Sources:** End-user browsers (ChatGPT, Claude, Gemini, etc.), configured target websites, search engines, and optional desktop IDE HTTP proxy when enabled.

**Flow:**

1. **YP-Raksha Guard** runs on the laptop (EXE on Windows, app bundle on macOS). It starts a **local MitM** listener (`GATEWAY_PROXY_ADDR`, e.g. `127.0.0.1:18103`) and a **PAC/health** server (`PAC_HTTP_HOST` / `PAC_HTTP_PORT`).
2. Browser traffic matching PAC rules is steered to the local proxy (modes: `targets` for admin-listed sites + search engines, or `all` for broader coverage per `GATEWAY_PAC_ROUTE_MODE`).
3. MitM scripts classify AI endpoints, capture prompts and responses where policy applies, and run **file upload DLP** (type prediction, text extraction, rule match).
4. The **browser extension** pairs with the agent for target-site attribution; `GATEWAY_REQUIRE_BROWSER_EXTENSION=1` can require a live extension on target AI pages.
5. Guard posts intercepts, heartbeats, file decisions, and telemetry to backend **Browser AI** APIs (`/api/browser-ai/*`) authenticated with `GATEWAY_GUARD_SECRET`.
6. Admins configure targets, DLP rules, and prompt policies in the UI; changes sync to agents on rebuild/publish or auto-update.

```text
Employee browser / desktop app
    → PAC → local Guard MitM (GATEWAY_PROXY_ADDR)
    → extension pairing (optional enforcement)
    → file DLP + prompt capture
    → YP-Raksha backend (rules, logs, dashboards)
```

**Optional Path B variant — shared network proxy:** For lab or office PAC/GPO scenarios, Docker Compose profile `network-proxy` runs a centralized `mitmdump` container. PAC URL form: `https://<SERVER_DOMAIN>/api/browser-ai/pac?proxy=<host>:<PROXY_PORT>`. Production employee path remains **per-laptop Guard EXE** in most enterprises.

---

## 4. Authentication, sessions, and RBAC

### Admin and workspace authentication

YP-Raksha supports email/password login (and enterprise integrations where configured). Successful login establishes a **server-side session** (cookie-based for the UI). Sensitive operations require an authenticated session; API routes enforce RBAC before handler execution.

Environment bootstrap creates an initial administrator (`ADMIN_EMAIL` / `ADMIN_PASSWORD` in `.env` — must be rotated after first login). Password reset flows use `PASSWORD_RESET_SECRET` or fall back to `GATEWAY_ENCRYPTION_KEY` when configured (minimum length requirements apply).

### Built-in roles

| Role | Scope |
| --- | --- |
| **admin** | Full workspace access: all governance, guardrails, MCP, Browser AI, cluster configuration, user management, and RBAC assignment |
| **sub_admin** | Elevated operator role with configurable section grants; unrestricted across many billing, virtual key, and prompt areas when granted; user management and RBAC screens available when permitted |
| **user** | Standard workspace user; access limited to RBAC grants (per-section and per-resource) |

Custom roles can be defined in the RBAC UI with fine-grained grants mapped to API paths (models, governance, guardrails, observability, Browser AI logs, cluster config, etc.).

### RBAC enforcement model

- Middleware resolves the session user and role.
- **Section grants** gate UI navigation and corresponding REST paths (e.g. `guardrails/cluster-config` for `/api/cluster/*`).
- Virtual key and team scoping further restricts data visible to non-admin users.
- Browser AI administration is restricted to roles with explicit Browser AI or admin/sub_admin privileges.

### Virtual keys (API clients)

Programmatic clients authenticate with **Virtual Keys** (governance objects), not human sessions. Keys carry provider configs, model allow-lists, MCP tool allow-lists, rate limits, and budget linkage. In **v1.5.0+**, empty allow-list arrays mean **deny all** unless config version `1` compatibility mode is enabled (see §6).

---

## 5. Plugin lifecycle and extensibility

Plugins implement typed interfaces in `core/schemas` and register in gateway configuration. Execution order is deterministic.

### LLM request pipeline (summary)

| Phase | Frequency | Order | Purpose |
| --- | --- | --- | --- |
| `HTTPTransportPreHook` | Once per HTTP request | Registration order | Header/body interception, early reject |
| **PreRequestHook** | Once per request | Registration order | Canonical routing: provider, model, fallbacks, committed mutations |
| **PreLLMHook** | Per attempt (primary + each fallback) | Registration order | Transform, cache lookup, short-circuit synthetic responses |
| Provider / MCP call | — | — | Upstream execution |
| **PostLLMHook** | Per attempt | Reverse of Pre hooks | Output guardrails, logging, metrics; may recover or fail responses |
| `HTTPTransportPostHook` | Once per HTTP request | Reverse order | Response shaping at transport layer |

**PreRequestHook** errors are non-blocking (logged as warnings). **PreLLMHook** may return `LLMPluginShortCircuit` to skip the provider. **PostLLMHook** receives both response and error pointers and may clear errors or invalidate responses.

### MCP pipeline

- **PreMCPHook** / **PostMCPHook** wrap tool listing and execution.
- Optional **MCPConnectionPlugin** handles connect-time transport setup.

### Shipped built-in plugins (`plugins/*`)

| Plugin | Role |
| --- | --- |
| **governance** | Virtual keys, budgets, usage enforcement |
| **guardrails** | Input/output DLP and moderation |
| **logging** | Async request log persistence (PreLLM stores pending; PostLLM completes) |
| **prompts** | Prompt repository injection |
| **telemetry** | In-process counters and active request tracking |
| **otel** | OpenTelemetry export |
| **semanticcache** | Semantic response cache |
| **connectors**, **modelcatalogresolver**, **compat**, **mocker**, **maxim**, **jsonparser** | Integrations, catalog resolution, testing, and parsing utilities |

Customers may add native `.so` plugins using the same hook contracts.

---

## 6. Data stores and configuration persistence

### Relational database

YP-Raksha uses GORM with automatic migrations at startup. Supported engines:

| Engine | `DB_TYPE` | Notes |
| --- | --- | --- |
| PostgreSQL | `postgres` | **Default in root `docker-compose.yml` production path** |
| SQLite | `sqlite` | Zero-dependency local dev; single-file DB |
| MySQL / MariaDB | `mysql` / `mariadb` | Enterprise DB option |
| Oracle | `oracle` | Service name / PDB supported |
| SQL Server | `sqlserver` | Microsoft SQL Server |

Connection parameters (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SSL_MODE`) are supplied via `.env`. Cluster migrations use database **advisory locks** to serialize schema changes across nodes.

**Stores in the relational tier include:** users and sessions, governance entities (virtual keys, teams, budgets), guardrail definitions, MCP registrations, prompt metadata, Browser AI targets and intercept logs, RBAC grants, and client configuration rows.

### Configuration store (`config.json`)

Runtime gateway configuration (providers, plugins, routing, governance snapshots) is persisted under the application data directory (default mount `./data` in Compose). Atomic rename semantics apply — do not bind-mount a single file over `/app/data/config.json` while the process writes.

### Log store

High-volume LLM and MCP audit entries are written through the logging plugin to the log store backing tables (same DB or dedicated settings per deployment). Browser AI intercepts and file DLP outcomes are stored via framework logstore modules.

### v1.5.0+ allow-list semantics

In **v1.5.0 and later**, empty arrays in allow-list fields mean **deny all** (secure default). This applies to provider model lists, virtual-key provider configs, MCP tool allow-lists, and related governance fields.

To preserve **v1.4.x** behavior (`[]` meant allow all), set `version: 1` in `config.json`. The loader runs `applyV1Compat`, expanding empty lists to explicit `["*"]` or `AllowAllKeys: true` as documented in the gateway config module.

---

## 7. Environment and configuration

### Single source of truth: `.env`

All deployment-specific values live in the repository root **`.env`** file (never committed). Copy from `.env.example` and customize.

**Synchronization:** After editing `.env`, run:

```bash
make configure
# or: python configure_env.py --sync-only   # configs only, no rebuild
# or: python configure_env.py              # sync + Guard packages + Go rebuild
```

`configure_env.py` propagates domains, ports, proxy addresses, and secrets into Guard JSON configs, extension sources, release artifacts, and validates health endpoints.

### Essential variables (illustrative placeholders only)

| Variable | Purpose |
| --- | --- |
| `SERVER_DOMAIN` | Public HTTPS origin for UI links, PAC URLs, and Guard backend URL (e.g. `https://yp-raksha.customer.internal`) |
| `APP_PORT` | Gateway HTTP listen port (host and container) |
| `APP_HOST` | Bind address (typically `0.0.0.0` in containers) |
| `UI_PORT` | Optional separate UI dev port; production UI is baked into gateway static assets |
| `GATEWAY_BACKEND_URL` | Backend URL for UI dev and agents when different from `SERVER_DOMAIN` |
| `GATEWAY_GUARD_SECRET` | Shared secret for Browser Guard agent API authentication (**generate locally; minimum 32 random bytes**) |
| `GATEWAY_GUARD_REQUIRE_SECRET` | Enforce secret on agent endpoints (recommended `1`) |
| `GATEWAY_PROXY_ADDR` | Laptop Guard local MitM `host:port` (e.g. `127.0.0.1:18103`) |
| `PAC_HTTP_HOST` | Guard PAC/health bind host on laptop (not `0.0.0.0` for employee agents) |
| `PAC_HTTP_PORT` | Guard PAC HTTP port |
| `PROXY_PORT` | Docker **network-proxy** profile mitmdump port (not laptop MitM) |
| `GATEWAY_PAC_ROUTE_MODE` | `targets` (safest) or `all` (broader proxy coverage) |
| `GATEWAY_REQUIRE_BROWSER_EXTENSION` | `1` = require live extension on target AI navigations |
| `GATEWAY_ENCRYPTION_KEY` | Encryption for at-rest secrets and optional password-reset fallback |
| `DB_TYPE`, `DB_*` | Database engine and credentials |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Bootstrap administrator |

**Security note:** Documentation uses placeholders only. Production secrets must be generated on customer infrastructure and rotated per policy.

### Branding and product copy

Optional white-label keys include `GATEWAY_BRAND_NAME`, `GATEWAY_PRODUCT_NAME`, `GATEWAY_COMPANY_NAME`, and related footer/logo variables — all sourced from `.env` at UI build time.

---

## 8. Deployment

### Docker Compose (recommended on-prem baseline)

From the repository root:

```bash
cp .env.example .env
# edit .env — set SERVER_DOMAIN, ports, DB, GATEWAY_GUARD_SECRET, admin credentials
docker compose up -d --build
```

**Services:**

- **`gateway_tech`** — Main YP-Raksha image (`deploy/docker/Dockerfile.local`), mounts `./data`, `./configs`, and Browser Guard release/proxy/agent trees for publish workflows.
- **`gateway_browser_ai_proxy`** — Optional; enable with  
  `docker compose --profile network-proxy up -d gateway_browser_ai_proxy`

Compose project name defaults via `COMPOSE_PROJECT_NAME` to avoid network issues on paths with spaces.

**Health:** Container healthcheck probes `http://127.0.0.1:${APP_PORT}/health`.

Volumes:

| Mount | Use |
| --- | --- |
| `./data` | Database files (SQLite) or app data; `config.json` |
| `./configs` | Additional config bundles |
| `./apps/browser-guard/release` | Published Guard installers served to endpoints |

### Kubernetes / Helm (high level)

Chart location: `deploy/helm/gateway/`.

| Area | Guidance |
| --- | --- |
| **Image** | Set `image.repository` and `image.tag` to customer registry mirrors |
| **Replicas** | `replicaCount` > 1 when clustering enabled |
| **Ingress** | Terminate TLS at ingress; forward to Service port |
| **Secrets** | Map `GATEWAY_GUARD_SECRET`, DB credentials, and `GATEWAY_ENCRYPTION_KEY` via Kubernetes Secrets |
| **Persistence** | PVC for `/app/data` when not using external DB only |
| **Clustering** | Enable `gateway.cluster` settings for multi-node config sync and peer discovery (Kubernetes discovery RBAC templates included when `gateway.cluster.discovery.type=kubernetes`) |
| **Probes** | HTTP GET `/health` and `/api/health` for liveness/readiness |

Helm chart `appVersion` tracks the YP-Raksha application release line (1.5.x); chart `version` is packaging revision.

### Browser Guard distribution

Run `make configure` or Browser AI → **Setup → Configure** in the UI to sync Guard configs and publish Windows/macOS packages under `apps/browser-guard/release/`. Endpoints install **YP_Raksha_Setup.exe** or macOS **Install_YP_Raksha.command**; agents register against `SERVER_DOMAIN` with `GATEWAY_GUARD_SECRET`.

---

## 9. Browser Guard (endpoint agent)

### Components

| Piece | Function |
| --- | --- |
| **Desktop agent** | Process supervisor: MitM, PAC server, extension force-install, auto-update, heartbeat |
| **Local MitM** | `mitmproxy`/`mitmdump` derived runtime; TLS interception with enterprise CA trust (Trust Certificate workflow on macOS) |
| **PAC server** | Serves PAC from laptop; backend canonical PAC at `/api/browser-ai/pac` |
| **Browser extension** | Chromium MV3, Firefox XPI, Safari — pairs with local agent for target attribution |
| **Proxy scripts** | Python rule engine: AI host catalog, prompt logging, file intercept hooks |

### MitM and PAC

- Employee machines bind MitM to `GATEWAY_PROXY_ADDR`.
- PAC listens on `PAC_HTTP_HOST:PAC_HTTP_PORT` with optional probe lists (`GATEWAY_GUARD_PROBE_ADDRS`).
- `GATEWAY_PAC_ROUTE_MODE` controls whether only admin **Target Websites** and search engines use the proxy, or all public hosts (`all`).
- `GATEWAY_DESKTOP_HTTP_PROXY` optionally arms system HTTP proxy for desktop IDE traffic when MitM port is live.

### Extension pairing

- `GATEWAY_REQUIRE_BROWSER_EXTENSION=1` blocks target AI page navigations without a paired extension (non-target sites unaffected).
- `GATEWAY_EXTENSION_PAIR_GRACE_SEC` allows a grace window after agent start during force-install.
- Extension communicates with the local agent; agent uploads policy outcomes to the backend.

### File DLP (high level)

On file upload to supported AI web UIs:

1. **Intercept** in MitM/extension path.
2. **Predict** file type and extract text (PDF, Office, images with OCR paths per catalog).
3. **Match** admin-defined DLP and dynamic rules on extracted text.
4. **Enforce** allow, block, or log actions; persist decision and artifact metadata to Browser AI log store.

See internal flow reference `apps/browser-guard/docs/file_predict_flow.md` for engineering detail.

### Agent telemetry

Agents send version, hostname, reachability probes (`GATEWAY_AGENT_REACHABILITY_PORTS` optional), MitM health, extension state, and intercept batches to `/api/browser-ai/*`. User-Agent includes Guard version for update compatibility checks.

---

## 10. Ports, health checks, logging, and clustering

### Port matrix (typical — all customer-defined in `.env`)

| Port / address | Owner | Purpose |
| --- | --- | --- |
| `APP_PORT` | YP-Raksha backend | REST, WebSocket, UI static, admin APIs |
| `UI_PORT` | Dev Vite server | Local UI development only |
| `GATEWAY_PROXY_ADDR` | Guard laptop | Local MitM |
| `PAC_HTTP_PORT` | Guard laptop | PAC + local health |
| `PROXY_PORT` | Compose network-proxy | Shared mitmdump (profile) |
| `MITM_WEB_PORT` | Dev tooling | mitmweb UI for local debugging |

No hardcoded production ports exist in code; missing `.env` values fail fast at configure or compose startup.

### Health endpoints

| Path | Use |
| --- | --- |
| `GET /health` | Liveness (Compose healthcheck, load balancers) |
| `GET /api/health` | Same payload for API clients |
| `GET /api/governance/debug/health` | Diagnostics |

Health responses reflect process readiness; optional DB ping behavior is configurable (`disable_db_pings_in_health` client setting).

### Logging

| Setting | Behavior |
| --- | --- |
| `LOG_LEVEL` | `debug`, `info`, `warn`, `error` |
| `LOG_STYLE` | `json` structured (default in Compose) or text |

Request logging plugin writes asynchronously to reduce hot-path latency. HTTP middleware skips high-frequency noise paths such as `/health`.

### Clustering

Multi-node deployments replicate shared configuration and guardrail state via cluster APIs (`/api/cluster/*`). Migration advisory locks prevent concurrent schema upgrades. Kubernetes deployments may enable pod-discovery RBAC for peer mesh. Cluster configuration is admin-gated under RBAC section `guardrails/cluster-config`.

---

## 11. Security and data flow

### On-premises friendly posture

- **Data residency:** Governance, logs, and Browser AI intercept metadata reside in customer-chosen databases and volumes.
- **Egress control:** Only configured LLM/MCP upstream URLs receive prompt payloads; routing and guardrails apply before egress.
- **Endpoint DLP:** Sensitive file content analysis runs on the laptop Guard; extracted text and decisions are sent to the backend according to admin policy (minimize retention via operational settings).
- **Secrets:** Virtual key material, `GATEWAY_GUARD_SECRET`, and encryption keys remain customer-operated; never embed real secrets in documentation or images.
- **TLS:** Browser Guard installs a local MITM CA; employees must trust enterprise CA distribution (GPO, MDM, or manual trust scripts).
- **Agent authentication:** Guard API calls require `GATEWAY_GUARD_SECRET` when enforcement is enabled.
- **Session security:** Admin sessions use HTTP-only cookies; RBAC fails closed on unknown routes.
- **Allow-lists:** v1.5 secure defaults deny when lists are empty, reducing accidental over-permissioning.

### Data flow summary

```text
[Admin UI] ──session──► [YP-Raksha API] ──► [Customer DB]
                                              │
[API clients] ──virtual key──► [Plugins/Governance] ──► [LLM/MCP upstream]
                                              │
[Guard agent] ──shared secret──► [Browser AI APIs] ──► [Customer DB / logs]
```

Air-gapped variants omit public upstream providers and use on-prem models (Ollama, vLLM, Azure private endpoints, etc.) configured in provider settings.

---

## 12. Build and version reference

| Artifact | Version line (this delivery) |
| --- | --- |
| **Client document** | **1.5** |
| **YP-Raksha platform release** | **1.5.x** (aligned with Helm `appVersion`, e.g. 1.5.12) |
| **Core module (`core/`)** | **~1.6.2** (Go module dependency pin) |
| **Built-in plugins (`plugins/*`)** | **~1.6.2** (governance, logging, guardrails, etc.) |
| **Browser Guard agent** | **1.5.x** (e.g. `AGENT_VERSION_BAKED` 1.5.16 in agent config) |
| **Helm chart `appVersion`** | **1.5.x** |
| **Helm chart `version`** | Packaging revision (e.g. 2.1.25) — distinct from application version |
| **Admin UI package (`ui/package.json`)** | **0.1.0** |

Patch levels advance with customer deliverables; refer to the signed release manifest or `apps/browser-guard/agent/agent_config.py` / Helm `Chart.yaml` in the shipped tree for the exact build stamped on media.

---

## Document control

| Field | Value |
| --- | --- |
| Product | YP-Raksha |
| Document | Technical Document |
| Version | 1.5 |
| Audience | Architects, DevOps, Platform Engineering |
| Architecture asset | `docs/product-pack/_shared/assets/yp-raksha-architecture.svg` |

For licensing, media, and sustained engineering support, contact **YesPanchi**.