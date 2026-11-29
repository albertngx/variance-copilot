"""The audit hash chain: ``row_hash = SHA-256(prev_hash || JCS(event))`` (SPEC §15.2, ADR-005)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import rfc8785

GENESIS = "0" * 64


@dataclass(frozen=True)
class ChainedEvent:
    """The hashed fields of an ``audit.event`` row; ``event_id`` and the hashes are not."""

    run_id: UUID
    seq: int
    event_type: str
    actor: str
    occurred_at: datetime
    payload: dict[str, Any]

    def canonical(self) -> bytes:
        return rfc8785.dumps(
            {
                "run_id": str(self.run_id),
                "seq": self.seq,
                "event_type": self.event_type,
                "actor": self.actor,
                "occurred_at": timestamp(self.occurred_at),
                "payload": self.payload,
            }
        )


def timestamp(moment: datetime) -> str:
    """UTC with microseconds, the precision ``timestamptz`` keeps."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def row_hash(prev_hash: str, event: ChainedEvent) -> str:
    return hashlib.sha256(prev_hash.encode("ascii") + event.canonical()).hexdigest()
