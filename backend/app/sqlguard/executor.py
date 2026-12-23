"""The only place analytical SQL runs (spec 9.3), as analyst_ro.

Sequence, on one pooled analyst_ro connection:
  BEGIN (implicit) → SET TRANSACTION READ ONLY → SET LOCAL app.dataset_id = <int>
  → SET LOCAL statement_timeout → the validated query as a prepared statement (extended
  protocol: a single statement only, bound parameters) → fetch up to max+1 rows → ROLLBACK.
Every call — rejected, failed, timed out or succeeded — writes a meta.audit_queries row.
"""

import time
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg import errors as pg_errors

from app.audit.store import AuditContext, record_query, result_preview
from app.config import get_settings
from app.db import analyst_engine, checked_dataset_id
from app.sqlguard.validator import Rejection, ValidatedSQL, validate


@dataclass
class QueryResult:
    status: str  # succeeded | rejected | failed | timeout
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    latency_ms: int = 0
    sql: str | None = None
    rejection: Rejection | None = None
    error: str | None = None
    query_id: int | None = None

    @property
    def ok(self) -> bool:
        return self.status == "succeeded"

    def dicts(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row, strict=True)) for row in self.rows]


def execute(
    dataset_id: int,
    sql: str,
    params: dict[str, Any] | None,
    origin: str,
    audit_ctx: AuditContext,
    *,
    metric_key: str | None = None,
    timeout_ms: int | None = None,
    _unsafe_allow_any_function: bool = False,
) -> QueryResult:
    """Validate and run `sql` for `dataset_id` (server-verified, never from the LLM)."""
    settings = get_settings()
    dataset_id = checked_dataset_id(dataset_id)
    params = dict(params or {})
    max_rows = settings.sql_max_rows
    timeout_ms = timeout_ms or settings.sql_statement_timeout_ms

    checked = validate(sql, max_rows=max_rows, allow_any_function=_unsafe_allow_any_function)
    if isinstance(checked, Rejection):
        query_id = record_query(
            audit_ctx,
            origin=origin,
            metric_key=metric_key,
            sql_text=sql,
            params=params,
            validation_status="rejected",
            rejection_reason=f"{checked.code}: {checked.reason}",
            execution_status="not_run",
        )
        return QueryResult(status="rejected", rejection=checked, query_id=query_id)

    missing = set(checked.params) - set(params)
    if missing:
        rejection = Rejection("invalid_parameter", f"missing parameters: {sorted(missing)}")
        query_id = record_query(
            audit_ctx,
            origin=origin,
            metric_key=metric_key,
            sql_text=checked.sql,
            params=params,
            validation_status="rejected",
            rejection_reason=f"{rejection.code}: {rejection.reason}",
            execution_status="not_run",
        )
        return QueryResult(status="rejected", rejection=rejection, query_id=query_id)

    result = _run(dataset_id, checked, {k: params[k] for k in checked.params}, max_rows, timeout_ms)
    result.query_id = record_query(
        audit_ctx,
        origin=origin,
        metric_key=metric_key,
        sql_text=checked.sql,
        params=params,
        validation_status="passed",
        execution_status=result.status,
        row_count=result.row_count if result.ok else None,
        truncated=result.truncated,
        result_preview=result_preview(result.columns, result.rows) if result.ok else None,
        latency_ms=result.latency_ms,
        error=result.error,
    )
    return result


def _run(
    dataset_id: int, checked: ValidatedSQL, params: dict, max_rows: int, timeout_ms: int
) -> QueryResult:
    started = time.perf_counter()
    with analyst_engine().connect() as sa_conn:
        raw: psycopg.Connection = sa_conn.connection.driver_connection
        try:
            with raw.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(f"SET LOCAL app.dataset_id = {dataset_id}")
                cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                cur.execute(checked.sql, params, prepare=True)
                columns = [d.name for d in cur.description or []]
                rows = cur.fetchmany(max_rows + 1)
            # Truncated: more rows than the cap were fetched, or the LIMIT that sqlguard added
            # or lowered was reached (the query may have had more rows).
            truncated = len(rows) > max_rows or (
                checked.limit_changed and len(rows) >= checked.limit
            )
            rows = rows[:max_rows]
            return QueryResult(
                status="succeeded",
                columns=columns,
                rows=[tuple(r) for r in rows],
                row_count=len(rows),
                truncated=truncated,
                latency_ms=_elapsed(started),
                sql=checked.sql,
            )
        except pg_errors.QueryCanceled as exc:
            return QueryResult(
                status="timeout",
                latency_ms=_elapsed(started),
                sql=checked.sql,
                error=str(exc).strip()[:500],
            )
        except psycopg.Error as exc:
            return QueryResult(
                status="failed",
                latency_ms=_elapsed(started),
                sql=checked.sql,
                error=str(exc).strip()[:500],
            )
        finally:
            raw.rollback()


def _elapsed(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
