"""Benchmark runs and their per-question results (spec 12). Any signed-in user may read
them: they describe the system, not a user's data."""

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser
from app.api.errors import ApiError
from app.db import app_engine, fetch_all, fetch_one, fetch_page

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])

RUN_COLUMNS = "eval_run_id, git_commit, llm_model, summary, started_at, finished_at"


@router.get("/runs")
def eval_runs(
    user: CurrentUser,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    with app_engine().connect() as conn:
        return fetch_page(
            conn,
            RUN_COLUMNS,
            "meta.eval_runs",
            "started_at DESC, eval_run_id DESC",
            {"limit": limit, "offset": offset},
        )


@router.get("/runs/{eval_run_id}")
def eval_run(eval_run_id: int, user: CurrentUser) -> dict[str, Any]:
    with app_engine().connect() as conn:
        run = fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM meta.eval_runs WHERE eval_run_id = :e",
            {"e": eval_run_id},
        )
        if run is None:
            raise ApiError(404, "evaluation run not found")
        results = fetch_all(
            conn,
            "SELECT question_id, question, category, passed, pass_flags, latency_ms, "
            "details FROM meta.eval_results WHERE eval_run_id = :e ORDER BY question_id",
            {"e": eval_run_id},
        )
    return {**run, "results": results}
