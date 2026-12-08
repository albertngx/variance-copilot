from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from variance_copilot.agent.schemas import Answer
from variance_copilot.finance.variance import Magnitude
from variance_copilot.guardrails.grounding import answer_texts, grounding_violations, raw_numerals
from variance_copilot.tools.facts import Fact, FactKind, FactLedger, Provenance


@pytest.mark.parametrize(
    "text",
    [
        "Revenue for FY2026 against FY25 and FY 2026.",
        "The FY2025\N{EN DASH}26 trend and FY2025-2026 range.",
        "Compared with 2025.",
        "Periods P05, Q3 and H1.",
        "From P05\N{EN DASH}P09 and P01-P09 YTD.",
        "Posted on 1 May 2026 and on 1 September.",
        "Posted on the 3rd of March 2026.",
        "Posted on 2026-05-01 and on July 29, 2026.",
        "In June 2026 and in Sept. 2026.",
        "Company codes US10 and CH10.",
        "Cost centers CH10-RD-ONC and IE10-MFG-QA.",
        "Account 40110000 and GL 50020000.",
        "WBS RD-ONK-P3-01 and material RES-200MCG-1.",
        "Vendor V300001 under BUD26, FC126 and FC226.",
        "Document CH10/2026/1900004211.",
        "Per POL-005 §4.2 and § 3.",
        "Under IFRS 15, IAS 38, IFRS9 and IFRIC 22.",
        "US10's result.",
        "Placeholders {{F1-1|abs}}, {{F12-34|pct}} and {{F3-2}} are not numerals.",
    ],
)
def test_allowlisted_identifiers_are_not_raw_numerals(text: str) -> None:
    assert raw_numerals(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("CARDIVEX declined by nearly 38%.", ["38%"]),
        ("Down 38 % on budget.", ["38 %"]),
        ("Sales fell USD 41.2m.", ["41.2m"]),
        ("Sales fell $41m and €18.0m.", ["41m", "18.0m"]),
        ("Sales fell USD41m.", ["41m"]),
        ("A shortfall of 1,234,567.", ["1,234,567"]),
        ("RESPIRA batch 24-0711 was written off.", ["24-0711"]),
        ("Margin fell 2.4 pp.", ["2.4"]),
        ("Three brands, of which 3 missed.", ["3"]),
        ("A cost of EUR 50020000.", ["50020000"]),
        ("Volumes grew 2026% and $2026.", ["2026%", "2026"]),
        ("A ratio of 0.2026.", ["0.2026"]),
        ("Posted on 41 May.", ["41"]),
        ("Ranked 3rd of 12.", ["3rd", "12"]),
        ("US10x is not a code.", ["10x"]),
        ("Fell {{F1-1|abs}} or 7.5%, then 7.5% again.", ["7.5%"]),
    ],
)
def test_numbers_outside_the_allowlist_are_raw_numerals(text: str, expected: list[str]) -> None:
    assert raw_numerals(text) == expected


def fact(
    fact_id: str,
    kind: FactKind = FactKind.AMOUNT,
    *,
    favorable: bool | None = None,
    magnitude: Magnitude | None = None,
) -> Fact:
    return Fact(
        fact_id=fact_id,
        kind=kind,
        value=Decimal("-41200000"),
        unit="%" if kind is FactKind.PERCENT else "USD",
        label=fact_id,
        favorable=favorable,
        magnitude=magnitude,
        provenance=Provenance(
            tool_call_id="tc-1", tool="compare", arguments_sha256="0" * 64, row_key="", field=""
        ),
    )


LEDGER = FactLedger()
LEDGER.add(
    [
        fact("F1-1", favorable=False, magnitude=Magnitude.DOWN),
        fact("F1-2", FactKind.PERCENT, favorable=False, magnitude=Magnitude.DOWN),
        fact("F1-3"),
        fact("F1-4", favorable=True),
    ]
)


def answer(**overrides: Any) -> Answer:
    driver = {
        "title": "Lower CARDIVEX volume",
        "impact_fact_id": "F1-1",
        "classification": "VOLUME",
        "narrative": "Volumes fell {{F1-2|abspct}} in Q3; actual sales were {{F1-3}}.",
        "recurrence": "RECURRING",
        "evidence_fact_ids": ["F1-3"],
    }
    body: dict[str, Any] = {
        "headline": "US10 net sales were {{F1-1|abs}} below BUD26.",
        "scope": {
            "company_codes": ["US10"],
            "period_label": "FY2026 P01-P09 YTD",
            "comparison": "BUD26",
            "currency_basis": "GC",
            "basis": "IFRS",
        },
        "drivers": [driver | overrides.pop("driver", {})],
        "caveats": ["Periods P01-P09 are closed as of 2026-10-09."],
        "follow_up_questions": ["What drove CARDIVEX in Q3?"],
    }
    return Answer.model_validate(body | overrides)


def test_a_grounded_answer_has_no_violations() -> None:
    assert grounding_violations(answer(), LEDGER) == []


def test_every_text_field_is_checked_with_its_location() -> None:
    found = grounding_violations(
        answer(
            headline="Sales fell 5%.",
            driver={"title": "Lost 2 tenders", "narrative": "Down 3 points."},
            caveats=["About 4m was deferred."],
            follow_up_questions=["Why did CARDIVEX decline by nearly 38%?"],
        ),
        LEDGER,
    )

    assert found == [
        "headline: raw number 5%; use a placeholder or remove it",
        "drivers.0.title: raw number 2; use a placeholder or remove it",
        "drivers.0.narrative: raw number 3; use a placeholder or remove it",
        "caveats.0: raw number 4m; use a placeholder or remove it",
        "follow_up_questions.0: raw number 38%; use a placeholder or remove it",
    ]


def test_scope_fields_are_checked_too() -> None:
    body = answer().model_dump()
    body["scope"] |= {"period_label": "Last 9 months", "comparison": "budget 2"}

    assert grounding_violations(Answer.model_validate(body), LEDGER) == [
        "scope.period_label: raw number 9; use a placeholder or remove it",
        "scope.comparison: raw number 2; use a placeholder or remove it",
    ]


def test_placeholders_must_resolve_and_fit_the_fact_kind() -> None:
    found = grounding_violations(
        answer(
            headline="Sales fell {{F7-1|abs}} or {{F1-1|pct}} ({{F1-1|half}}).",
            follow_up_questions=["Why {{ F1-1 }}?"],
        ),
        LEDGER,
    )

    assert found == [
        "headline: no fact F7-1 in this run",
        "headline: {{F1-1|pct}} is not allowed for a AMOUNT fact; use {{F1-1}} or {{F1-1|abs}}",
        "headline: unknown modifier in {{F1-1|half}}",
        "follow_up_questions.0: malformed placeholder {{ F1-1 }}",
    ]


def test_driver_fact_ids_must_exist() -> None:
    found = grounding_violations(
        answer(driver={"impact_fact_id": "F8-2", "evidence_fact_ids": ["F1-3", "F9-1"]}), LEDGER
    )

    assert found == ["drivers.0: no fact F8-2 in this run", "drivers.0: no fact F9-1 in this run"]


@pytest.mark.parametrize("impact", ["F1-3", "F1-4"])
def test_the_driver_impact_must_be_a_variance_fact(impact: str) -> None:
    found = grounding_violations(answer(driver={"impact_fact_id": impact}), LEDGER)

    assert found == [
        f"drivers.0: impact_fact_id {impact} is not a variance fact; "
        "use a fact that has favorable and magnitude"
    ]


def test_a_variance_percentage_is_a_valid_impact() -> None:
    assert grounding_violations(answer(driver={"impact_fact_id": "F1-2"}), LEDGER) == []


def test_answer_texts_cover_every_free_text_field() -> None:
    locations = [location for location, _ in answer_texts(answer())]

    assert locations == [
        "headline",
        "scope.period_label",
        "scope.comparison",
        "drivers.0.title",
        "drivers.0.narrative",
        "caveats.0",
        "follow_up_questions.0",
    ]


@pytest.mark.parametrize(
    ("headline", "expected"),
    [
        (
            "{{F1-2|abs}}",
            "{{F1-2|abs}} is not allowed for a PERCENT fact; use {{F1-2|pct}} or {{F1-2|abspct}}",
        ),
        (
            "{{F1-2}}",
            "{{F1-2}} is not allowed for a PERCENT fact; use {{F1-2|pct}} or {{F1-2|abspct}}",
        ),
        (
            "{{F1-1|pp}}",
            "{{F1-1|pp}} is not allowed for a AMOUNT fact; use {{F1-1}} or {{F1-1|abs}}",
        ),
    ],
)
def test_a_kind_mismatch_names_the_placeholders_that_fit(headline: str, expected: str) -> None:
    assert grounding_violations(answer(headline=headline), LEDGER) == [f"headline: {expected}"]
