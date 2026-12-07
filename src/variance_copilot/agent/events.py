"""Where a run's audit events go: the hash-chained writer, or memory in tests (SPEC §15.1)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from variance_copilot.audit.events import EventPayload, EventType
from variance_copilot.tools.facts import Fact


class RunEvents(Protocol):
    def emit(self, payload: EventPayload, facts: Sequence[Fact] = ()) -> None: ...


@dataclass(frozen=True)
class RunEvent:
    payload: EventPayload
    facts: tuple[Fact, ...] = ()

    @property
    def event_type(self) -> EventType:
        return self.payload.event_type


@dataclass
class MemoryEvents:
    """Keeps a run's events in order, for tests and runs without a database."""

    events: list[RunEvent] = field(default_factory=list)

    def emit(self, payload: EventPayload, facts: Sequence[Fact] = ()) -> None:
        self.events.append(RunEvent(payload, tuple(facts)))

    @property
    def types(self) -> list[EventType]:
        return [event.event_type for event in self.events]
