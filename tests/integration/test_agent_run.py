from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Connection, text

from variance_copilot import __version__
from variance_copilot.agent.loop import Agent, DataInfo
from variance_copilot.agent.providers.base import Completion, Message, ToolCall, ToolSpec, Usage
from variance_copilot.agent.runs import PostgresRunStore
from variance_copilot.audit.verify import verify_chain
from variance_copilot.audit.writer import AuditWriter, RunAudit
from variance_copilot.config import ModelPrice, Role
from variance_copilot.finance.periods import Period
from variance_copilot.finance.reference import ReportingCalendar
from variance_copilot.mcp.client import open_tool_client
from variance_copilot.tools.context import Principal
from variance_copilot.tools.session import ToolSession

pytestmark = pytest.mark.anyio

ANALYST_US = Principal("analyst_us", frozenset({Role.ANALYST}), frozenset({"US10"}))
COMPARE = {
    "scope": {"company_codes": ["US10"]},
    "period": {"fiscal_year": 2026, "period": 9, "view": "YTD"},
    "comparison": "BUD26",
}
USAGE = Usage(input_tokens=1000, output_tokens=100)


class CompareThenAnswer:
    """Calls ``compare`` once, then answers with the first amount fact it returned."""

    name = "scripted"

    def complete(
        self,
        messages: list[Message],
        tools: list[ToolSpec],
        *,
        response_schema: dict[str, Any] | None,
        temperature: float,
        max_output_tokens: int,
        timeout_s: float,
    ) -> Completion:
        results = [m for m in messages if m.role == "tool"]
        if not results:
            call = ToolCall("call-1", "compare", COMPARE)
            return Completion(Message("assistant", "", (call,)), "tool_use", USAGE, "m")
        facts = json.loads(results[-1].content)["facts"]
        fact_id = next(f["fact_id"] for f in facts if f["kind"] == "AMOUNT")
        return Completion(Message("assistant", _answer(fact_id)), "end_turn", USAGE, "m")


def _answer(fact_id: str) -> str:
    return json.dumps(
        {
            "headline": f"US10 net sales differ from budget by {{{{{fact_id}}}}}.",
            "scope": {
                "company_codes": ["US10"],
                "period_label": "FY2026 P01-P09 YTD",
                "comparison": "BUD26",
                "currency_basis": "GC",
                "basis": "IFRS",
            },
            "drivers": [],
        }
    )


async def test_a_question_runs_through_mcp_and_records_the_run(
    ci_ledger: Connection,
    tool_session: Callable[[Connection, Principal], ToolSession],
    app_transactions: Callable[[Connection], Callable[[], AbstractContextManager[Connection]]],
) -> None:
    session = tool_session(ci_ledger, ANALYST_US)
    audit = RunAudit(AuditWriter(app_transactions(ci_ledger)), session.run_id, "analyst_us")
    agent = Agent(
        provider=CompareThenAnswer(),
        model_id="test-model",
        price=ModelPrice(input_per_mtok=Decimal("1"), output_per_mtok=Decimal("5")),
        store=PostgresRunStore(app_transactions(ci_ledger)),
        events=audit,
        data=DataInfo("test", "2026-10-09"),
        calendar=ReportingCalendar(Period(2026, 9), "BUD26", "FC226"),
        store_llm_content=True,
    )

    async with open_tool_client(session) as client:
        result = await agent.ask(
            "Why are US10 net sales below budget?",
            ANALYST_US,
            client,
            session.ledger,
            run_id=session.run_id,
        )

    assert result.status == "SUCCEEDED", result.violations
    assert result.markdown is not None
    assert result.markdown.startswith("**US10 net sales differ from budget by ")
    assert "{{" not in result.markdown
    row = ci_ledger.execute(
        text(
            "SELECT status, requested_by, company_scope, prompt_version, model_provider, "
            "model_id, input_tokens, output_tokens, cost_usd, output->>'markdown' AS markdown, "
            "finished_at IS NOT NULL AS finished FROM app.run WHERE run_id = :run_id"
        ),
        {"run_id": session.run_id},
    ).one()
    assert row._asdict() == {
        "status": "SUCCEEDED",
        "requested_by": "analyst_us",
        "company_scope": ["US10"],
        "prompt_version": "qa@2",
        "model_provider": "scripted",
        "model_id": "test-model",
        "input_tokens": 2000,
        "output_tokens": 200,
        "cost_usd": Decimal("0.003000"),
        "markdown": result.markdown,
        "finished": True,
    }
    events = ci_ledger.execute(
        text("SELECT seq, event_type, actor FROM audit.event WHERE run_id = :r ORDER BY seq"),
        {"r": session.run_id},
    ).all()
    assert [(e.seq, e.event_type) for e in events] == list(
        enumerate(
            [
                "RUN_STARTED",
                "LLM_CALL",
                "TOOL_CALL",
                "FACTS_REGISTERED",
                "LLM_CALL",
                "VALIDATION",
                "RUN_COMPLETED",
            ],
            start=1,
        )
    )
    assert {e.actor for e in events} == {"analyst_us"}
    payloads = dict(
        ci_ledger.execute(
            text(
                "SELECT event_type, payload FROM audit.event WHERE run_id = :r "
                "AND event_type IN ('TOOL_CALL', 'LLM_CALL') ORDER BY seq"
            ),
            {"r": session.run_id},
        ).all()
    )
    assert payloads["TOOL_CALL"]["caller"] == {
        "session_id": session.session_id,
        "transport": "memory",
        "client_name": "variance-copilot-orchestrator",
        "client_version": __version__,
    }
    assert payloads["LLM_CALL"]["content"]["response"]["role"] == "assistant"
    stored = ci_ledger.execute(
        text("SELECT count(*) FROM audit.fact WHERE run_id = :r"), {"r": session.run_id}
    ).scalar_one()
    assert stored == len(session.ledger) > 0
    assert verify_chain(ci_ledger).intact
