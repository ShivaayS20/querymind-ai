"""Audit records (spec 10), written through app_rw: runs, steps and queries.

Audit rows never store full result sets, customer identifiers or API keys.
While an agent node runs, `current_step` holds its AuditContext, so every query the
executor records during that node links to the node's step row.
"""

import json
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from app.db import app_engine

# Columns never copied into a result preview.
ID_COLUMNS = frozenset({"customer_id", "order_id", "source_customer_ref"})
PREVIEW_ROWS = 20
SUMMARY_MAX_CHARS = 2048


@dataclass(frozen=True)
class AuditContext:
    run_id: uuid.UUID
    step_id: int | None = None


current_step: ContextVar[AuditContext | None] = ContextVar("current_step", default=None)


def json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in value]
    return value


def result_preview(columns: list[str], rows: list[tuple]) -> dict:
    """At most 20 rows, with customer and order identifiers removed."""
    keep = [i for i, c in enumerate(columns) if c.lower() not in ID_COLUMNS]
    return {
        "columns": [columns[i] for i in keep],
        "rows": [[json_safe(row[i]) for i in keep] for row in rows[:PREVIEW_ROWS]],
        "dropped_columns": [c for c in columns if c.lower() in ID_COLUMNS],
    }


def summary(value: Any) -> Any:
    """A JSON-safe summary for audit_steps, cut to 2 KB of JSON text."""
    text_value = json.dumps(json_safe(value), default=str)
    if len(text_value) <= SUMMARY_MAX_CHARS:
        return json.loads(text_value)
    return {"truncated": True, "text": text_value[: SUMMARY_MAX_CHARS - 100]}


def start_run(
    user_id: int | None,
    dataset_id: int | None,
    *,
    route: str = "api",
    question: str | None = None,
    intent: str | None = None,
    conversation_id: uuid.UUID | None = None,
    visitor: str | None = None,
) -> AuditContext:
    with app_engine().begin() as conn:
        run_id = conn.execute(
            text(
                "INSERT INTO meta.audit_runs (user_id, dataset_id, question, intent, route, "
                "conversation_id, visitor) VALUES (:u, :d, :q, :i, :r, :c, :v) RETURNING run_id"
            ),
            {
                "u": user_id,
                "d": dataset_id,
                "q": question,
                "i": intent,
                "r": route,
                "v": visitor,
                "c": conversation_id,
            },
        ).scalar_one()
    return AuditContext(run_id=run_id)


def finish_run(
    ctx: AuditContext,
    status: str,
    error: str | None = None,
    *,
    route: str | None = None,
    intent: str | None = None,
    llm_model: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    answer: dict | None = None,
    verification: dict | None = None,
) -> None:
    """Close the run. Optional fields are only written when given."""
    with app_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.audit_runs SET status = :s, error = :e, finished_at = now(), "
                "latency_ms = (EXTRACT(EPOCH FROM (now() - started_at)) * 1000)::integer, "
                "route = COALESCE(:route, route), intent = COALESCE(:intent, intent), "
                "llm_model = COALESCE(:model, llm_model), "
                "prompt_tokens = COALESCE(:pt, prompt_tokens), "
                "completion_tokens = COALESCE(:ct, completion_tokens), "
                "answer = COALESCE(CAST(:answer AS jsonb), answer), "
                "verification = COALESCE(CAST(:verification AS jsonb), verification) "
                "WHERE run_id = :id"
            ),
            {
                "s": status,
                "e": error,
                "id": ctx.run_id,
                "route": route,
                "intent": intent,
                "model": llm_model,
                "pt": prompt_tokens,
                "ct": completion_tokens,
                "answer": json.dumps(json_safe(answer)) if answer is not None else None,
                "verification": (
                    json.dumps(json_safe(verification)) if verification is not None else None
                ),
            },
        )


def start_step(run_id: uuid.UUID, seq: int, node: str, input_summary: Any) -> int:
    """Insert the step before the node runs (queries reference it). It is written as
    failed until finish_step records the outcome, so a crash never leaves it 'ok'."""
    with app_engine().begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO meta.audit_steps (run_id, seq, node, status, input_summary, error) "
                "VALUES (:run, :seq, :node, 'failed', CAST(:input AS jsonb), "
                "'step did not finish') RETURNING step_id"
            ),
            {"run": run_id, "seq": seq, "node": node, "input": json.dumps(summary(input_summary))},
        ).scalar_one()


def finish_step(
    step_id: int,
    status: str,
    *,
    attempt: int = 1,
    output_summary: Any = None,
    error: str | None = None,
    latency_ms: int | None = None,
) -> None:
    with app_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.audit_steps SET status = :s, attempt = :a, "
                "output_summary = CAST(:out AS jsonb), error = :e, latency_ms = :lat "
                "WHERE step_id = :id"
            ),
            {
                "s": status,
                "a": attempt,
                "out": json.dumps(summary(output_summary)) if output_summary is not None else None,
                "e": error,
                "lat": latency_ms,
                "id": step_id,
            },
        )


def record_query(
    ctx: AuditContext,
    *,
    origin: str,
    sql_text: str,
    params: dict | None,
    validation_status: str,
    execution_status: str,
    metric_key: str | None = None,
    rejection_reason: str | None = None,
    row_count: int | None = None,
    truncated: bool = False,
    result_preview: dict | None = None,
    latency_ms: int | None = None,
    error: str | None = None,
) -> int:
    step_id = ctx.step_id
    active = current_step.get()
    if step_id is None and active is not None and active.run_id == ctx.run_id:
        step_id = active.step_id
    with app_engine().begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO meta.audit_queries (run_id, step_id, origin, metric_key, sql_text, "
                "params, validation_status, rejection_reason, execution_status, row_count, "
                "truncated, result_preview, latency_ms, error) VALUES (:run, :step, :origin, "
                ":metric, :sql, CAST(:params AS jsonb), :vs, :rr, :es, :rc, :tr, "
                "CAST(:preview AS jsonb), :lat, :err) RETURNING query_id"
            ),
            {
                "run": ctx.run_id,
                "step": step_id,
                "origin": origin,
                "metric": metric_key,
                "sql": sql_text,
                "params": json.dumps(json_safe(params or {})),
                "vs": validation_status,
                "rr": rejection_reason,
                "es": execution_status,
                "rc": row_count,
                "tr": truncated,
                "preview": json.dumps(result_preview) if result_preview is not None else None,
                "lat": latency_ms,
                "err": error,
            },
        ).scalar_one()
