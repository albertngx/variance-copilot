from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from variance_copilot.agent.schemas import Answer
from variance_copilot.finance.variance import Magnitude
from variance_copilot.guardrails.direction import direction_violations
from variance_copilot.tools.facts import Fact, FactKind, FactLedger, Provenance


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


SALES_DOWN = "F1-1"
COSTS_UP = "F2-1"
SAVINGS = "F3-1"
SALES_PCT_DOWN = "F1-2"
FLAT = "F4-1"
ACTUAL = "F1-3"

LEDGER = FactLedger()
LEDGER.add(
    [
        fact(SALES_DOWN, favorable=False, magnitude=Magnitude.DOWN),
        fact(SALES_PCT_DOWN, FactKind.PERCENT, favorable=False, magnitude=Magnitude.DOWN),
        fact(ACTUAL),
    ]
)
LEDGER.add([fact(COSTS_UP, favorable=False, magnitude=Magnitude.UP)])
LEDGER.add([fact(SAVINGS, favorable=True, magnitude=Magnitude.DOWN)])
LEDGER.add([fact(FLAT, favorable=True, magnitude=Magnitude.FLAT)])


def answer(headline: str, **overrides: Any) -> Answer:
    driver = {
        "title": "Lower CARDIVEX volume",
        "impact_fact_id": SALES_DOWN,
        "classification": "VOLUME",
        "narrative": "Volumes fell after the loss of exclusivity.",
        "recurrence": "RECURRING",
    }
    body: dict[str, Any] = {
        "headline": headline,
        "scope": {
            "company_codes": ["US10"],
            "period_label": "FY2026 P01-P09 YTD",
            "comparison": "BUD26",
            "currency_basis": "GC",
            "basis": "IFRS",
        },
        "drivers": [driver | overrides.pop("driver", {})],
    }
    return Answer.model_validate(body | overrides)


def violations(headline: str) -> list[str]:
    return direction_violations(answer(headline), LEDGER)


@pytest.mark.parametrize(
    "headline",
    [
        "R&D costs were {{F2-1|abs}} above budget.",
        "Sales were {{F1-1|abs}} below budget.",
        "Sales came in {{F1-1|abs}} short of budget.",
        "An unfavourable {{F1-1|abs}} variance to budget.",
        "An unfavorable variance of {{F1-1|abs}}.",
        "Costs exceeded budget by {{F2-1|abs}}, an adverse result.",
        "Lower freight gave a favourable {{F3-1|abs}} against budget.",
        "Freight savings of {{F3-1|abs}} put US10 ahead of budget.",
        "Sales were {{F1-2|abspct}} lower than BUD26.",
        "Sales were {{F1-1}} against budget.",
        "Actual sales were {{F1-3}}, well above the prior year.",
        "Sales were flat at {{F4-1|abs}} against budget.",
        "Revenue rose in Q3. Sales were {{F1-1|abs}} below budget.",
    ],
)
def test_consistent_wording_passes(headline: str) -> None:
    assert violations(headline) == []


def test_above_budget_fails_for_a_decrease() -> None:
    assert violations("Sales were {{F1-1|abs}} above budget.") == [
        'headline: "above" does not fit {{F1-1|abs}}: F1-1 is a decrease; '
        'use a word such as "below" or "lower"'
    ]


def test_below_budget_fails_for_an_increase() -> None:
    assert violations("R&D costs were {{F2-1|abs}} below budget.") == [
        'headline: "below" does not fit {{F2-1|abs}}: F2-1 is an increase; '
        'use a word such as "above" or "higher"'
    ]


def test_favourable_words_are_checked_against_favourability() -> None:
    assert violations("A favourable {{F2-1|abs}} cost variance.") == [
        'headline: "favourable" does not fit {{F2-1|abs}}: F2-1 is unfavourable; '
        'use a word such as "unfavourable" or "adverse"'
    ]
    assert violations("A {{F3-1|abs}} headwind from freight.") == [
        'headline: "headwind" does not fit {{F3-1|abs}}: F3-1 is favourable; '
        'use a word such as "favourable" or "better"'
    ]


def test_a_flat_variance_is_neither_up_nor_down() -> None:
    assert violations("Costs were {{F4-1|abs}} higher than budget.") == [
        'headline: "higher" does not fit {{F4-1|abs}}: F4-1 is flat; '
        "do not describe it as up or down"
    ]


def test_phrases_count_as_one_direction_word() -> None:
    assert violations("Costs came in {{F2-1|abs}} short of budget.") == [
        'headline: "short of" does not fit {{F2-1|abs}}: F2-1 is an increase; '
        'use a word such as "above" or "higher"'
    ]


def test_only_the_nearest_direction_word_is_checked() -> None:
    assert violations("Sales were higher in Q1 but ended {{F1-1|abs}} below budget.") == []


def test_words_at_the_same_distance_are_all_checked() -> None:
    assert violations("An unfavourable {{F2-1|abs}} increase in R&D.") == []
    assert violations("A favourable {{F2-1|abs}} increase in R&D.") == [
        'headline: "favourable" does not fit {{F2-1|abs}}: F2-1 is unfavourable; '
        'use a word such as "unfavourable" or "adverse"'
    ]


def test_words_more_than_six_tokens_away_are_ignored() -> None:
    assert violations("Sales were {{F1-1|abs}} against the plan set in March, above.") == []
    assert violations("Sales were {{F1-1|abs}} against the plan set in, above.") == [
        'headline: "above" does not fit {{F1-1|abs}}: F1-1 is a decrease; '
        'use a word such as "below" or "lower"'
    ]


def test_the_window_stops_at_the_end_of_the_sentence() -> None:
    assert violations("Sales were {{F1-1|abs}}. Costs were higher.") == []
    assert violations("Sales were {{F1-1|abs}}; costs were higher.") == []


def test_each_placeholder_is_checked_against_its_own_fact() -> None:
    headline = "Sales were {{F1-1|abs}} below budget while costs were {{F2-1|abs}} higher."

    assert violations(headline) == []


def test_unknown_and_malformed_placeholders_are_left_to_grounding() -> None:
    assert violations("Sales were {{F9-9|abs}} above budget, {{ F1-1 }} above.") == []


def test_every_text_field_is_checked_with_its_location() -> None:
    found = direction_violations(
        answer(
            "Sales were {{F1-1|abs}} below budget.",
            driver={"narrative": "Volumes were {{F1-2|abspct}} up on budget."},
            caveats=["Costs ran {{F2-1|abs}} lower."],
        ),
        LEDGER,
    )

    assert found == [
        'drivers.0.narrative: "up" does not fit {{F1-2|abspct}}: F1-2 is a decrease; '
        'use a word such as "below" or "lower"',
        'caveats.0: "lower" does not fit {{F2-1|abs}}: F2-1 is an increase; '
        'use a word such as "above" or "higher"',
    ]
