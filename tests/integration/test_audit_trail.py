"""Hash-chained audit writer and verification (M5-01, M5-02) against PostgreSQL."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import sqlalchemy.exc
from sqlalchemy import Connection, Engine, create_engine, text
from typer.testing import CliRunner

from variance_copilot.audit.chain import GENESIS
from variance_copilot.audit.events import FactsRegistered, RegisteredFact, RepairRequested
from variance_copilot.audit.verify import ChainBreak, verify_chain
from variance_copilot.audit.writer import AuditWriter, RunAudit
from variance_copilot.cli import app
from variance_copilot.config import get_settings
from variance_copilot.db import sqlalchemy_url
from variance_copilot.db.session import app_transaction, auditor_transaction
from variance_copilot.tools.facts import Fact, FactKind, Provenance

type AppTransactions = Callable[[Connection], Callable[[], AbstractContextManager[Connection]]]

WRITERS, EVENTS_EACH = 4, 20


@pytest.fixture(scope="module")
def engine(migrated_url: str) -> Iterator[Engine]:
    engine = create_engine(sqlalchemy_url(migrated_url))
    yield engine
    engine.dispose()


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    """A transaction rolled back after the test, so tampering never reaches other tests."""
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def writer(conn: Connection, app_transactions: AppTransactions) -> AuditWriter:
    return AuditWriter(app_transactions(conn))


def repair(n: int) -> RepairRequested:
    return RepairRequested(violations=[f"violation {n}"])


def fact(fact_id: str, value: str = "-41200000.1234567891") -> Fact:
    return Fact(
        fact_id=fact_id,
        kind=FactKind.AMOUNT,
        value=Decimal(value),
        unit="USD",
        label="Net sales variance US10 YTD P09 2026",
        provenance=Provenance(
            tool_call_id="tc-1",
            tool="compare",
            arguments_sha256="a" * 64,
            row_key="US10",
            field="delta",
        ),
    )


def test_events_of_a_run_are_numbered_and_linked(writer: AuditWriter, conn: Connection) -> None:
    run = RunAudit(writer, uuid4(), "analyst_us")
    first = writer.append(run.run_id, run.actor, repair(1))
    second = writer.append(run.run_id, run.actor, repair(2))

    assert (first.seq, second.seq) == (1, 2)
    assert second.prev_hash == first.row_hash
    assert verify_chain(conn).intact


def test_the_first_event_of_an_empty_chain_links_to_genesis(
    writer: AuditWriter, conn: Connection
) -> None:
    if conn.execute(text("SELECT count(*) FROM audit.event")).scalar_one():
        pytest.skip("the shared test database already has committed events")

    appended = writer.append(uuid4(), "analyst_us", repair(1))

    assert appended.prev_hash == GENESIS


def test_facts_are_stored_with_their_event(writer: AuditWriter, conn: Connection) -> None:
    run_id, facts = uuid4(), [fact("F1-1"), fact("F1-2", "7.5")]
    payload = FactsRegistered(tool_call_id="tc-1", facts=[RegisteredFact.of(f) for f in facts])

    writer.append(run_id, "analyst_us", payload, facts)

    rows = conn.execute(
        text("SELECT fact_id, value, label, provenance FROM audit.fact WHERE run_id = :r"),
        {"r": run_id},
    ).all()
    assert [(r.fact_id, r.value, r.label) for r in rows] == [
        ("F1-1", Decimal("-41200000.1234567891"), facts[0].label),
        ("F1-2", Decimal("7.5000000000"), facts[1].label),
    ]
    assert rows[0].provenance == facts[0].provenance.model_dump()


def test_an_event_whose_facts_fail_is_not_written(writer: AuditWriter, conn: Connection) -> None:
    run_id, facts = uuid4(), [fact("F1-1")]
    payload = FactsRegistered(tool_call_id="tc-1", facts=[RegisteredFact.of(f) for f in facts])
    writer.append(run_id, "analyst_us", payload, facts)

    with pytest.raises(sqlalchemy.exc.IntegrityError):
        writer.append(run_id, "analyst_us", payload, facts)

    count = conn.execute(
        text("SELECT count(*) FROM audit.event WHERE run_id = :r"), {"r": run_id}
    ).scalar_one()
    assert count == 1


def test_concurrent_writers_keep_one_valid_chain(engine: Engine) -> None:
    writer = AuditWriter(lambda: app_transaction(engine))
    runs = [uuid4() for _ in range(WRITERS)]

    def write(run_id: UUID) -> None:
        for n in range(EVENTS_EACH):
            writer.append(run_id, "analyst_us", repair(n))

    with ThreadPoolExecutor(WRITERS) as pool:
        list(pool.map(write, runs))

    with auditor_transaction(engine) as conn:
        report = verify_chain(conn)
        seqs = conn.execute(
            text(
                "SELECT run_id, array_agg(seq ORDER BY event_id) AS seqs FROM audit.event "
                "WHERE run_id = ANY(:runs) GROUP BY run_id"
            ),
            {"runs": runs},
        ).all()
    assert report.intact, report.broken
    assert report.events >= WRITERS * EVENTS_EACH
    assert {row.run_id: row.seqs for row in seqs} == {
        run: list(range(1, EVENTS_EACH + 1)) for run in runs
    }


def _tamper(conn: Connection, statement: str, event_id: int) -> None:
    conn.execute(text("ALTER TABLE audit.event DISABLE TRIGGER event_append_only"))
    conn.execute(text(statement), {"id": event_id})
    conn.execute(text("ALTER TABLE audit.event ENABLE TRIGGER event_append_only"))


def test_an_edited_payload_breaks_the_chain_at_that_event(
    writer: AuditWriter, conn: Connection
) -> None:
    run_id = uuid4()
    _, middle, _ = (writer.append(run_id, "analyst_us", repair(n)) for n in range(3))

    _tamper(
        conn,
        'UPDATE audit.event SET payload = \'{"violations": ["edited"]}\' WHERE event_id = :id',
        middle.event_id,
    )

    assert verify_chain(conn).broken == ChainBreak(
        middle.event_id, "row_hash does not match the event's content"
    )


def test_a_deleted_event_breaks_the_chain_at_the_next_one(
    writer: AuditWriter, conn: Connection
) -> None:
    run_id = uuid4()
    _, middle, last = (writer.append(run_id, "analyst_us", repair(n)) for n in range(3))

    _tamper(conn, "DELETE FROM audit.event WHERE event_id = :id", middle.event_id)

    assert verify_chain(conn).broken == ChainBreak(
        last.event_id, "prev_hash does not match the previous event's row_hash"
    )


def test_a_range_is_verified_from_its_first_event(writer: AuditWriter, conn: Connection) -> None:
    run_id = uuid4()
    events = [writer.append(run_id, "analyst_us", repair(n)) for n in range(4)]

    report = verify_chain(conn, events[1].event_id, events[2].event_id)

    assert (report.events, report.first_event, report.last_event, report.head) == (
        2,
        events[1].event_id,
        events[2].event_id,
        events[2].row_hash,
    )


def test_the_auditor_reads_audit_but_not_the_ledger(engine: Engine) -> None:
    with auditor_transaction(engine) as conn:
        conn.execute(text("SELECT count(*) FROM audit.event")).scalar_one()

    with auditor_transaction(engine) as conn, pytest.raises(sqlalchemy.exc.ProgrammingError):
        conn.execute(text("SELECT count(*) FROM fin.journal_line"))


def test_vc_audit_verify_reports_an_intact_chain(
    engine: Engine, migrated_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    AuditWriter(lambda: app_transaction(engine)).append(uuid4(), "analyst_us", repair(0))
    monkeypatch.setenv("VC_DATABASE_URL", migrated_url)
    get_settings.cache_clear()
    try:
        result = CliRunner().invoke(app, ["audit", "verify"])
    finally:
        get_settings.cache_clear()

    assert result.exit_code == 0, result.output
    assert result.output.startswith("audit chain intact: ")
