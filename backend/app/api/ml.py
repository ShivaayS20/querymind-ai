"""Forecast and anomaly routes (spec 11, 12), ready datasets only."""

from datetime import date
from typing import Any

from fastapi import APIRouter

from app.api.deps import CurrentUser, FullUser, ReadyDataset
from app.api.errors import ApiError
from app.api.runs import audited_run, json_numbers
from app.metrics.engine import DatasetInfo
from app.ml import store
from app.ml.forecast import ForecastError
from app.ml.series import SeriesError

router = APIRouter(prefix="/api/datasets/{dataset_id}", tags=["ml"])


def _guarded(fn):
    """Too little complete data is the dataset's state, not a server error: 409."""

    def run(ctx):
        try:
            return fn(ctx)
        except (SeriesError, ForecastError) as exc:
            raise ApiError(409, str(exc)) from exc

    return run


@router.post("/forecast/train")
def train_forecast(dataset: ReadyDataset, user: FullUser) -> dict[str, Any]:
    info = DatasetInfo.from_row(dataset)
    return audited_run(
        user.user_id, info.dataset_id, "POST forecast/train",
        _guarded(lambda ctx: store.train(info, ctx)),
    )  # fmt: skip


@router.get("/forecast")
def get_forecast(dataset: ReadyDataset) -> dict[str, Any]:
    run = store.latest_forecast(dataset["dataset_id"])
    if run is None:
        raise ApiError(404, "no forecast has been trained for this dataset")
    return json_numbers(run)


@router.get("/anomalies")
def get_anomalies(
    dataset: ReadyDataset,
    user: CurrentUser,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    if start and end and start > end:
        raise ApiError(422, "start must be on or before end")
    info = DatasetInfo.from_row(dataset)
    return audited_run(
        user.user_id, info.dataset_id, "GET anomalies",
        _guarded(lambda ctx: store.anomalies(info, ctx, start, end)),
    )  # fmt: skip
