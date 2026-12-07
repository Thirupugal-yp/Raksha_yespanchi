<!--
Document: YP-Raksha Product Datasheet
Product: YP-Raksha
Version: 1.5
Audience: Sales, Procurement, IT Leadership, Program Management
-->

# YP-Raksha Product Datasheet

**Version 1.5** · Enterprise AI Gateway & Governance · YesPanchi

---

## Table of contents

1. [Product snapshot](#1-product-snapshot)
2. [Key capabilities](#2-key-capabilities)
3. [Platform support matrix](#3-platform-support-matrix)
4. [Security and compliance highlights](#4-security-and-compliance-highlights)
5. [Architecture overview](#5-architecture-overview)
6. [Deployment topologies](#6-deployment-topologies)
7. [Packaging and licensing](#7-packaging-and-licensing)

---

## 1. Product snapshot

### Positioning

**YP-Raksha** is an enterprise-grade **AI gateway and governance platform** for organizations that must control how employees and applications use large language models, MCP tool servers, and browser-based AI services. It delivers a single control plane for policy, routing, audit, and endpoint protection—optimized for **on-premises**, private cloud, and regulated industries.

Where generic API proxies stop at rate limits, YP-Raksha adds **virtual keys**, **budgets**, **guardrails**, **MCP governance**, **full request observability**, and **Browser Guard**—a laptop agent that governs ChatGPT, Claude, Gemini, and other web AI without forcing all user traffic through a datacenter choke point.

### Who it is for

| Buyer / role | Primary value |
| --- | --- |
| **CISO / Risk** | DLP on prompts and file uploads; enforceable policies on browser AI |
| **Platform / AI engineering** | One OpenAI-compatible gateway to many providers and MCP tools |
| **IT operations** | Docker, Kubernetes, and standard databases; no mandatory SaaS control plane |
| **Compliance / audit** | Centralized logs, RBAC, and retention-friendly storage in customer databases |

### What ships in v1.5

- Unified **admin workspace** for governance, models, guardrails, MCP, prompts, and analytics
- **HTTP/WebSocket gateway** with plugin-extensible pipeline
- **Browser Guard** agents for Windows and macOS with local MitM, PAC, extension pairing, and file DLP
- **Docker Compose** production stack and **Helm** chart for Kubernetes
- Document set **Version 1.5** (this datasheet and companion technical document)

---

## 2. Key capabilities

### AI Gateway

- OpenAI-compatible REST and streaming interfaces for applications and automation
- Multi-provider catalog: commercial APIs, private endpoints, and on-prem inference where configured
- Virtual keys with per-key provider, model, and MCP scoping
- Automatic fallbacks and circuit-aware routing for resilience

### Governance

- Organizations, teams, users, and hierarchical **budgets**
- Virtual key lifecycle, rotation, and assignment to teams or customers
- Usage metering tied to governance and observability views
- **v1.5.0+** secure allow-list defaults (empty lists deny) with optional legacy compatibility mode

### Guardrails

- Real-time **input and output** inspection (PII, moderation, custom policies)
- Integration with major moderation and safety providers
- Configurable actions: block, mask, log, or route to safer models
- Cluster-aware guardrail state for multi-node deployments

### Intelligent routing

- CEL-based routing rules and adaptive load balancing across provider keys
- Complexity- or cost-aware model selection when configured
- Pricing tier overrides and six-tier commercial pricing models support

### MCP (Model Context Protocol)

- Central registry of MCP servers (stdio, SSE, and supported transports)
- Per–virtual-key **tool allow-lists** and wildcard policies where explicitly granted
- Tool groups, OAuth grants, and health-monitored reconnect loops
- MCP request logging alongside LLM traces

### Observability

- End-to-end **request and response logging** with streaming awareness
- Analytics dashboards for usage, latency, and error patterns
- MCP and plugin telemetry; optional **OpenTelemetry** export
- Browser AI–specific prompt, search, and file DLP audit views

### Browser AI (endpoint governance)

- **YP-Raksha Guard** on employee laptops: local TLS MitM, PAC, and browser extensions
- Admin-defined **target websites** and search-engine logging policies
- **File upload DLP**: type detection, text extraction, and rule enforcement before content reaches external AI
- Optional requirement that a live extension pairs on target AI pages (`GATEWAY_REQUIRE_BROWSER_EXTENSION`)
- Agent heartbeat, version management, and auto-update from the customer’s own YP-Raksha backend

---

## 3. Platform support matrix

| Category | Supported options |
| --- | --- |
| **YP-Raksha backend** | Linux containers (Docker); Kubernetes via Helm |
| **Admin UI** | Modern evergreen browsers accessing the hosted workspace on `SERVER_DOMAIN` |
| **Browser Guard OS** | **Windows** (Setup EXE, portable EXE); **macOS** (signed app bundle, installer scripts) |
| **Browser Guard browsers** | Chromium (Chrome, Edge), Firefox, Safari (platform-specific extension packaging) |
| **Databases** | **PostgreSQL** (production Compose default); SQLite, MySQL/MariaDB, Oracle, SQL Server |
| **LLM upstreams** | Customer-configured (public cloud APIs, private links, on-prem Ollama/vLLM-class endpoints) |
| **MCP** | Customer-hosted MCP servers registered in the admin console |

**Scale guidance:** Vertical scaling plus multi-replica Kubernetes deployments with YP-Raksha **cluster configuration** for shared guardrail and config state. Browser Guard scales with endpoint count (one agent per laptop); backend sizing depends on log volume and concurrent API throughput.

---

## 4. Security and compliance highlights

| Theme | YP-Raksha approach |
| --- | --- |
| **Deployment sovereignty** | Full stack runs in customer infrastructure; no mandatory external control plane |
| **Data residency** | Governance, audit logs, and Browser AI metadata stored in customer-managed databases |
| **Authentication** | Session-based admin access; API access via virtual keys; Guard agents authenticated with shared secret |
| **Authorization** | Built-in **admin**, **sub_admin**, and **user** roles plus granular RBAC section grants |
| **Egress control** | Policies and guardrails evaluated before traffic leaves the gateway to upstream LLM/MCP |
| **Endpoint DLP** | File and prompt controls on browser AI; optional extension enforcement on target sites |
| **Encryption** | TLS in transit; `GATEWAY_ENCRYPTION_KEY` for platform secret handling; customer-managed keys |
| **Auditability** | Immutable-style operational logging (DB-backed) for API and Browser AI events |
| **Secure defaults** | v1.5 allow-list semantics deny when lists are empty unless legacy config version is declared |
| **Least privilege** | Sub-admin and custom roles limit workspace sections (MCP, guardrails, Browser AI logs, cluster, etc.) |

YP-Raksha supports control frameworks that require demonstrable access control, logging, and data-locality; customers map specific regulatory attestations to their deployment architecture and retention policies.

---

## 5. Architecture overview

YP-Raksha layers a **transport entry**, **orchestration core**, **framework services**, **plugins**, and optional **Browser Guard** endpoints around customer data stores.

![Architecture Overview](../_shared/assets/yp-raksha-architecture.svg)

*Figure 1 — YP-Raksha platform architecture (admin UI, gateway, plugins, providers/MCP, and Browser Guard).*

**At a glance:**

- Applications call the **gateway** with virtual keys; employees using web AI are steered through **Guard MitM** on the laptop.
- **Governance** and **guardrails** plugins enforce policy in the request path before upstream calls.
- **Logging** and **observability** capture outcomes to the customer database.
- Administrators manage the entire estate from the **YP-Raksha workspace** UI.

For layer-by-layer detail, request-path diagrams, hook lifecycle, and port matrices, see the companion **YP-Raksha Technical Document** (`03-technical-document.md`) in this product pack.

---

## 6. Deployment topologies

### Topology A — Standard enterprise (recommended)

```text
┌─────────────────────────────────────────────────────────────┐
│  Customer data center / private cloud                       │
│  ┌──────────────┐    ┌─────────────┐    ┌───────────────┐ │
│  │ YP-Raksha    │───►│ PostgreSQL  │    │ Object/file   │ │
│  │ (Compose/K8s)│    │ (or choice) │    │ volumes       │ │
│  └──────┬───────┘    └─────────────┘    └───────────────┘ │
│         │ HTTPS (SERVER_DOMAIN)                            │
└─────────┼──────────────────────────────────────────────────┘
          │
    ┌─────▼─────┐  virtual key          ┌──────────────────┐
    │ Internal  │──────────────────────►│ LLM / MCP        │
    │ apps      │                       │ (approved egress)│
    └───────────┘                       └──────────────────┘

    Each laptop: YP-Raksha Guard EXE ──► local MitM + PAC ──► same backend
```

- Backend deployed with **Docker Compose** or **Helm**
- Employees receive **Guard installers** from the customer’s YP-Raksha release bundle (published after `make configure` or UI Setup)
- PAC and MitM addresses (`GATEWAY_PROXY_ADDR`, `PAC_HTTP_*`) are defined once in `.env` and synced to all agents

**Benefits:** Minimal network architecture change; DLP and prompt capture at the endpoint; backend holds policy and audit.

### Topology B — Shared network proxy (optional)

For lab, VDI, or office networks that prefer a **central PAC** target:

- Enable Docker Compose profile **`network-proxy`**
- PAC URL references the shared proxy host and `PROXY_PORT`
- MitM script loaded from published Guard proxy code on the server volume

**Typical use:** Pilot rooms, contractors on a managed VLAN, or environments where laptop EXE MitM is supplemented—not replaced—by a shared proxy.

Most production desktop fleets still rely on **Topology A** (per-laptop Guard EXE).

### Topology C — Kubernetes multi-replica

- Helm chart with ingress TLS termination
- Multiple gateway replicas behind a Service
- **Cluster configuration** enabled for consistent guardrails and config across nodes
- External managed PostgreSQL or in-cluster database per customer standards

---

## 7. Packaging and licensing

### Delivery components

| Item | Description |
| --- | --- |
| **Platform media** | Container images or build tree for YP-Raksha gateway + embedded admin UI |
| **Browser Guard media** | Windows and macOS installers, browser extensions, and synchronized `gateway_guard_config.json` |
| **Documentation pack** | Technical document, product datasheet, architecture SVG, and PDF build scripts (`docs/product-pack/_shared/`) |
| **Configuration** | `.env.example` template; `configure_env.py` / `make configure` for Guard and backend sync |

### Version alignment (v1.5 delivery)

| Component | Reference version |
| --- | --- |
| Product documentation | **1.5** |
| Application / Helm appVersion | **1.5.x** |
| Core and built-in plugins | **~1.6.2** (module pin) |
| Browser Guard | **1.5.x** |
| Admin UI package | **0.1.0** |

### Licensing and engagement

YP-Raksha is licensed for enterprise deployment. **Pricing, entitlements, support tiers, and professional services** (architecture review, HA design, Guard rollout, and custom plugin development) are provided by **YesPanchi**.

**Contact YesPanchi** for:

- Evaluation licenses and proof-of-concept scoping
- Production subscription and maintenance
- Bank-grade or sector-specific deployment packs
- Training for administrators and security operators

---

## Quick reference card

| Question | Answer |
| --- | --- |
| What problem does YP-Raksha solve? | Governed, auditable AI access for apps **and** employee browser AI |
| Where does it run? | Customer-controlled infrastructure (Docker/Kubernetes) |
| How are apps connected? | Virtual keys to an OpenAI-compatible gateway |
| How is browser AI controlled? | YP-Raksha Guard agent + optional extension on each endpoint |
| Default production database? | PostgreSQL (Compose); multiple engines supported |
| How do I configure ports and secrets? | Root `.env` + `make configure` |

---

*YP-Raksha is a YesPanchi product. Names of third-party LLM providers and browsers are used descriptively; trademarks belong to their respective owners.*