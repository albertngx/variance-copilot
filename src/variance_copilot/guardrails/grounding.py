"""Numeric grounding validator (SPEC §13.2)."""

from __future__ import annotations

import re
from collections.abc import Iterator

from variance_copilot.agent.renderer import (
    ALLOWED_KINDS,
    TOKEN,
    Placeholder,
    RenderError,
    parse_placeholder,
)
from variance_copilot.agent.schemas import Answer, Driver
from variance_copilot.tools.facts import FactLedger

_DASH = "\N{EN DASH}"
_START = r"(?<![\w.,$€£])"
_END = r"(?![\w%]|[.,]\d)"
_DAY = r"(?:[12]\d|3[01]|0?[1-9])(?:st|nd|rd|th)?"
_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December"
    r"|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?"
)

_ISO_DATE = rf"{_START}\d{{4}}-\d{{2}}-\d{{2}}{_END}"
_DAY_MONTH = rf"{_START}{_DAY}\s+(?:of\s+)?{_MONTH}(?:\s+\d{{4}})?{_END}"
_MONTH_DAY = rf"\b{_MONTH}\s+{_DAY}(?:,\s+\d{{4}})?{_END}"
_DOCUMENT = rf"\b[A-Z][A-Z0-9]*/\d{{4}}/\d+{_END}"
_STANDARD = rf"\b(?:IFRS|IAS|IFRIC|SIC)\s?\d{{1,3}}{_END}"
_SECTION = rf"§\s?\d+(?:\.\d+)*{_END}"
_FISCAL_YEAR = rf"\bFY\s?\d{{2,4}}(?:[-{_DASH}]\d{{2,4}})?{_END}"
_YEAR = rf"{_START}(?:19|20)\d{{2}}{_END}"
_ACCOUNT = rf"(?<![A-Z]{{3}}\s){_START}\d{{8}}{_END}"
_CODE = r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*\b"

_IDENTIFIER = re.compile(
    "|".join(
        (
            _ISO_DATE,
            _DAY_MONTH,
            _MONTH_DAY,
            _DOCUMENT,
            _STANDARD,
            _SECTION,
            _FISCAL_YEAR,
            _YEAR,
            _ACCOUNT,
            _CODE,
        )
    )
)
_NUMERAL = re.compile(rf"\d+(?:[.,:/\-{_DASH}]\d+)*(?:\s?%|[A-Za-z]+)?")


def answer_texts(answer: Answer) -> Iterator[tuple[str, str]]:
    """Every free-text field of an answer, with its location."""
    yield "headline", answer.headline
    yield "scope.period_label", answer.scope.period_label
    yield "scope.comparison", answer.scope.comparison
    for n, driver in enumerate(answer.drivers):
        yield f"drivers.{n}.title", driver.title
        yield f"drivers.{n}.narrative", driver.narrative
    for n, caveat in enumerate(answer.caveats):
        yield f"caveats.{n}", caveat
    for n, question in enumerate(answer.follow_up_questions):
        yield f"follow_up_questions.{n}", question


def raw_numerals(text: str) -> list[str]:
    """Numerals outside placeholders that no allowlisted identifier covers."""
    rest = _IDENTIFIER.sub(" ", TOKEN.sub(" ", text))
    return list(dict.fromkeys(match[0] for match in _NUMERAL.finditer(rest)))


def grounding_violations(answer: Answer, facts: FactLedger) -> list[str]:
    """Raw numerals, unresolved or mismatched placeholders and non-variance driver impacts."""
    violations: list[str] = []
    for location, text in answer_texts(answer):
        violations += [
            f"{location}: raw number {numeral}; use a placeholder or remove it"
            for numeral in raw_numerals(text)
        ]
        violations += [
            violation
            for match in TOKEN.finditer(text)
            if (violation := _placeholder_violation(location, match["body"], facts))
        ]
    for n, driver in enumerate(answer.drivers):
        violations += _driver_violations(f"drivers.{n}", driver, facts)
    return violations


def _placeholder_violation(location: str, body: str, facts: FactLedger) -> str | None:
    try:
        placeholder = parse_placeholder(body)
    except RenderError as exc:
        return f"{location}: {exc}"
    fact = facts.get(placeholder.fact_id)
    if fact is None:
        return f"{location}: no fact {placeholder.fact_id} in this run"
    if fact.kind not in ALLOWED_KINDS[placeholder.modifier]:
        allowed = " or ".join(
            Placeholder(fact.fact_id, modifier).token
            for modifier, kinds in ALLOWED_KINDS.items()
            if fact.kind in kinds
        )
        return (
            f"{location}: {placeholder.token} is not allowed for a {fact.kind} fact; use {allowed}"
        )
    return None


def _driver_violations(location: str, driver: Driver, facts: FactLedger) -> Iterator[str]:
    for fact_id in (driver.impact_fact_id, *driver.evidence_fact_ids):
        if facts.get(fact_id) is None:
            yield f"{location}: no fact {fact_id} in this run"
    impact = facts.get(driver.impact_fact_id)
    if impact is not None and (impact.favorable is None or impact.magnitude is None):
        yield (
            f"{location}: impact_fact_id {driver.impact_fact_id} is not a variance fact; "
            "use a fact that has favorable and magnitude"
        )
