"""Metric catalogue, single metric and dashboard routes (ready datasets only)."""

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter

from app.api.deps import CurrentUser, ReadyDataset
from app.api.errors import ApiError
from app.api.runs import audited_run
from app.metrics import engine
from app.metrics.engine import DatasetInfo

router = APIRouter(prefix="/api/datasets/{dataset_id}", tags=["metrics"])

Grain = Literal["day", "week", "month"]
Dimension = Literal["category", "region", "state", "customer_type"]


def _period(info: DatasetInfo, start: date | None, end: date | None) -> tuple[date, date]:
    start = start or info.coverage_start
    end = end or info.coverage_end
    if start is None or end is None:
        raise ApiError(409, "the dataset has no coverage yet")
    if start > end:
        raise ApiError(422, "start must be on or before end")
    return start, end


def _audited(user: CurrentUser, info: DatasetInfo, label: str, fn) -> Any:
    return audited_run(user.user_id, info.dataset_id, label, fn)


@router.get("/metrics")
def metric_catalogue(dataset: ReadyDataset) -> list[dict[str, Any]]:
    return engine.catalogue(DatasetInfo.from_row(dataset))


@router.get("/metrics/{key}")
def metric_value(
    key: str,
    dataset: ReadyDataset,
    user: CurrentUser,
    start: date | None = None,
    end: date | None = None,
    grain: Grain | None = None,
    dimension: Dimension | None = None,
) -> dict[str, Any]:
    info = DatasetInfo.from_row(dataset)
    start, end = _period(info, start, end)
    return _audited(
        user,
        info,
        f"GET metrics/{key}",
        lambda ctx: engine.compute(info, key, start, end, ctx, grain=grain, dimension=dimension),
    )


@router.get("/dashboard")
def dashboard(
    dataset: ReadyDataset,
    user: CurrentUser,
    start: date | None = None,
    end: date | None = None,
    grain: Grain = "month",
) -> dict[str, Any]:
    info = DatasetInfo.from_row(dataset)
    start, end = _period(info, start, end)
    return _audited(
        user,
        info,
        "GET dashboard",
        lambda ctx: engine.dashboard(info, start, end, ctx, grain=grain),
    )
