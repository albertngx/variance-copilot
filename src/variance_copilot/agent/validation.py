"""Checks a final answer before it is shown (SPEC §13)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from variance_copilot.agent.renderer import CitedChunk, RenderedAnswer, RenderError, render_answer
from variance_copilot.agent.schemas import Answer
from variance_copilot.guardrails.direction import direction_violations
from variance_copilot.guardrails.grounding import grounding_violations
from variance_copilot.tools.facts import FactLedger


@dataclass(frozen=True)
class CheckedAnswer:
    answer: Answer | None
    rendered: RenderedAnswer | None
    violations: tuple[str, ...]
    rules: dict[str, bool] = field(default_factory=dict)


def check_answer(
    text: str,
    facts: FactLedger,
    *,
    run_id: UUID,
    citations: Mapping[str, CitedChunk] | None = None,
) -> CheckedAnswer:
    """Parse the answer, check grounding, direction and citations, then render it."""
    try:
        answer = Answer.model_validate_json(text)
    except ValidationError as exc:
        violations = tuple(_schema_violation(e) for e in exc.errors())
        return CheckedAnswer(None, None, violations, {"schema": False})
    chunks = citations or {}
    results = {
        "grounding": grounding_violations(answer, facts),
        "direction": direction_violations(answer, facts),
        "citations": _citation_violations(answer, facts, chunks),
    }
    rules = {"schema": True} | {rule: not found for rule, found in results.items()}
    violations = tuple(v for found in results.values() for v in found)
    if violations:
        return CheckedAnswer(answer, None, violations, rules)
    try:
        rendered = render_answer(answer, facts, run_id=run_id, citations=chunks)
    except RenderError as exc:
        return CheckedAnswer(answer, None, (str(exc),), rules | {"render": False})
    return CheckedAnswer(answer, rendered, (), rules | {"render": True})


def _schema_violation(error: ErrorDetails) -> str:
    location = ".".join(str(part) for part in error["loc"]) or "answer"
    return f"{location}: {error['msg']}"


def _citation_violations(
    answer: Answer, facts: FactLedger, citations: Mapping[str, CitedChunk]
) -> list[str]:
    cited = [*answer.citation_ids, *(c for driver in answer.drivers for c in driver.citation_ids)]
    return [
        _citation_violation(chunk_id, facts)
        for chunk_id in dict.fromkeys(cited)
        if chunk_id not in citations
    ]


def _citation_violation(chunk_id: str, facts: FactLedger) -> str:
    if facts.get(chunk_id) is not None:
        return (
            f"citation {chunk_id} is a fact ID: citation_ids lists only document chunk IDs "
            "from search_documents; remove it, and put fact IDs in impact_fact_id or "
            "evidence_fact_ids"
        )
    return f"citation {chunk_id} was not retrieved in this run"
