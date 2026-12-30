"""Run one question through the agent as an audited run (spec 9.2, 10).

The dataset_id comes from the API (ownership and readiness already checked) and is written
into the state once; nodes cannot change it. Any failure ends the run as `failed` with a
clear message, and nothing unverified is returned.
"""

import time
import uuid
from typing import Any

from sqlalchemy import text

from app.agent.graph import MAX_STEPS, RUN_TIMEOUT_SECONDS, build_graph
from app.agent.nodes import Deps
from app.agent.nodes.adhoc import SqlRepairsExhausted
from app.agent.nodes.answer import TemplateVerificationError
from app.api.runs import json_numbers
from app.audit import store
from app.audit.steps import RunTimeout, StateViolation, StepLimitExceeded
from app.db import app_engine
from app.llm.base import LLMError, LLMOutputError, LLMProvider
from app.metrics.engine import DatasetInfo, MetricError
from app.rca.engine import RcaError

# Graph-level safety net above the per-node step limit (LangGraph counts supersteps).
RECURSION_LIMIT = MAX_STEPS + 5


def prior_intent(
    user_id: int,
    dataset_id: int,
    conversation_id: uuid.UUID | None,
    visitor: str | None = None,
) -> dict[str, Any] | None:
    """The resolved intent of the conversation's last successful run (for follow-ups)."""
    if conversation_id is None:
        return None
    with app_engine().connect() as conn:
        return conn.execute(
            text(
                "SELECT answer -> 'intent' FROM meta.audit_runs WHERE conversation_id = :c "
                "AND user_id = :u AND dataset_id = :d AND status = 'succeeded' "
                "AND visitor IS NOT DISTINCT FROM CAST(:v AS text) "
                "AND answer ? 'intent' ORDER BY started_at DESC LIMIT 1"
            ),
            {"c": conversation_id, "u": user_id, "d": dataset_id, "v": visitor},
        ).scalar_one_or_none()


def run_queries(run_id: uuid.UUID) -> list[dict[str, Any]]:
    with app_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT q.query_id, s.node, q.origin, q.metric_key, q.sql_text, "
                "q.validation_status, q.rejection_reason, q.execution_status, q.row_count, "
                "q.truncated, q.latency_ms FROM meta.audit_queries q "
                "LEFT JOIN meta.audit_steps s ON s.step_id = q.step_id "
                "WHERE q.run_id = :r ORDER BY q.query_id"
            ),
            {"r": run_id},
        ).mappings()
        return [dict(r) for r in rows]


def _failure_message(exc: Exception) -> str:
    if isinstance(exc, LLMOutputError):
        return "The question could not be understood: the language model returned invalid output."
    if isinstance(exc, LLMError):
        return f"The language model could not be reached: {exc}"
    if isinstance(exc, MetricError | RcaError):
        return f"The analysis could not run: {exc}"
    if isinstance(exc, SqlRepairsExhausted):
        return "No valid query could be written for this question after 2 repairs."
    if isinstance(exc, TemplateVerificationError):
        return "No answer passed verification, so none is returned."
    if isinstance(exc, StepLimitExceeded | RunTimeout | StateViolation):
        return f"The run was stopped: {exc}"
    return "The question could not be answered because of an internal error."


def run_question(
    llm: LLMProvider,
    user_id: int,
    ds: DatasetInfo,
    question: str,
    *,
    conversation_id: uuid.UUID | None = None,
    visitor: str | None = None,
    nodes: dict[str, Any] | None = None,
    max_steps: int = MAX_STEPS,
) -> dict[str, Any]:
    conversation_id = conversation_id or uuid.uuid4()
    ctx = store.start_run(
        user_id,
        ds.dataset_id,
        route="agent",
        question=question,
        conversation_id=conversation_id,
        visitor=visitor,
    )
    state: dict[str, Any] = {
        "run_id": ctx.run_id,
        "user_id": user_id,
        "dataset_id": ds.dataset_id,
        "question": question,
        "prior_intent": prior_intent(user_id, ds.dataset_id, conversation_id, visitor),
        "deadline": time.monotonic() + RUN_TIMEOUT_SECONDS,
        "warnings": [],
        "query_ids": [],
        "rca": None,
        "adhoc": None,
        "ml": None,
        "sql": None,
        "sql_feedback": [],
        "draft": None,
        "verification": None,
        "answer_feedback": [],
        "fallback": False,
        "sql_attempts": 0,
        "answer_attempts": 0,
        "steps": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }
    graph = build_graph(Deps(llm=llm, ds=ds), nodes, max_steps=max_steps)
    try:
        final = graph.invoke(state, {"recursion_limit": RECURSION_LIMIT})
    except Exception as exc:
        message = _failure_message(exc)
        store.finish_run(
            ctx,
            "failed",
            f"{message} ({type(exc).__name__}: {exc})"[:2000],
            llm_model=getattr(llm, "model", None),
        )
        return {
            "run_id": str(ctx.run_id),
            "conversation_id": str(conversation_id),
            "status": "failed",
            "answer": {"summary": message, "findings": [], "caveats": []},
            "evidence": [],
            "queries": run_queries(ctx.run_id),
        }

    answer = final["answer"]
    evidence = final.get("evidence") or []
    intent = final.get("intent") or {}
    store.finish_run(
        ctx,
        "succeeded",
        route=final["route"],
        intent=intent.get("intent"),
        llm_model=final.get("llm_model"),
        prompt_tokens=final.get("prompt_tokens"),
        completion_tokens=final.get("completion_tokens"),
        answer={
            "answer": answer,
            "intent": intent,
            "periods": final.get("periods"),
            "evidence": evidence,
        },
        verification=final.get("verification"),
    )
    return json_numbers(
        {
            "run_id": str(ctx.run_id),
            "conversation_id": str(conversation_id),
            "status": "succeeded",
            "route": final["route"],
            "answer": answer,
            "verification": final.get("verification"),
            "evidence": evidence,
            "queries": run_queries(ctx.run_id),
        }
    )
