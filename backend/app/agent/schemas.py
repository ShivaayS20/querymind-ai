"""Agent schemas: the classifier's Intent (spec 9.1) and the graph state (spec 9.2).

`Intent` is what the LLM may return. Its `metric_keys` enum is built from the metric
registry at startup (`intent_model()`), so the model can only name registered metrics. It
has no field for a dataset_id or SQL, and unknown fields are ignored.
"""

import uuid
from datetime import date
from functools import lru_cache
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field, create_model

from app.metrics.registry import get_registry

IntentName = Literal["metric_lookup", "rca", "adhoc", "forecast", "anomaly", "unsupported"]
Dimension = Literal["category", "region", "state", "customer_type"]
# Things people ask a sales dataset for that no profile records. The model may only name one
# of these; the sentence the user sees is written by code.
MissingData = Literal[
    "profit", "cost", "stock", "marketing", "targets", "staff", "competitors", "reviews",
    "website_traffic",
]  # fmt: skip
DIMENSIONS: tuple[str, ...] = ("category", "region", "state", "customer_type")


class PeriodSpec(BaseModel):
    """`latest`: the last complete month. `relative`: unit + offset, where -1 is the last
    complete unit, -2 the one before it and 0 the current (usually partial) unit.
    `explicit`: start and end dates."""

    kind: Literal["latest", "relative", "explicit"]
    unit: Literal["month", "quarter", "year"] | None = None
    offset: int | None = Field(default=None, ge=-60, le=0)
    start: date | None = None
    end: date | None = None


class Periods(BaseModel):
    current: PeriodSpec | None = None
    baseline: PeriodSpec | None = None


class Filter(BaseModel):
    dimension: Dimension
    value: str = Field(max_length=100)


class IntentBase(BaseModel):
    intent: IntentName
    periods: Periods = Field(default_factory=Periods)
    dimensions: list[Dimension] = Field(default_factory=list, max_length=4)
    filters: list[Filter] = Field(default_factory=list, max_length=4)
    clarification: str | None = Field(default=None, max_length=500)
    missing_data: MissingData | None = None


@lru_cache
def intent_model() -> type[IntentBase]:
    """`Intent`, with `metric_keys` restricted to the registry's keys."""
    keys = tuple(sorted(get_registry()))
    metric_key = Literal.__getitem__(keys)  # type: ignore[attr-defined]
    return create_model(
        "Intent",
        __base__=IntentBase,
        metric_keys=(list[metric_key], Field(default_factory=list, max_length=5)),
    )


class SqlDraft(BaseModel):
    """generate_sql output: one SELECT; sqlguard decides whether it may run."""

    sql: str = Field(max_length=5000)
    explanation: str = Field(default="", max_length=500)


FindingKind = Literal["change", "contributor", "offset", "context", "caveat"]


class Finding(BaseModel):
    text: str = Field(max_length=600)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    kind: FindingKind


class AnswerDraft(BaseModel):
    """write_answer output (spec 9.5)."""

    summary: str = Field(max_length=800)
    findings: list[Finding] = Field(default_factory=list, max_length=12)
    caveats: list[str] = Field(default_factory=list, max_length=10)


class AgentState(TypedDict, total=False):
    # Set once by the API. A node that returns any of these raises StateViolation.
    run_id: uuid.UUID
    user_id: int
    dataset_id: int
    # Request
    question: str
    prior_intent: dict[str, Any] | None
    deadline: float
    # Understanding
    intent: dict[str, Any]
    periods: dict[str, Any]
    warnings: list[str]
    capabilities: dict[str, Any]
    route: str
    # Plan and results
    plan: dict[str, Any]
    query_ids: list[int]
    results: list[dict[str, Any]]
    rca: dict[str, Any] | None
    # Ad-hoc path
    context: str
    sql: str | None
    sql_feedback: list[str]
    adhoc: dict[str, Any] | None
    # Forecast / anomaly path
    ml: dict[str, Any] | None
    # Answer
    evidence: list[dict[str, Any]]
    draft: dict[str, Any] | None
    verification: dict[str, Any] | None
    answer_feedback: list[str]
    fallback: bool
    answer: dict[str, Any]
    # Counters
    sql_attempts: int
    answer_attempts: int
    steps: int
    # Usage
    llm_model: str | None
    prompt_tokens: int
    completion_tokens: int


READ_ONLY_KEYS = frozenset({"run_id", "user_id", "dataset_id"})
