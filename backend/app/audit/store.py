"""Audit records (spec 10), written through app_rw: runs and queries.

Audit rows never store full result sets or customer identifiers.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from app.db import app_engine

# Columns never copied into a result preview.
ID_COLUMNS = frozenset({"customer_id", "order_id", "source_customer_ref"})
PREVIEW_ROWS = 20


@dataclass(frozen=True)
class AuditContext:
    run_id: uuid.UUID
    step_id: int | None = None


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


def start_run(
    user_id: int | None,
    dataset_id: int | None,
    *,
    route: str = "api",
    question: str | None = None,
) -> AuditContext:
    with app_engine().begin() as conn:
        run_id = conn.execute(
            text(
                "INSERT INTO meta.audit_runs (user_id, dataset_id, question, route) "
                "VALUES (:u, :d, :q, :r) RETURNING run_id"
            ),
            {"u": user_id, "d": dataset_id, "q": question, "r": route},
        ).scalar_one()
    return AuditContext(run_id=run_id)


def finish_run(ctx: AuditContext, status: str, error: str | None = None) -> None:
    with app_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.audit_runs SET status = :s, error = :e, finished_at = now(), "
                "latency_ms = (EXTRACT(EPOCH FROM (now() - started_at)) * 1000)::integer "
                "WHERE run_id = :id"
            ),
            {"s": status, "e": error, "id": ctx.run_id},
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
                "step": ctx.step_id,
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
