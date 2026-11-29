from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import get_args
from uuid import UUID

import pytest
from pydantic import ValidationError

from variance_copilot.audit.chain import GENESIS, ChainedEvent, row_hash, timestamp
from variance_copilot.audit.events import (
    PAYLOADS,
    EventType,
    RegisteredFact,
    RepairRequested,
    RunCompleted,
    RunFailed,
)
from variance_copilot.finance.variance import Magnitude
from variance_copilot.tools.facts import Fact, FactKind, Provenance

RUN = UUID("3f6c0000-0000-4000-8000-000000000001")
EVENT = ChainedEvent(
    run_id=RUN,
    seq=1,
    event_type="REPAIR_REQUESTED",
    actor="analyst_us",
    occurred_at=datetime(2026, 11, 29, 10, 0, 0, 1, tzinfo=UTC),
    payload={"violations": ["headline: Ventas €"], "count": 2},
)
CANONICAL = (
    '{"actor":"analyst_us","event_type":"REPAIR_REQUESTED",'
    '"occurred_at":"2026-11-29T10:00:00.000001Z",'
    '"payload":{"count":2,"violations":["headline: Ventas €"]},'
    '"run_id":"3f6c0000-0000-4000-8000-000000000001","seq":1}'
).encode()


def test_genesis_is_sixty_four_zeros() -> None:
    assert GENESIS == "0" * 64


def test_the_event_is_canonicalised_with_sorted_keys_and_raw_unicode() -> None:
    assert EVENT.canonical() == CANONICAL


def test_row_hash_is_sha256_of_the_previous_hash_then_the_canonical_event() -> None:
    expected = hashlib.sha256(GENESIS.encode() + CANONICAL).hexdigest()

    assert row_hash(GENESIS, EVENT) == expected


def test_timestamps_are_utc_with_microseconds() -> None:
    madrid = timezone(timedelta(hours=1))

    assert timestamp(datetime(2026, 11, 29, 11, 0, tzinfo=madrid)) == "2026-11-29T10:00:00.000000Z"


@pytest.mark.parametrize(
    "changed",
    [
        replace(EVENT, seq=2),
        replace(EVENT, actor="analyst_es"),
        replace(EVENT, event_type="VALIDATION"),
        replace(EVENT, occurred_at=EVENT.occurred_at + timedelta(microseconds=1)),
        replace(EVENT, payload={"violations": [], "count": 2}),
        replace(EVENT, run_id=UUID(int=1)),
    ],
)
def test_any_hashed_field_changes_the_hash(changed: ChainedEvent) -> None:
    assert row_hash(GENESIS, changed) != row_hash(GENESIS, EVENT)


def test_the_previous_hash_changes_the_hash() -> None:
    assert row_hash("1" * 64, EVENT) != row_hash(GENESIS, EVENT)


def test_every_event_type_has_one_payload_model() -> None:
    assert set(PAYLOADS) == set(get_args(EventType))
    assert all(model.event_type == event_type for event_type, model in PAYLOADS.items())


def test_payloads_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="extra"):
        RepairRequested(violations=[], note="x")  # type: ignore[call-arg]


def test_run_end_events_differ_only_in_type() -> None:
    fields = {
        "status": "SUCCEEDED",
        "output_sha256": "0" * 64,
        "turns": 2,
        "tool_calls": 1,
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "cost_usd": "0.01",
    }

    completed, failed = RunCompleted.model_validate(fields), RunFailed.model_validate(fields)

    assert (completed.event_type, failed.event_type) == ("RUN_COMPLETED", "RUN_FAILED")
    assert completed.model_dump() == failed.model_dump()


def test_a_registered_fact_keeps_value_unit_and_direction() -> None:
    fact = Fact(
        fact_id="F2-3",
        kind=FactKind.AMOUNT,
        value=Decimal("-365710362.65"),
        unit="USD",
        label="Revenue variance",
        favorable=False,
        magnitude=Magnitude.DOWN,
        provenance=Provenance(
            tool_call_id="tc-2", tool="compare", arguments_sha256="0" * 64, row_key="", field=""
        ),
    )

    registered = RegisteredFact.of(fact)

    assert registered.model_dump() == {
        "fact_id": "F2-3",
        "kind": "AMOUNT",
        "value": "-365710362.65",
        "unit": "USD",
        "favorable": False,
        "magnitude": "DOWN",
    }
