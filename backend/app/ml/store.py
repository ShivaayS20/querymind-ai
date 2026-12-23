"""Train-and-store and read-back for meta.forecast_runs, plus anomalies for a period.

One forecast training writes one row per candidate model. The selected row holds the test
metrics (model and baseline), the test-window points and the future forecast; the other
row holds its validation scores only, since only the selected model is scored on test.
"""

import json
from datetime import date
from typing import Any

from sqlalchemy import text

from app.audit.store import AuditContext
from app.db import app_engine
from app.metrics.engine import DatasetInfo
from app.ml import anomaly, forecast
from app.ml.series import complete_range, daily_revenue

HISTORY_DAYS = anomaly.WINDOW


def train(ds: DatasetInfo, ctx: AuditContext) -> dict[str, Any]:
    series = daily_revenue(ds, ctx)
    result = forecast.run_forecast(series.values)
    w = result.windows
    windows = {
        "train_start": w.train_start, "train_end": w.train_end,
        "validation_start": w.validation_start, "validation_end": w.validation_end,
        "test_start": w.test_start, "test_end": w.test_end,
    }  # fmt: skip
    insert = text(
        "INSERT INTO meta.forecast_runs (dataset_id, model_name, train_start, train_end, "
        "validation_start, validation_end, test_start, test_end, horizon_days, mae, rmse, "
        "baseline_mae, baseline_rmse, selected, predictions) VALUES (:d, :model, "
        ":train_start, :train_end, :validation_start, :validation_end, :test_start, "
        ":test_end, :h, :mae, :rmse, :bmae, :brmse, :selected, CAST(:predictions AS jsonb)) "
        "RETURNING forecast_run_id"
    )
    selected_id = None
    with app_engine().begin() as conn:
        for candidate in result.candidates:
            chosen = candidate["model"] == result.selected
            predictions = (
                {**result.predictions(), "measure_used": series.measure_used}
                if chosen
                else {"validation": candidate}
            )
            run_id = conn.execute(
                insert,
                {
                    "d": ds.dataset_id,
                    "model": candidate["model"],
                    **windows,
                    "h": forecast.HORIZON,
                    "mae": result.test_mae if chosen else None,
                    "rmse": result.test_rmse if chosen else None,
                    "bmae": result.baseline_mae,
                    "brmse": result.baseline_rmse,
                    "selected": chosen,
                    "predictions": json.dumps(predictions),
                },  # fmt: skip
            ).scalar_one()
            if chosen:
                selected_id = run_id
    return latest_forecast(ds.dataset_id, forecast_run_id=selected_id)


def latest_forecast(dataset_id: int, *, forecast_run_id: int | None = None) -> dict | None:
    """The latest selected forecast run of the dataset (or the given one), or None."""
    where = "forecast_run_id = :r" if forecast_run_id else "selected"
    with app_engine().connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT forecast_run_id, model_name, train_start, train_end, "
                    "validation_start, validation_end, test_start, test_end, horizon_days, "
                    "mae, rmse, baseline_mae, baseline_rmse, predictions, created_at "
                    f"FROM meta.forecast_runs WHERE dataset_id = :d AND {where} "
                    "ORDER BY created_at DESC, forecast_run_id DESC LIMIT 1"
                ),
                {"d": dataset_id, "r": forecast_run_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    out = dict(row)
    predictions = out.pop("predictions") or {}
    out["beats_baseline"] = out["mae"] < out["baseline_mae"]
    out["candidates"] = predictions.get("candidates", [])
    out["measure_used"] = predictions.get("measure_used")
    out["test"] = predictions.get("test", [])
    out["future"] = predictions.get("future", [])
    return out


def anomalies(
    ds: DatasetInfo, ctx: AuditContext, start: date | None, end: date | None
) -> dict[str, Any]:
    """Flagged days between start and end; the 28 days before start are read as history."""
    first, last = complete_range(ds)
    start = max(start or first, first)
    end = min(end or last, last)
    history_start = max(first, date.fromordinal(start.toordinal() - HISTORY_DAYS))
    series = daily_revenue(ds, ctx, history_start, end)
    return {
        "start": start,
        "end": end,
        "measure_used": series.measure_used,
        "window_days": anomaly.WINDOW,
        "threshold": anomaly.THRESHOLD,
        "query_ids": list(series.query_ids),
        "anomalies": anomaly.detect(series.values, start, end),
    }
