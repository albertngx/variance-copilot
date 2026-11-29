"""Thin slice (M3-10): golden cases answered on the ci profile from recorded model turns."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Connection, text

from variance_copilot.agent.loop import Agent, DataInfo, RunResult
from variance_copilot.agent.providers.base import LLMProvider
from variance_copilot.agent.providers.bedrock import BedrockProvider
from variance_copilot.agent.providers.replay import (
    DEFAULT_CASSETTE_DIR,
    RecordingProvider,
    ReplayProvider,
)
from variance_copilot.agent.runs import PostgresRunStore, model_price
from variance_copilot.audit.verify import verify_chain
from variance_copilot.audit.writer import AuditWriter, RunAudit
from variance_copilot.config import get_settings, load_dev_users, load_model_prices
from variance_copilot.finance.reference import load_reporting_calendar
from variance_copilot.mcp.client import open_tool_client
from variance_copilot.tools.context import Principal, TransactionFactory
from variance_copilot.tools.session import ToolSession

pytestmark = pytest.mark.anyio

GOLDEN = Path("eval/golden/thin_slice.yaml")
RECORDED_MODEL = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
CASES: list[dict[str, Any]] = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))

type AppTransactions = Callable[[Connection], Callable[[], AbstractContextManager[Connection]]]


def provider_for(case_id: str, record: bool) -> LLMProvider:
    cassettes = DEFAULT_CASSETTE_DIR / case_id
    if not record:
        return ReplayProvider(RECORDED_MODEL, cassettes)
    for stale in cassettes.glob("*.json.gz"):
        stale.unlink()
    live = BedrockProvider(RECORDED_MODEL, region=get_settings().aws_region)
    return RecordingProvider(live, RECORDED_MODEL, cassettes)


def persona(conn: Connection, user: str) -> Principal:
    dev = load_dev_users().users[user]
    codes = conn.execute(text("SELECT company_code FROM md.company_code")).scalars().all()
    return Principal.from_claims(user, dev.roles, dev.company_scope, codes)


async def answer(
    case: dict[str, Any],
    readers: TransactionFactory,
    session: ToolSession,
    store: PostgresRunStore,
    audit: RunAudit,
    provider: LLMProvider,
) -> RunResult:
    principal = session.principal
    codes = sorted(principal.company_scope)
    with readers(codes) as reader:
        calendar = load_reporting_calendar(reader, codes)
    agent = Agent(
        provider=provider,
        model_id=RECORDED_MODEL,
        price=model_price(load_model_prices(), RECORDED_MODEL),
        store=store,
        events=audit,
        data=DataInfo(f"ci-{case['id']}", case["as_of"]),
        calendar=calendar,
    )
    async with open_tool_client(session) as client:
        return await agent.ask(
            case["question"], principal, client, session.ledger, run_id=session.run_id
        )


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
async def test_golden_case_is_answered_with_resolved_placeholders(
    case: dict[str, Any],
    request: pytest.FixtureRequest,
    ci_ledger: Connection,
    reader_transactions: Callable[[Connection], TransactionFactory],
    tool_session: Callable[[Connection, Principal], ToolSession],
    app_transactions: AppTransactions,
) -> None:
    record = bool(request.config.getoption("--record-cassettes"))
    session = tool_session(ci_ledger, persona(ci_ledger, case["persona"]))
    audit = RunAudit(AuditWriter(app_transactions(ci_ledger)), session.run_id, case["persona"])

    result = await answer(
        case,
        reader_transactions(ci_ledger),
        session,
        PostgresRunStore(app_transactions(ci_ledger)),
        audit,
        provider_for(case["id"], record),
    )

    assert result.status == "SUCCEEDED", (result.error, result.violations)
    assert result.answer is not None
    assert result.markdown is not None
    assert "{{" not in result.markdown
    expected = case["expected"]["scope"]
    assert sorted(result.answer.scope.company_codes) == expected["company_codes"]
    assert result.answer.scope.comparison == expected["comparison"]
    stored = ci_ledger.execute(
        text("SELECT count(*) FROM audit.fact WHERE run_id = :r"), {"r": session.run_id}
    ).scalar_one()
    assert stored == len(session.ledger)
    assert verify_chain(ci_ledger).intact
