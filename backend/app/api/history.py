"""Conversation and run history (spec 12): owner-only reads of the audit tables."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.api.deps import AnyOwnedDataset, CurrentUser
from app.api.errors import ApiError
from app.db import app_engine

router = APIRouter(prefix="/api", tags=["history"])

# A demo visitor sees only their own questions; everyone else sees the whole history.
VISITOR = "(CAST(:v AS text) IS NULL OR visitor = :v)"

RUN_COLUMNS = (
    "run_id, conversation_id, dataset_id, question, intent, route, status, llm_model, "
    "prompt_tokens, completion_tokens, error, started_at, finished_at, latency_ms"
)


@router.get("/datasets/{dataset_id}/conversations")
def conversations(
    dataset: AnyOwnedDataset,
    user: CurrentUser,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """The user's conversations on this dataset, newest first, each with its runs."""
    params = {"u": user.user_id, "d": dataset["dataset_id"], "v": user.visitor,
              "limit": limit, "offset": offset}  # fmt: skip
    with app_engine().connect() as conn:
        total = conn.execute(
            text(
                "SELECT count(DISTINCT conversation_id) FROM meta.audit_runs "
                "WHERE user_id = :u AND dataset_id = :d AND conversation_id IS NOT NULL "
                f"AND {VISITOR}"
            ),
            params,
        ).scalar_one()
        ids = conn.execute(
            text(
                "SELECT conversation_id, min(started_at) AS started_at, "
                "max(started_at) AS last_at FROM meta.audit_runs "
                "WHERE user_id = :u AND dataset_id = :d AND conversation_id IS NOT NULL "
                f"AND {VISITOR} "
                "GROUP BY conversation_id ORDER BY last_at DESC LIMIT :limit OFFSET :offset"
            ),
            params,
        ).mappings()
        groups = [dict(row) for row in ids]
        runs = conn.execute(
            text(
                "SELECT run_id, conversation_id, question, intent, route, status, started_at, "
                "latency_ms FROM meta.audit_runs WHERE user_id = :u AND dataset_id = :d "
                f"AND {VISITOR} AND conversation_id = ANY(:ids) ORDER BY started_at"
            ),
            {**params, "ids": [g["conversation_id"] for g in groups]},
        ).mappings()
        by_conversation: dict[uuid.UUID, list[dict]] = {}
        for run in runs:
            by_conversation.setdefault(run["conversation_id"], []).append(dict(run))
    items = [
        {**g, "runs": [{k: v for k, v in r.items() if k != "conversation_id"}
                       for r in by_conversation.get(g["conversation_id"], [])]}
        for g in groups
    ]  # fmt: skip
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/datasets/{dataset_id}/runs")
def runs(
    dataset: AnyOwnedDataset,
    user: CurrentUser,
    status: Literal["running", "succeeded", "failed", "rejected"] | None = None,
    route: str | None = Query(None, max_length=40),
    q: str | None = Query(None, max_length=200, description="text in the question"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """Query history for this dataset, newest first, with filters and paging."""
    where = ["user_id = :u", "dataset_id = :d", VISITOR]
    params: dict[str, Any] = {
        "u": user.user_id, "d": dataset["dataset_id"], "v": user.visitor,
    }  # fmt: skip
    if status:
        where.append("status = :status")
        params["status"] = status
    if route:
        where.append("route = :route")
        params["route"] = route
    if q:
        where.append("question ILIKE :q")
        params["q"] = "%" + q.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    clause = " AND ".join(where)
    with app_engine().connect() as conn:
        total = conn.execute(
            text(f"SELECT count(*) FROM meta.audit_runs WHERE {clause}"), params
        ).scalar_one()
        rows = conn.execute(
            text(
                f"SELECT {RUN_COLUMNS} FROM meta.audit_runs WHERE {clause} "
                "ORDER BY started_at DESC, run_id LIMIT :limit OFFSET :offset"
            ),
            {**params, "limit": limit, "offset": offset},
        ).mappings()
        items = [dict(r) for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/runs/{run_id}")
def run_detail(run_id: uuid.UUID, user: CurrentUser) -> dict[str, Any]:
    """The run with its steps and queries; 404 unless the current user owns it. A demo visitor
    can open their own runs and the owner's, never another visitor's."""
    with app_engine().connect() as conn:
        run = (
            conn.execute(
                text(
                    f"SELECT {RUN_COLUMNS}, answer, verification FROM meta.audit_runs "
                    "WHERE run_id = :r AND user_id = :u "
                    "AND (CAST(:v AS text) IS NULL OR visitor IS NULL OR visitor = :v)"
                ),
                {"r": run_id, "u": user.user_id, "v": user.visitor},
            )
            .mappings()
            .one_or_none()
        )
        if run is None:
            raise ApiError(404, "run not found")
        steps = conn.execute(
            text(
                "SELECT step_id, seq, node, status, attempt, input_summary, output_summary, "
                "error, started_at, latency_ms FROM meta.audit_steps WHERE run_id = :r "
                "ORDER BY seq"
            ),
            {"r": run_id},
        ).mappings()
        steps = [dict(s) for s in steps]
        queries = conn.execute(
            text(
                "SELECT query_id, step_id, origin, metric_key, sql_text, params, "
                "validation_status, rejection_reason, execution_status, row_count, truncated, "
                "result_preview, latency_ms, error, created_at FROM meta.audit_queries "
                "WHERE run_id = :r ORDER BY query_id"
            ),
            {"r": run_id},
        ).mappings()
        queries = [dict(q) for q in queries]
    return {**dict(run), "steps": steps, "queries": queries}
