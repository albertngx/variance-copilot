"""Direction consistency check (SPEC §13.3)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from variance_copilot.agent.renderer import TOKEN, RenderError, parse_placeholder
from variance_copilot.agent.schemas import Answer
from variance_copilot.finance.variance import Magnitude
from variance_copilot.guardrails.grounding import answer_texts
from variance_copilot.tools.facts import Fact, FactLedger

WINDOW = 6

FAVOURABLE = ("favourable", "favorable", "better", "tailwind", "beat", "ahead of")
UNFAVOURABLE = (
    "unfavourable",
    "unfavorable",
    "adverse",
    "worse",
    "headwind",
    "shortfall",
    "behind",
)
UP = ("above", "higher", "increase", "increased", "up", "exceeded", "more")
DOWN = ("below", "lower", "decrease", "decreased", "down", "less", "short of")

_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n+")
_JOINER = "&'\N{RIGHT SINGLE QUOTATION MARK}"
_TOKEN = re.compile(rf"{TOKEN.pattern}|[^\W_]+(?:[{_JOINER}][^\W_]+)*")


@dataclass(frozen=True)
class _Term:
    words: tuple[str, ...]
    favorable: bool | None = None
    magnitude: Magnitude | None = None


def _terms() -> list[_Term]:
    groups: list[tuple[tuple[str, ...], bool | None, Magnitude | None]] = [
        (FAVOURABLE, True, None),
        (UNFAVOURABLE, False, None),
        (UP, None, Magnitude.UP),
        (DOWN, None, Magnitude.DOWN),
    ]
    terms = [
        _Term(tuple(phrase.split()), favorable, magnitude)
        for phrases, favorable, magnitude in groups
        for phrase in phrases
    ]
    return sorted(terms, key=lambda term: -len(term.words))


_TERMS = _terms()


@dataclass(frozen=True)
class _Found:
    start: int
    end: int
    text: str
    term: _Term


def direction_violations(answer: Answer, facts: FactLedger) -> list[str]:
    """Direction words that contradict the variance fact they describe."""
    return [
        violation
        for location, text in answer_texts(answer)
        for sentence in _SENTENCE_END.split(text)
        for violation in _sentence_violations(location, sentence, facts)
    ]


def _sentence_violations(location: str, sentence: str, facts: FactLedger) -> Iterator[str]:
    tokens = [match[0] for match in _TOKEN.finditer(sentence)]
    found = list(_direction_words(tokens))
    for position, token in enumerate(tokens):
        fact = _variance_fact(token, facts)
        if fact is None:
            continue
        for word in _nearest(found, position):
            if (message := _mismatch(word, fact)) is not None:
                yield f'{location}: "{word.text}" does not fit {token}: {message}'


def _direction_words(tokens: list[str]) -> Iterator[_Found]:
    lowered = [token.lower() for token in tokens]
    position = 0
    while position < len(lowered):
        term = next(
            (t for t in _TERMS if tuple(lowered[position : position + len(t.words)]) == t.words),
            None,
        )
        if term is None:
            position += 1
            continue
        end = position + len(term.words) - 1
        yield _Found(position, end, " ".join(tokens[position : end + 1]), term)
        position = end + 1


def _variance_fact(token: str, facts: FactLedger) -> Fact | None:
    body = TOKEN.fullmatch(token)
    if body is None:
        return None
    try:
        placeholder = parse_placeholder(body["body"])
    except RenderError:
        return None
    fact = facts.get(placeholder.fact_id)
    if fact is None or fact.favorable is None or fact.magnitude is None:
        return None
    return fact


def _nearest(found: list[_Found], position: int) -> list[_Found]:
    distances = [(max(word.start - position, position - word.end), word) for word in found]
    within = [(distance, word) for distance, word in distances if distance <= WINDOW]
    if not within:
        return []
    closest = min(distance for distance, _ in within)
    return [word for distance, word in within if distance == closest]


def _mismatch(word: _Found, fact: Fact) -> str | None:
    term = word.term
    if term.favorable is not None and term.favorable != fact.favorable:
        if fact.favorable:
            return f'{fact.fact_id} is favourable; use a word such as "favourable" or "better"'
        return f'{fact.fact_id} is unfavourable; use a word such as "unfavourable" or "adverse"'
    if term.magnitude is None or term.magnitude is fact.magnitude:
        return None
    if fact.magnitude is Magnitude.UP:
        return f'{fact.fact_id} is an increase; use a word such as "above" or "higher"'
    if fact.magnitude is Magnitude.DOWN:
        return f'{fact.fact_id} is a decrease; use a word such as "below" or "lower"'
    return f"{fact.fact_id} is flat; do not describe it as up or down"
