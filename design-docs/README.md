# Design docs

Personal documentation of how Variance Copilot works: what each part does, why it is built that way, and how the parts connect. [SPEC.md](../SPEC.md) is the normative source (what the system **must** do); these docs explain it in plain language with diagrams, and record what was actually built.

## How to read

Start with [00 Overview](00-overview.md), then follow the path a question takes through the system:

```mermaid
flowchart LR
  O["00 Overview"] --> D["01 Data model"]
  D --> S["02 Synthetic data"]
  D --> F["03 Finance engine"]
  F --> T["04 Tools and fact ledger"]
  T --> A["05 Agent"]
  A --> G["06 Guardrails"]
  R["07 Retrieval"] --> A
  G --> V["08 Review and audit"]
  V --> E["09 Evaluation"]
```

## Index

| Doc | Covers | Product or scaffolding | Status |
| --- | --- | --- | --- |
| [00 Overview](00-overview.md) | What the product is, who uses it, how the parts fit | — | Design |
| [01 Data model](01-data-model.md) | Ledger concepts, schemas, sign convention, row-level security | Product | Implemented |
| [02 Synthetic data](02-synthetic-data.md) | Generator, planted scenario events, ground truth | Scaffolding | Implemented |
| [03 Finance engine](03-finance-engine.md) | Variance, FX vs operational, bridges, materiality, anomalies | Product | Partial |
| [04 Tools and fact ledger](04-tools-and-fact-ledger.md) | How numbers reach the model without the model typing them; MCP server | Product | Partial |
| [05 Agent](05-agent.md) | Q&A loop, commentary pipeline, LLM providers, replay | Product | Partial |
| [06 Guardrails](06-guardrails.md) | Placeholders, validators, scope, injection, fallback | Product | Partial |
| [07 Retrieval](07-retrieval.md) | Policy corpus, ingestion, hybrid search, citations | Product (corpus content is scaffolding) | Design |
| [08 Review and audit](08-review-and-audit.md) | Approval workflow, hash-chained audit trail | Product | Partial |
| [09 Evaluation](09-evaluation.md) | Golden set, replay mode, metrics and CI gates | Quality tooling | Partial |
| [10 Deployment](10-deployment.md) | AWS reference architecture and the local Docker mirror on the M4 Pro | Scaffolding | Design |

Planned once built: API and CLI, observability.

## Development environment (E0, implemented)

Not a product part, so no numbered doc: the scaffolding every later task plugs into. Details and decisions per task are in `backlog/E0-bootstrap/` notes.

```mermaid
flowchart LR
  subgraph Local
    UV["uv sync<br/>(Python 3.12, uv.lock)"] --> LINT["make lint<br/>ruff · mypy --strict"]
    UV --> TU["make test-unit<br/>unit + property"]
    UP["make up<br/>db · otel-collector · jaeger"] --> T["make test<br/>+ integration, coverage gate"]
    PC["pre-commit<br/>ruff · mypy · gitleaks"]
  end
  subgraph CI["GitHub Actions (ci.yml)"]
    J1["lint"] ~~~ J2["unit"] ~~~ J3["integration<br/>pgvector service"] ~~~ J4["security<br/>pip-audit · gitleaks"]
  end
  Local -->|PR / push to master| CI
```

| Concern | Where |
| --- | --- |
| Packaging, tool config | `pyproject.toml` (Ruff, mypy, pytest markers, coverage thresholds) |
| Settings and YAML config | `src/variance_copilot/config.py`, `config/*.yaml`; see §24 |
| CLI stubs | `src/variance_copilot/cli.py` (each stub names its milestone) |
| Test layers | `tests/<layer>/`; marker applied from the folder; DB fixture in `tests/integration/conftest.py` |
| Local stack | `docker-compose.yml`, `ops/otel-collector.yaml`, `Makefile` |
| CI | `.github/workflows/ci.yml`; coverage gate `scripts/coverage_gate.py` (report-only until M2) |

## Decisions log

| Date | ADR | Decision | Docs affected |
| --- | --- | --- | --- |
| 2026-10-12 | [ADR-009](../docs/adr/0009-mcp-tool-layer.md) | Tool layer is an MCP server; our agent is an MCP client | 00, 04, 05 |
| 2026-10-13 | [ADR-010](../docs/adr/0010-ddl-corrections.md) | DDL corrections: `varchar(20)` cost centers, RLS on `rpt.unbalanced_documents`, missing grants | 01 |
| 2026-11-08 | [ADR-011](../docs/adr/0011-reject-identity-in-tool-arguments.md) | Scope and run identifiers in tool arguments are rejected; in `_meta` ignored | 04 |
| 2026-11-08 | [ADR-012](../docs/adr/0012-bedrock-haiku-default-model.md) | Default model: Amazon Bedrock (Converse) with Claude Haiku 5.5; rejected sampling parameters not sent | 05 |
| 2026-11-22 | [ADR-013](../docs/adr/0013-sequential-tool-calls.md) | A turn's tool calls run one after another in the model's order, at most four per turn | 05 |
| 2026-11-29 | [ADR-012](../docs/adr/0012-bedrock-haiku-default-model.md) (update) | The thin slice is recorded on Claude Haiku 4.5; moving to Haiku 5.5 is a constant and `make record` | 05, 09 |
| 2026-11-29 | [ADR-014](../docs/adr/0014-audit-hash-fields.md) | The audit hash covers the event's content fields; `event_id` is assigned by the database and not hashed | 08 |
| 2026-12-20 | [ADR-015](../docs/adr/0015-llm-content-in-audit.md) | Full LLM request and response content is stored in audit by default in every environment (OD-4) | 08 |

## Conventions

- **Status:** `Design` (written from the spec, nothing built) → `Partial` → `Implemented` (matches the code).
- Each doc ends with an **Implementation notes** section: backlog tasks, code locations, and decisions or deviations made while building. Deviations from the spec also get an ADR in `docs/adr/`.
- Diagrams are Mermaid so they render on GitHub and in VS Code.
- Section references like `§9.4` point to SPEC.md.
