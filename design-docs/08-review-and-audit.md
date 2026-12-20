# 08 Review and audit

**Status:** Partial · **Spec:** §14, §15 · **Backlog:** M5-01, M5-02, M5-10, M6-06 · **Decisions:** [ADR-005](../docs/adr/0005-hash-chained-audit.md), [ADR-014](../docs/adr/0014-audit-hash-fields.md), [ADR-015](../docs/adr/0015-llm-content-in-audit.md)

## Review workflow

AI-drafted commentary never goes out unreviewed. It moves through states, and a different person must approve it.

```mermaid
stateDiagram-v2
  [*] --> DRAFT: generated
  DRAFT --> DRAFT: edit (new revision)
  DRAFT --> IN_REVIEW: submit
  IN_REVIEW --> APPROVED: approve (not the author)
  IN_REVIEW --> REJECTED: reject (reason required)
  REJECTED --> DRAFT: revise or regenerate
  APPROVED --> SUPERSEDED: newer one approved for same scope
  APPROVED --> [*]
  SUPERSEDED --> [*]
```

| Rule | How it is enforced |
| --- | --- |
| Approver ≠ creator | Database CHECK constraint |
| Approver ≠ any editor of the approved revision | Application check |
| Edits never overwrite | Each edit is a new revision with editor, time, reason |
| Human edits are validated too | Same grounding check; numbers must match a fact. Override only with a written justification (`VALIDATION_OVERRIDE`) |
| Approved = frozen | Corrections need a new commentary that supersedes it |
| Scope | Reviewers act only on commentaries within their companies |
| Labelling | "AI-generated draft – not reviewed" until approved; then "Reviewed and approved by X on date" |

## Audit trail

Every significant action appends one event to `audit.event`.

| Group | Events |
| --- | --- |
| Run lifecycle | `RUN_STARTED`, `SCOPE_CLASSIFIED`, `RUN_COMPLETED`, `RUN_FAILED`, `ACCESS_DENIED` |
| Inside a run | `LLM_CALL`, `TOOL_CALL`, `FACTS_REGISTERED`, `RETRIEVAL`, `VALIDATION`, `REPAIR_REQUESTED` |
| Review | `COMMENTARY_CREATED`, `REVISION_CREATED`, `SUBMITTED`, `APPROVED`, `REJECTED`, `SUPERSEDED`, `VALIDATION_OVERRIDE` |
| Admin | `INGESTION`, `PROMPT_PUBLISHED`, `CONFIG_CHANGED` |

An auditor can reconstruct any answer: which prompt version and model, which tools with which arguments, which numbers, which document chunks, what validation said, who approved.

## Tamper evidence: the hash chain

Each event's hash includes the previous event's hash. Changing or deleting any past event breaks every hash after it.

```mermaid
flowchart LR
  G["genesis<br/>prev = 000…0"] --> E1["Event 1<br/>hash₁ = SHA256(000…0 ‖ event₁)"]
  E1 --> E2["Event 2<br/>hash₂ = SHA256(hash₁ ‖ event₂)"]
  E2 --> E3["Event 3<br/>hash₃ = SHA256(hash₂ ‖ event₃)"]
  E3 --> H["Head hash<br/>→ daily copy to WORM storage"]
```

- Events are serialised with JSON Canonicalization (RFC 8785) so the same content always hashes the same.
- Inserts take an advisory lock so two writers cannot fork the chain.
- Database triggers reject UPDATE, DELETE and TRUNCATE on audit tables; the app role can only INSERT.
- `vc audit verify` recomputes the chain and reports the first break.
- The daily head-hash copy (S3 Object Lock in the AWS design) detects someone wiping and rebuilding the whole chain.

## Observability (operational, not audit)

- **Traces** (OpenTelemetry): request → run → each LLM call, tool and retrieval → database query.
- **Metrics:** runs by status, duration, tokens, cost, tool latency, validation failures, access denials.
- **Logs:** structured JSON with trace and run IDs. User questions appear in audit only, never in logs.

## Implementation notes

### Built so far

The hash-chained writer (M5-01), `vc audit verify` (M5-02) and fact persistence (the last M2-10 criterion) on branch `e5-audit-writer`. `vc ask` writes every run event to the chain. The run wiring (M5-10) followed on branch `e5-direction-audit-wiring`: full LLM content behind `VC_STORE_LLM_CONTENT`, the MCP caller on every `TOOL_CALL`, rule results on `VALIDATION` and the logging controls ([below](#run-wiring-m5-10)); OD-4 is settled by ADR-015. The review workflow (M6-06) and head anchoring (M8-06) are not built.

| Module | Task | Contents |
| --- | --- | --- |
| `audit/events.py` | M5-01 | `EventType` (all 21 types of §15.1), one frozen payload model per type (`RunStarted`, `LlmCall`, `ToolCalled`, `FactsRegistered`, ...), `PAYLOADS` |
| `audit/chain.py` | M5-01 | `GENESIS`, `ChainedEvent` (the hashed fields and their RFC 8785 form), `row_hash`, `timestamp` |
| `audit/writer.py` | M5-01, M2-10 | `AuditWriter.append(run_id, actor, payload, facts)`: lock, head, insert, facts, one transaction; `RunAudit`, the `RunEvents` sink the agent uses |
| `audit/verify.py` | M5-02 | `verify_chain(conn, first, last)` returns a `ChainReport` with the first `ChainBreak` |
| `agent/events.py` | M5-01 | `RunEvents` protocol (`emit(payload, facts)`) and `MemoryEvents` for unit tests |
| `db/session.py` | M5-02 | `auditor_transaction(engine)`: read-only as `vc_auditor` |
| `cli.py` | M5-02 | `vc audit verify [--from ID] [--to ID]`; exit 1 on a break |
| `audit/events.py` | M5-10 | `McpCaller` (session ID, transport, client name and version) on `ToolCalled.caller`; `LlmCall.content` |
| `mcp/server.py` | M5-10 | `caller_of(ctx, session)` and `CALLER_META`: the server stamps the caller on every tool result's `_meta` |
| `agent/loop.py` | M5-10 | Records `caller` on `TOOL_CALL` (cached calls reuse the original call's), `content` on `LLM_CALL` when `store_llm_content` is on, `rules` on `VALIDATION` |

### Appending an event

```mermaid
sequenceDiagram
  participant Loop as Agent loop
  participant W as AuditWriter
  participant DB as PostgreSQL (as vc_app)
  Loop->>W: emit(FactsRegistered, facts)
  W->>DB: BEGIN; pg_advisory_xact_lock(1502)
  W->>DB: clock_timestamp(), head row_hash, next seq for the run
  DB-->>W: now, head (or none), seq
  W->>W: row_hash = SHA-256(head or 64 zeros ‖ JCS(run_id, seq, type, actor, now, payload))
  W->>DB: INSERT audit.event (... occurred_at = now, prev_hash, row_hash)
  W->>DB: INSERT audit.fact rows (only with FACTS_REGISTERED)
  W->>DB: COMMIT (releases the lock)
```

- **One transaction per event.** A run's events are committed as they happen, so a crash mid-run still leaves `RUN_STARTED` and every call made so far. `FACTS_REGISTERED` and its `audit.fact` rows commit together: if a fact insert fails, the event is not written either (tested).
- **The lock serialises the whole chain, not one run.** Key `1502` is constant; the head and `seq` are read after taking it, so concurrent writers cannot fork the chain or reuse a `seq`. Four threads writing 20 events each produce one valid chain with each run numbered 1 to 20 (tested).
- **What is hashed (ADR-014):** `{run_id, seq, event_type, actor, occurred_at, payload}`; `event_id` is assigned by the identity column and is not hashed. `occurred_at` is the database's `clock_timestamp()` read inside the lock, written explicitly and hashed as UTC with microseconds.
- **Payloads are typed.** Each event type has a frozen pydantic model that rejects unknown fields. The model is serialised to JSON and parsed back before hashing, so the hashed bytes equal what `verify` recomputes from `jsonb`. Decimals travel as strings.
- **Facts:** `audit.fact` stores ID, kind, value (`numeric(28,10)`), unit, label and provenance. It has no columns for `favorable` and `magnitude`, so `FACTS_REGISTERED` carries them with each fact's ID, kind, value and unit. The event is the tamper-evident record; `audit.fact` is the queryable copy for `GET /v1/runs/{id}/facts` (M6-04).
- **Actor:** the run's requester (`principal.subject`) on every event of the run.
- **The loop builds facts from the tool result,** not from the in-process ledger, so persistence works the same once tools run over the remote endpoint (M2-18).

### Verifying the chain

```mermaid
flowchart TD
  S["vc audit verify [--from A] [--to B]<br/>as vc_auditor, read only"] --> R["Stream events by event_id<br/>(1,000 rows per fetch)"]
  R --> P{"prev_hash = expected?<br/>(64 zeros at genesis,<br/>the row's own prev_hash at --from)"}
  P -- no --> B1["Break: prev_hash does not match<br/>(a row was deleted, inserted or reordered)"]
  P -- yes --> H{"SHA-256(prev_hash ‖ JCS(row)) = row_hash?"}
  H -- no --> B2["Break: row_hash does not match<br/>(the row's content was edited)"]
  H -- yes --> N["expected = row_hash; next row"]
  N --> R
  R -- "no more rows" --> OK["Intact: count, first and last event, head hash"]
```

- **Output:** `audit chain intact: 45 events (event 1 to 45), head aa5c…` (exit 0); `audit chain broken at event 20: row_hash does not match the event's content (19 events verified before it)` (exit 1); `no audit events in the range` (exit 0).
- **A range trusts its first row.** With `--from`, the first row's stored `prev_hash` is the starting point; only a run from genesis proves the whole chain. Gaps in `event_id` are not errors (identity columns skip values after rollbacks).
- **What it cannot see:** a truncated tail or a chain rebuilt from scratch. The daily head-hash copy to WORM storage (M8-06) closes that.
- **Read as `vc_auditor`:** the transaction is read-only and the role can read `audit` but not the ledger (tested).
- **Streaming result closed on every path:** returning early at a break closes the server-side cursor.

### Verified on real data (2026-11-29)

`vc ask` replayed the three thin-slice questions against a local database seeded with the `ci` profile: 45 events (14, 18 and 13 per run), 232, 272 and 397 facts, chain intact. Editing one event's payload with the trigger disabled made `vc audit verify` report the break at that event and exit 1; `--from` the next event still verified; restoring the payload restored the same head hash.

### Run wiring (M5-10)

A run's events, with what each now carries:

```mermaid
sequenceDiagram
  participant A as Agent loop
  participant P as LLM provider
  participant S as MCP server
  participant W as Audit chain
  A->>W: RUN_STARTED (question, scope, prompts, model, config hash, data version)
  A->>P: request
  P-->>A: response
  A->>W: LLM_CALL (hashes, usage, cost; content = {request, response} if VC_STORE_LLM_CONTENT)
  A->>S: tools/call
  S-->>A: result + _meta["variance-copilot/caller"]
  A->>W: TOOL_CALL (arguments, scope, warnings, caller)
  A->>W: FACTS_REGISTERED (+ audit.fact rows)
  A->>W: VALIDATION (rules, violations, placeholders)
  A->>W: RUN_COMPLETED or RUN_FAILED (status, output hash, totals)
```

- **Full LLM content (ADR-015).** `content.request` is the exact object behind `request_sha256` (model, messages, tool definitions, parameters with the full response schema) and `content.response` the exact object behind `response_sha256`, so the stored content proves itself against its hashes (tested). The `Agent` defaults to not storing it; `vc ask` passes `VC_STORE_LLM_CONTENT`, which defaults to `true`. The content repeats the tool definitions on every call, tens of kilobytes each.
- **MCP caller on every `TOOL_CALL`.** The server builds it from the connection, never from the request: the session ID from the `ToolSession` (a fresh UUID per session; the remote endpoint can pass its own), `memory` or `http` from whether an HTTP request is attached, and the client name and version from the client's `initialize` parameters or its 2026-07-28 `_meta` client info. It returns this in the result's `_meta` under `variance-copilot/caller`, and the loop copies it into `TOOL_CALL`; a caller claimed in the request's `_meta` is ignored (tested). The in-process client identifies itself as `variance-copilot-orchestrator` with the package version. `caller` is a required field, so a tool result without it fails the run instead of writing an anonymous event. A cache hit reuses the caller of the call it repeats.
- **Remote sessions (M2-18)** will reuse `caller_of`; there the server has to write `TOOL_CALL` and `FACTS_REGISTERED` itself, since no agent loop sits in between, and the OAuth client ID belongs in the caller.
- **Questions stay out of logs.** Nothing in the run path logs the question; the loop is tested at DEBUG level, including a crash, with no record containing it. The CLI pins `pretty_exceptions_show_locals=False` (already Typer's default) so a crash never prints the question as a local variable, and a security test crashes `vc ask` against an unreachable database and checks stderr. M5-11 must keep `botocore` and `urllib3` below DEBUG when it applies `VC_LOG_LEVEL`, since botocore logs request bodies at DEBUG.
- **Validation rule results** follow [06](06-guardrails.md#m5-04-direction-consistency-built-branch-e5-direction-audit-wiring): `schema`, `grounding`, `direction`, `citations`, `render`.

### Decisions and deviations

- [ADR-014](../docs/adr/0014-audit-hash-fields.md): the hashed fields and their text form; SPEC §15.2 amended.
- [ADR-015](../docs/adr/0015-llm-content-in-audit.md): full LLM content stored by default in every environment (OD-4); SPEC §15.1, §15.3 and §30 amended.
- JCS comes from `rfc8785` (Trail of Bits), not a hand-written canonicaliser.
- The coverage gate is enforced from this branch on (`enforce = true`): unit tests alone give 87.5% overall and 96.2% for finance.
