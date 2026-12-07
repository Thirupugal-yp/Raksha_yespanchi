# YP-Raksha Enterprise AI Gateway & Governance Platform

Welcome to the **YP-Raksha Platform Documentation Suite**. This repository contains the source code, backend services, and enterprise documentation for the YP-Raksha AI Gateway, Observability, and Governance infrastructure.

---

## Product documentation pack (v1.5)

Client-delivery manuals live under [`docs/product-pack/`](docs/product-pack/) (Markdown · HTML · PDF). Each PDF has a title page with **Document Version 1.5** and continuous page numbers.

| Document | Markdown | PDF |
| :--- | :--- | :--- |
| **Administrator Manual** | [01-admin-manual.md](docs/product-pack/01-admin-manual.md) | [PDF](docs/product-pack/pdf/01-admin-manual.pdf) |
| **User Manual** | [02-user-manual.md](docs/product-pack/02-user-manual.md) | [PDF](docs/product-pack/pdf/02-user-manual.pdf) |
| **Technical Document** | [03-technical-document.md](docs/product-pack/03-technical-document.md) | [PDF](docs/product-pack/pdf/03-technical-document.pdf) |
| **Product Datasheet** | [04-product-datasheet.md](docs/product-pack/04-product-datasheet.md) | [PDF](docs/product-pack/pdf/04-product-datasheet.pdf) |
| **Feature Document** | [05-feature-document.md](docs/product-pack/05-feature-document.md) | [PDF](docs/product-pack/pdf/05-feature-document.pdf) |

Feature-level detail for Authentication, Governance, Prompts, Skills, Observability, Models & Routing, MCP, Guardrails, Adaptive Routing, Browser AI, Plugins, and Settings is covered in the **Feature Document**. Full architecture diagram: [`docs/architecture/yp-raksha-architecture.svg`](docs/architecture/yp-raksha-architecture.svg) (also embedded in the Technical Document / Datasheet).

---

## High-Level Platform Architecture

```mermaid
flowchart TD
    subgraph Ingestion["1. Ingestion & Identity"]
        Client[Client SDK / REST / Browser Extension] --> Auth[Login & Session Layer (Login.md)]
        Auth --> Gov[Governance & Virtual Keys (Governance.md)]
    end

    subgraph Inspection["2. Inspection & Guardrails"]
        Gov --> Guard[Input Guardrails & DLP (Guardrails.md)]
        Guard --> Prompts[Prompt & Skill Injection (Prompt_Repository.md, Skills_Repository.md)]
    end

    subgraph Routing["3. Intelligent Routing"]
        Prompts --> RouteEngine[CEL Rules & Adaptive Load Balancer (Models.md, Adaptive_Routing.md)]
        RouteEngine --> Circuit[Circuit Breaker Health Check (Models.md)]
    end

    subgraph Execution["4. Upstream Execution & Tools"]
        Circuit --> Providers[Upstream LLMs: OpenAI / Anthropic / Bedrock / Vertex]
        Circuit --> MCP[MCP Tool Gateway (MCP_Gateway.md)]
    end

    subgraph Observability["5. Observability & Auditing"]
        Providers --> OutGuard[Output Guardrails & Redaction (Guardrails.md)]
        MCP --> OutGuard
        OutGuard --> Tracing[LogStore & Metrics Exporters (Observability.md)]
        Tracing --> Response[Unified Client Response]
    end
```

---

## Architecture

- [Full architecture (SVG)](docs/architecture/yp-raksha-architecture.svg) · [HTML](docs/architecture/yp-raksha-architecture.html) · [PDF](docs/architecture/YP-Raksha-Full-Architecture.pdf)
- Pack index: [`docs/product-pack/README.md`](docs/product-pack/README.md)

---

## Quick Reference Links

* **Live Frontend:** `http://localhost:3100`
* **Gateway API Base:** `http://localhost:6000`
* **Configuration Sync:** Run `configure_env.py` / `make configure` to synchronize environment settings.
* **Product docs (v1.5):** [`docs/product-pack/`](docs/product-pack/)
