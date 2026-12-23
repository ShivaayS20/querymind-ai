"""Benchmark runs and their per-question results (spec 12). Any signed-in user may read
them: they describe the system, not a user's data."""

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.api.deps import CurrentUser
from app.api.errors import ApiError
from app.db import app_engine

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])


@router.get("/runs")
def eval_runs(
    user: CurrentUser,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    with app_engine().connect() as conn:
        total = conn.execute(text("SELECT count(*) FROM meta.eval_runs")).scalar_one()
        rows = conn.execute(
            text(
                "SELECT eval_run_id, git_commit, llm_model, summary, started_at, finished_at "
                "FROM meta.eval_runs ORDER BY started_at DESC, eval_run_id DESC "
                "LIMIT :limit OFFSET :offset"
            ),
            {"limit": limit, "offset": offset},
        ).mappings()
        items = [dict(r) for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/runs/{eval_run_id}")
def eval_run(eval_run_id: int, user: CurrentUser) -> dict[str, Any]:
    with app_engine().connect() as conn:
        run = (
            conn.execute(
                text(
                    "SELECT eval_run_id, git_commit, llm_model, summary, started_at, "
                    "finished_at FROM meta.eval_runs WHERE eval_run_id = :e"
                ),
                {"e": eval_run_id},
            )
            .mappings()
            .one_or_none()
        )
        if run is None:
            raise ApiError(404, "evaluation run not found")
        results = conn.execute(
            text(
                "SELECT question_id, question, category, passed, pass_flags, latency_ms, "
                "details FROM meta.eval_results WHERE eval_run_id = :e ORDER BY question_id"
            ),
            {"e": eval_run_id},
        ).mappings()
        return {**dict(run), "results": [dict(r) for r in results]}
