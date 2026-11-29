# ADR-014: Hash the audit event's content fields, not its identity column

| | |
| --- | --- |
| **Status** | Accepted |
| **Date** | 2026-11-29 |
| **Deciders** | Albert Navarro |
| **Supersedes** | — (amends SPEC §15.2) |

## Context

SPEC §15.2 defines `row_hash = SHA-256(prev_hash ‖ JCS(event without hash fields))`. Read literally, "the event" includes `event_id`, but `audit.event.event_id` is `GENERATED ALWAYS AS IDENTITY`: PostgreSQL assigns it during the insert, after the writer must already know the hash. The same is true of `occurred_at` when it is left to its `clock_timestamp()` default. `vc audit verify` (M5-02) can only recompute the chain if the hashed fields and their text form are fixed exactly.

## Decision

1. The hashed event is the JSON object `{run_id, seq, event_type, actor, occurred_at, payload}`, canonicalised with RFC 8785 (the `rfc8785` library). `event_id`, `prev_hash` and `row_hash` are not hashed.
2. `run_id` is the UUID's lower-case text; `occurred_at` is UTC with microseconds, `YYYY-MM-DDTHH:MM:SS.ffffffZ`, the precision `timestamptz` keeps.
3. `row_hash = SHA-256(prev_hash || JCS(event))`, where `prev_hash` is the previous event's 64 hexadecimal characters as ASCII bytes, and 64 zeros for the first event.
4. The writer takes `pg_advisory_xact_lock(1502)`, then reads `clock_timestamp()`, the head `row_hash` and the run's next `seq` in one statement, and inserts the row with those values. `occurred_at` is therefore set explicitly and is the database clock inside the lock.
5. The payload is hashed after a JSON round trip, so the bytes hashed at write time are the bytes `verify` recomputes from the stored `jsonb`.

## Consequences

**Positive**

- Verification needs only the stored row; nothing about it depends on the writer's process.
- Order is still protected: each row names its predecessor's hash, so deleting, inserting or reordering rows breaks the chain at the next row. Gaps in `event_id`, which identity columns have after rolled-back inserts, are not errors.

**Negative / risks**

- Renumbering `event_id` on its own is not detected. It needs superuser rights, and it changes no content an auditor relies on.
- Payload values must survive JSON round trips unchanged: decimals travel as strings and integers stay within 2⁵³, which `rfc8785` enforces.

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| Hash `event_id` too, reserving it with `nextval` before the insert | Needs `OVERRIDING SYSTEM VALUE` and sequence grants for `vc_app`, for no extra protection of content |
| Let `occurred_at` default and hash a Python timestamp | The stored value would differ from the hashed one whenever the two clocks disagree |
| Sorted-key `json.dumps` instead of RFC 8785 | Differs from JCS for numbers and non-ASCII text; SPEC §15.2 names JCS |
