"""Recomputes the audit chain and reports the first break (SPEC §15.2, UC-06)."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import Connection, Row, text

from variance_copilot.audit.chain import GENESIS, ChainedEvent, row_hash

_EVENTS = text(
    "SELECT event_id, run_id, seq, event_type, actor, occurred_at, payload, prev_hash, row_hash "
    "FROM audit.event "
    "WHERE (CAST(:first AS bigint) IS NULL OR event_id >= :first) "
    "AND (CAST(:last AS bigint) IS NULL OR event_id <= :last) "
    "ORDER BY event_id"
)
BATCH = 1000


@dataclass(frozen=True)
class ChainBreak:
    event_id: int
    reason: str


@dataclass(frozen=True)
class ChainReport:
    events: int = 0
    first_event: int | None = None
    last_event: int | None = None
    head: str | None = None
    broken: ChainBreak | None = None

    @property
    def intact(self) -> bool:
        return self.broken is None


def verify_chain(
    conn: Connection, first: int | None = None, last: int | None = None
) -> ChainReport:
    """From genesis unless ``first`` is given; a range trusts its first row's ``prev_hash``."""
    params = {"first": first, "last": last}
    report = ChainReport()
    with closing(conn.execute(_EVENTS, params, execution_options={"yield_per": BATCH})) as rows:
        for row in rows:
            expected = report.head or (GENESIS if first is None else row.prev_hash)
            reason = _break(row, expected)
            if reason is not None:
                return replace(report, broken=ChainBreak(row.event_id, reason))
            report = replace(
                report,
                events=report.events + 1,
                first_event=report.first_event or row.event_id,
                last_event=row.event_id,
                head=row.row_hash,
            )
    return report


def _break(row: Row[Any], expected: str) -> str | None:
    if row.prev_hash != expected:
        return "prev_hash does not match the previous event's row_hash"
    event = ChainedEvent(
        row.run_id, row.seq, row.event_type, row.actor, row.occurred_at, row.payload
    )
    if row_hash(row.prev_hash, event) != row.row_hash:
        return "row_hash does not match the event's content"
    return None
