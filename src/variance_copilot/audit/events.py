"""Typed payloads for every audit event type (SPEC §15.1)."""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from variance_copilot.tools.facts import Fact

EventType = Literal[
    "RUN_STARTED",
    "SCOPE_CLASSIFIED",
    "LLM_CALL",
    "TOOL_CALL",
    "FACTS_REGISTERED",
    "RETRIEVAL",
    "VALIDATION",
    "REPAIR_REQUESTED",
    "RUN_COMPLETED",
    "RUN_FAILED",
    "ACCESS_DENIED",
    "COMMENTARY_CREATED",
    "REVISION_CREATED",
    "SUBMITTED",
    "APPROVED",
    "REJECTED",
    "SUPERSEDED",
    "VALIDATION_OVERRIDE",
    "INGESTION",
    "PROMPT_PUBLISHED",
    "CONFIG_CHANGED",
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EventPayload(_Model):
    """One audit event's payload; ``event_type`` names the row it becomes."""

    event_type: ClassVar[EventType]


class PromptRef(_Model):
    version: int
    sha256: str


class ModelRef(_Model):
    provider: str
    model_id: str


class Tokens(_Model):
    input_tokens: int
    output_tokens: int


class RunStarted(EventPayload):
    event_type: ClassVar[EventType] = "RUN_STARTED"
    kind: str
    requested_by: str
    company_scope: list[str]
    request: str
    prompts: dict[str, PromptRef]
    model: ModelRef
    configuration_sha256: str
    data_version: str


class ScopeClassified(EventPayload):
    event_type: ClassVar[EventType] = "SCOPE_CLASSIFIED"
    label: str
    method: Literal["RULES", "MODEL"]
    rationale: str


class LlmCall(EventPayload):
    event_type: ClassVar[EventType] = "LLM_CALL"
    turn: int
    provider: str
    model_id: str
    parameters: dict[str, Any]
    request_sha256: str
    response_sha256: str
    usage: Tokens
    cost_usd: str
    latency_ms: int
    stop_reason: str
    content: dict[str, Any] | None = None


class McpCaller(_Model):
    """The MCP session a tool call came through and the client the server saw on it."""

    session_id: str
    transport: str
    client_name: str | None = None
    client_version: str | None = None


class ToolCalled(EventPayload):
    event_type: ClassVar[EventType] = "TOOL_CALL"
    tool: str
    arguments: dict[str, Any]
    cached: bool
    caller: McpCaller
    tool_call_id: str | None = None
    effective_scope: dict[str, Any] | None = None
    warnings: list[str] = []
    error: dict[str, Any] | None = None
    duration_ms: int | None = None
    row_count: int | None = None


class RegisteredFact(_Model):
    fact_id: str
    kind: str
    value: str
    unit: str
    favorable: bool | None = None
    magnitude: str | None = None

    @classmethod
    def of(cls, fact: Fact) -> RegisteredFact:
        return cls(
            fact_id=fact.fact_id,
            kind=fact.kind,
            value=str(fact.value),
            unit=fact.unit,
            favorable=fact.favorable,
            magnitude=fact.magnitude,
        )


class FactsRegistered(EventPayload):
    event_type: ClassVar[EventType] = "FACTS_REGISTERED"
    tool_call_id: str
    facts: list[RegisteredFact]


class RetrievedChunk(_Model):
    chunk_id: str
    score: float


class Retrieval(EventPayload):
    event_type: ClassVar[EventType] = "RETRIEVAL"
    query: str
    filters: dict[str, Any]
    chunks: list[RetrievedChunk]


class Validation(EventPayload):
    event_type: ClassVar[EventType] = "VALIDATION"
    rules: dict[str, bool] = {}
    violations: list[str]
    placeholders: dict[str, str]


class RepairRequested(EventPayload):
    event_type: ClassVar[EventType] = "REPAIR_REQUESTED"
    violations: list[str]


class _RunEnded(EventPayload):
    status: str
    output_sha256: str
    turns: int
    tool_calls: int
    usage: Tokens
    cost_usd: str
    error: str | None = None


class RunCompleted(_RunEnded):
    event_type: ClassVar[EventType] = "RUN_COMPLETED"


class RunFailed(_RunEnded):
    event_type: ClassVar[EventType] = "RUN_FAILED"


class AccessDenied(EventPayload):
    event_type: ClassVar[EventType] = "ACCESS_DENIED"
    requested_entities: list[str]
    effective_scope: list[str]


class _CommentaryEvent(EventPayload):
    commentary_id: str
    revision: int | None = None
    reason: str | None = None


class CommentaryCreated(_CommentaryEvent):
    event_type: ClassVar[EventType] = "COMMENTARY_CREATED"


class RevisionCreated(_CommentaryEvent):
    event_type: ClassVar[EventType] = "REVISION_CREATED"


class Submitted(_CommentaryEvent):
    event_type: ClassVar[EventType] = "SUBMITTED"


class Approved(_CommentaryEvent):
    event_type: ClassVar[EventType] = "APPROVED"


class Rejected(_CommentaryEvent):
    event_type: ClassVar[EventType] = "REJECTED"


class Superseded(_CommentaryEvent):
    event_type: ClassVar[EventType] = "SUPERSEDED"


class ValidationOverride(_CommentaryEvent):
    event_type: ClassVar[EventType] = "VALIDATION_OVERRIDE"


class IngestedDocument(_Model):
    doc_id: str
    version: str
    sha256: str
    chunks: int


class Ingestion(EventPayload):
    event_type: ClassVar[EventType] = "INGESTION"
    documents: list[IngestedDocument]


class _HashChange(EventPayload):
    identifier: str
    old_sha256: str | None
    new_sha256: str


class PromptPublished(_HashChange):
    event_type: ClassVar[EventType] = "PROMPT_PUBLISHED"


class ConfigChanged(_HashChange):
    event_type: ClassVar[EventType] = "CONFIG_CHANGED"


PAYLOADS: dict[EventType, type[EventPayload]] = {
    model.event_type: model
    for model in (
        RunStarted,
        ScopeClassified,
        LlmCall,
        ToolCalled,
        FactsRegistered,
        Retrieval,
        Validation,
        RepairRequested,
        RunCompleted,
        RunFailed,
        AccessDenied,
        CommentaryCreated,
        RevisionCreated,
        Submitted,
        Approved,
        Rejected,
        Superseded,
        ValidationOverride,
        Ingestion,
        PromptPublished,
        ConfigChanged,
    )
}
