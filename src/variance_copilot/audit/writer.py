"""Appends events to the global audit chain, with their facts, one transaction each (SPEC §15.2)."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, text

from variance_copilot.audit.chain import GENESIS, ChainedEvent, row_hash
from variance_copilot.audit.events import EventPayload
from variance_copilot.tools.facts import Fact

CHAIN_LOCK_KEY = 1502

type Transactions = Callable[[], AbstractContextManager[Connection]]

_LOCK = text("SELECT pg_advisory_xact_lock(:key)")
_NEXT = text(
    "SELECT clock_timestamp() AS now, "
    "(SELECT row_hash FROM audit.event ORDER BY event_id DESC LIMIT 1) AS head, "
    "(SELECT COALESCE(MAX(seq), 0) + 1 FROM audit.event WHERE run_id = :run_id) AS seq"
)
_INSERT_EVENT = text(
    "INSERT INTO audit.event "
    "(run_id, seq, event_type, actor, occurred_at, payload, prev_hash, row_hash) "
    "VALUES (:run_id, :seq, :event_type, :actor, :occurred_at, CAST(:payload AS jsonb), "
    ":prev_hash, :row_hash) RETURNING event_id"
)
_INSERT_FACT = text(
    "INSERT INTO audit.fact (run_id, fact_id, kind, value, unit, label, provenance) "
    "VALUES (:run_id, :fact_id, :kind, :value, :unit, :label, CAST(:provenance AS jsonb))"
)


@dataclass(frozen=True)
class AppendedEvent:
    event_id: int
    seq: int
    prev_hash: str
    row_hash: str


class AuditWriter:
    """Serialises appends with an advisory lock, so concurrent writers keep one valid chain."""

    def __init__(self, transactions: Transactions) -> None:
        self._transactions = transactions

    def append(
        self, run_id: UUID, actor: str, payload: EventPayload, facts: Sequence[Fact] = ()
    ) -> AppendedEvent:
        body = json.loads(payload.model_dump_json())
        with self._transactions() as conn:
            conn.execute(_LOCK, {"key": CHAIN_LOCK_KEY})
            row = conn.execute(_NEXT, {"run_id": run_id}).one()
            event = ChainedEvent(run_id, row.seq, payload.event_type, actor, row.now, body)
            prev_hash = row.head or GENESIS
            digest = row_hash(prev_hash, event)
            event_id = conn.execute(
                _INSERT_EVENT,
                {
                    "run_id": run_id,
                    "seq": event.seq,
                    "event_type": event.event_type,
                    "actor": actor,
                    "occurred_at": event.occurred_at,
                    "payload": json.dumps(body),
                    "prev_hash": prev_hash,
                    "row_hash": digest,
                },
            ).scalar_one()
            if facts:
                conn.execute(_INSERT_FACT, [_fact_row(run_id, fact) for fact in facts])
        return AppendedEvent(event_id, event.seq, prev_hash, digest)


def _fact_row(run_id: UUID, fact: Fact) -> dict[str, object]:
    return {
        "run_id": run_id,
        "fact_id": fact.fact_id,
        "kind": fact.kind,
        "value": fact.value,
        "unit": fact.unit,
        "label": fact.label,
        "provenance": fact.provenance.model_dump_json(),
    }


@dataclass(frozen=True)
class RunAudit:
    """One run's events, written as its requester."""

    writer: AuditWriter
    run_id: UUID
    actor: str

    def emit(self, payload: EventPayload, facts: Sequence[Fact] = ()) -> None:
        self.writer.append(self.run_id, self.actor, payload, facts)
