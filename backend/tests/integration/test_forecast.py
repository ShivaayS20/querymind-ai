"""Forecasting (spec 11): chronological split, leakage guard, baseline arithmetic, model
selection, storage and the forecast/anomaly routes."""

from datetime import date

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from app.ml import forecast, store
from app.ml.forecast import (
    HORIZON,
    TEST_DAYS,
    VALIDATION_DAYS,
    ForecastError,
    LeakageError,
    build_features,
    check_no_leakage,
    run_forecast,
    select,
    split,
)
from app.ml.series import DailySeries, complete_range
from tests.fixtures.synthetic import SyntheticIds


def weekly(n: int = 400, seed: int = 42) -> pd.Series:
    rng = np.random.default_rng(seed)
    days = np.arange(n)
    values = 1000 + 2 * days + 200 * np.sin(days * 2 * np.pi / 7) + rng.normal(0, 30, n)
    return pd.Series(values, index=pd.date_range("2017-01-01", periods=n, freq="D"))


def test_split_is_chronological_without_overlap() -> None:
    y = weekly()
    w = split(y)
    assert w.train_start == date(2017, 2, 26)  # the first 56 days only feed the lags
    assert w.train_start < w.train_end < w.validation_start <= w.validation_end
    assert w.validation_end < w.test_start <= w.test_end
    assert (w.validation_start - w.train_end).days == 1
    assert (w.test_start - w.validation_end).days == 1
    assert w.test_end == y.index[-1].date()
    assert (w.test_end - w.test_start).days + 1 == TEST_DAYS
    assert (w.validation_end - w.validation_start).days + 1 == VALIDATION_DAYS


def test_too_short_a_series_is_refused() -> None:
    with pytest.raises(ForecastError, match="usable days"):
        split(weekly(n=56 + 56 + 56 + 55))
    split(weekly(n=56 + 56 + 56 + 56))  # exactly enough


def test_leakage_guard() -> None:
    check_no_leakage()  # the configured features are fine
    with pytest.raises(LeakageError, match=r"\[7\]"):
        check_no_leakage(lags=(7, 28))
    with pytest.raises(LeakageError, match="shifted by 7"):
        check_no_leakage(rolling_shift=7)
    y = weekly()
    with pytest.raises(LeakageError):
        build_features(y, y.index[100:110], lags=(7,))


def test_features_only_look_back_the_horizon() -> None:
    y = weekly()
    t = y.index[200]
    row = build_features(y, pd.DatetimeIndex([t])).iloc[0]
    assert row["lag_28"] == y.iloc[200 - 28] and row["lag_56"] == y.iloc[200 - 56]
    assert row["roll_mean_28"] == pytest.approx(y.iloc[200 - 55 : 200 - 27].mean())
    assert row[f"dow_{t.dayofweek}"] == 1.0 and row[f"month_{t.month}"] == 1.0
    # Changing any value inside the horizon leaves the features unchanged.
    changed = y.copy()
    changed.iloc[200 - HORIZON + 1 : 201] += 1e6
    pd.testing.assert_series_equal(row, build_features(changed, pd.DatetimeIndex([t])).iloc[0])


def test_baseline_arithmetic_on_a_known_series() -> None:
    # y(t) = t: the seasonal-naive forecast y(t − 28) is always 28 too low.
    y = pd.Series(np.arange(300, dtype=float), index=pd.date_range("2017-01-01", periods=300))
    result = run_forecast(y)
    assert result.baseline_mae == pytest.approx(28.0)
    assert result.baseline_rmse == pytest.approx(28.0)
    assert all(p["actual"] - p["baseline"] == pytest.approx(28.0) for p in result.test)


def test_selection_picks_the_lower_validation_mae() -> None:
    assert select({"ridge": 5.0, "xgboost": 3.0}) == "xgboost"
    assert select({"ridge": 2.0, "xgboost": 3.0}) == "ridge"
    assert select({"ridge": 3.0, "xgboost": 3.0}) == "ridge"  # a tie keeps the first
    result = run_forecast(weekly())
    best = min(result.candidates, key=lambda c: c["validation_mae"])
    assert result.selected == best["model"]
    assert {c["model"] for c in result.candidates} == {"ridge", "xgboost"}


def test_future_forecast_follows_the_data() -> None:
    y = weekly()
    result = run_forecast(y)
    assert len(result.future) == HORIZON
    assert result.future[0]["date"] == (y.index[-1] + pd.Timedelta(days=1)).date().isoformat()
    assert all(p["forecast"] >= 0 for p in result.future)
    assert len(result.test) == TEST_DAYS
    # Deterministic: the same series gives the same forecast.
    assert run_forecast(y).future == result.future


@pytest.fixture
def patched_series(monkeypatch: pytest.MonkeyPatch) -> pd.Series:
    """Dataset A is too short to forecast; give the store a long synthetic series."""
    y = weekly()
    monkeypatch.setattr(
        store, "daily_revenue", lambda ds, ctx, *a, **k: DailySeries(y, "item revenue", ())
    )
    return y


def test_training_stores_the_run(
    client, owner_headers, other_headers, synthetic: SyntheticIds, app_conn, patched_series
) -> None:
    url = f"/api/datasets/{synthetic.a}/forecast"
    response = client.post(f"{url}/train", headers=owner_headers)
    assert response.status_code == 200, response.text
    trained = response.json()
    rows = app_conn.execute(
        text("SELECT model_name, selected, mae, rmse, baseline_mae, horizon_days, test_end "
             "FROM meta.forecast_runs WHERE dataset_id = :d AND created_at = "
             "(SELECT max(created_at) FROM meta.forecast_runs WHERE dataset_id = :d)"),
        {"d": synthetic.a},
    ).mappings().all()  # fmt: skip
    assert sorted(r["model_name"] for r in rows) == ["ridge", "xgboost"]
    (chosen,) = [r for r in rows if r["selected"]]
    (other,) = [r for r in rows if not r["selected"]]
    assert chosen["model_name"] == trained["model_name"]
    assert chosen["mae"] is not None and other["mae"] is None  # only the winner sees test
    assert chosen["baseline_mae"] == pytest.approx(trained["baseline_mae"])
    assert chosen["horizon_days"] == HORIZON
    assert chosen["test_end"] == patched_series.index[-1].date()
    assert trained["beats_baseline"] == (trained["mae"] < trained["baseline_mae"])
    assert len(trained["test"]) == TEST_DAYS and len(trained["future"]) == HORIZON
    assert set(trained["test"][0]) == {"date", "actual", "predicted", "baseline"}

    latest = client.get(url, headers=owner_headers)
    assert latest.status_code == 200
    assert latest.json()["forecast_run_id"] == trained["forecast_run_id"]
    assert client.get(url, headers=other_headers).status_code == 404


def test_forecast_needs_enough_complete_data(client, owner_headers, synthetic) -> None:
    # Dataset B has two complete months: far too short.
    response = client.post(f"/api/datasets/{synthetic.b}/forecast/train", headers=owner_headers)
    assert response.status_code == 409 and "usable days" in response.json()["error"]["message"]


def test_series_uses_complete_months(synthetic: SyntheticIds) -> None:
    from app.metrics.engine import DatasetInfo
    from tests.fixtures.synthetic import EXPECTED_A

    ds = DatasetInfo(synthetic.a, {}, tuple(date.fromisoformat(m) for m in
                                            EXPECTED_A["complete_months"]), None, None)  # fmt: skip
    assert complete_range(ds) == (date(2018, 1, 1), date(2018, 2, 28))
    gap = DatasetInfo(1, {}, (date(2016, 10, 1), date(2016, 12, 1), date(2017, 1, 1)), None, None)
    assert complete_range(gap) == (date(2016, 12, 1), date(2017, 1, 31))


def test_anomalies_route(client, owner_headers, other_headers, synthetic: SyntheticIds) -> None:
    url = f"/api/datasets/{synthetic.a}/anomalies"
    response = client.get(url, params={"start": "2018-02-01", "end": "2018-02-28"},
                          headers=owner_headers)  # fmt: skip
    assert response.status_code == 200, response.text
    body = response.json()
    # Feb valid orders: o3 100.00 on 02-05 and o5 85.50 on 02-25. Every other day is 0, so
    # the median and MAD of each history window are 0: the two order days are flagged.
    assert [(a["date"], a["value"], a["z"]) for a in body["anomalies"]] == [
        ("2018-02-05", 100.0, None), ("2018-02-25", 85.5, None)]  # fmt: skip
    assert body["measure_used"] == "item revenue"
    # March is partial, so the period is clipped to the complete months.
    clipped = client.get(url, params={"start": "2018-02-20", "end": "2018-03-31"},
                         headers=owner_headers).json()  # fmt: skip
    assert clipped["end"] == "2018-02-28"
    assert client.get(url, headers=other_headers).status_code == 404
    bad = client.get(url, params={"start": "2018-02-10", "end": "2018-02-01"},
                     headers=owner_headers)  # fmt: skip
    assert bad.status_code == 422


def test_forecast_module_constants() -> None:
    assert min(forecast.LAGS) >= forecast.HORIZON == 28
