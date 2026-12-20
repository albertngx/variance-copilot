# ADR-015: Store full LLM content in the audit trail by default

| | |
| --- | --- |
| **Status** | Accepted |
| **Date** | 2026-12-20 |
| **Deciders** | Albert Navarro |
| **Supersedes** | None (settles OD-4) |

## Context

SPEC §15.3 stores full LLM request and response content by default in development and leaves production to `VC_STORE_LLM_CONTENT`. OD-4 asked whether production audit should keep that content, with the default "enabled, encrypted, 7-year retention" until decided in M5. Without the content, an auditor can prove which request produced an answer (the hashes) but cannot see what the model was shown or what it said, so a disputed answer cannot be reconstructed. With it, the audit trail holds the user's question, tool results with ledger figures, and the model's text for the retention period.

## Decision

1. `VC_STORE_LLM_CONTENT` defaults to `true` in every environment, production included.
2. When it is on, each `LLM_CALL` event carries `content = {request, response}`. `request` is the exact object whose SHA-256 is `request_sha256` (model, messages, tool definitions, parameters with the full response schema), and `response` is the exact object whose SHA-256 is `response_sha256`. Anyone holding the event can therefore check that the content matches the hashes.
3. When it is off, `content` is `null`. The hashes, token usage, cost, latency and stop reason are always stored.
4. The content is part of the hashed payload, so it is tamper-evident like the rest of the event.
5. Encryption is at rest by the database's storage (RDS encryption with KMS in the AWS reference architecture, M8-04), not by the application. Retention follows §15.3: 7 years by default.
6. The question itself is in `RUN_STARTED.request` whatever the setting, since §15.1 requires it there; it never goes to application logs (§15.3).

## Consequences

**Positive**

- Any answer can be reconstructed from the audit trail alone: question, tool results, model output, validation.
- The content proves itself against its hashes; no separate store or join is needed.

**Negative / risks**

- Audit rows grow: each call stores the tool definitions and response schema again (tens of kilobytes per call). Acceptable for the expected volume; a content-addressed store for repeated parts can come later without changing the hashes.
- The audit trail holds financial figures and free-text questions for 7 years. Access is limited to `vc_app` (insert) and `vc_auditor` (read) by §7.10 grants, and rows cannot be updated or deleted, so content cannot be removed early for one run: turning the flag off only affects new runs.

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| Off in production, hashes only | Hashes prove integrity but not content; a disputed answer could not be explained |
| Application-level encryption of `content` | Breaks verification by an auditor without key access, and RDS/KMS already encrypts at rest |
| Store only the newest messages of each call | The hash would no longer be reproducible from the stored content |
