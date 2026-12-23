"""Direct 28-day-ahead revenue forecasting, evaluated chronologically (spec 11).

Each day t is predicted from features that only use values from t − 28 or earlier, so a
forecast made at the end of the data never needs a value inside the 28-day horizon
(no recursion). The leakage guard enforces this for every lag and the rolling window.

Split (never random): test = the last 56 days, validation = the 56 days before, train =
everything earlier that has complete features.
Baseline: seasonal naive, ŷ(t) = y(t − 28), which keeps the weekday.
Candidates: Ridge (standardised features) and XGBoost (small fixed parameters, seed 42).
The lower validation MAE wins; it is refit on train + validation and scored once on test,
then refit on all data to forecast the next 28 days. Predictions are clipped at 0
because revenue cannot be negative.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBRegressor

HORIZON = 28
LAGS = (28, 35, 42, 56)
ROLLING_WINDOW = 28
ROLLING_SHIFT = 28
TEST_DAYS = 56
VALIDATION_DAYS = 56
MIN_TRAIN_DAYS = 56
SEED = 42
MODELS = ("ridge", "xgboost")


class LeakageError(ValueError):
    """A feature would use data inside the forecast horizon."""


class ForecastError(Exception):
    """The series is too short to train and evaluate a forecast."""


def check_no_leakage(lags=LAGS, rolling_shift=ROLLING_SHIFT, horizon=HORIZON) -> None:
    short = [lag for lag in lags if lag < horizon]
    if short:
        raise LeakageError(f"lags {short} are smaller than the {horizon}-day horizon")
    if rolling_shift < horizon:
        raise LeakageError(
            f"the rolling window is shifted by {rolling_shift}, less than the horizon {horizon}"
        )


def build_features(y: pd.Series, index: pd.DatetimeIndex, lags=LAGS) -> pd.DataFrame:
    """Feature rows for the dates in `index`, using only values of `y` (may be in the future,
    since every feature looks back at least HORIZON days)."""
    check_no_leakage(lags)
    full = y.reindex(pd.date_range(min(y.index[0], index[0]), max(y.index[-1], index[-1])))
    out = pd.DataFrame(index=full.index)
    for lag in lags:
        out[f"lag_{lag}"] = full.shift(lag)
    shifted = full.shift(ROLLING_SHIFT)
    out["roll_mean_28"] = shifted.rolling(ROLLING_WINDOW).mean()
    out["roll_std_28"] = shifted.rolling(ROLLING_WINDOW).std()
    for dow in range(7):
        out[f"dow_{dow}"] = (out.index.dayofweek == dow).astype(float)
    for month in range(1, 13):
        out[f"month_{month}"] = (out.index.month == month).astype(float)
    return out.loc[index]


@dataclass(frozen=True)
class Windows:
    train_start: date
    train_end: date
    validation_start: date
    validation_end: date
    test_start: date
    test_end: date


def split(y: pd.Series) -> Windows:
    """Chronological windows over the days that have complete features."""
    usable = y.index[max(LAGS) :]  # the first max(LAGS) days lack lag features
    needed = TEST_DAYS + VALIDATION_DAYS + MIN_TRAIN_DAYS
    if len(usable) < needed:
        raise ForecastError(
            f"the series has {len(usable)} usable days; at least {needed} are needed "
            f"({max(LAGS)} more for the features)"
        )
    test = usable[-TEST_DAYS:]
    validation = usable[-TEST_DAYS - VALIDATION_DAYS : -TEST_DAYS]
    train = usable[: -TEST_DAYS - VALIDATION_DAYS]
    return Windows(
        train[0].date(), train[-1].date(),
        validation[0].date(), validation[-1].date(),
        test[0].date(), test[-1].date(),
    )  # fmt: skip


def make_model(name: str):
    if name == "ridge":
        return make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    if name == "xgboost":
        return XGBRegressor(
            n_estimators=300, max_depth=3, learning_rate=0.05, subsample=1.0,
            random_state=SEED, n_jobs=1,
        )  # fmt: skip
    raise ValueError(f"unknown model {name!r}")


def mae(actual, predicted) -> float:
    return float(np.mean(np.abs(np.asarray(actual) - np.asarray(predicted))))


def rmse(actual, predicted) -> float:
    return float(np.sqrt(np.mean((np.asarray(actual) - np.asarray(predicted)) ** 2)))


def _days(start: date, end: date) -> pd.DatetimeIndex:
    return pd.date_range(start, end, freq="D")


def _fit_predict(name: str, y: pd.Series, train: pd.DatetimeIndex, predict: pd.DatetimeIndex):
    model = make_model(name)
    model.fit(build_features(y, train).to_numpy(), y.loc[train].to_numpy())
    return np.clip(model.predict(build_features(y, predict).to_numpy()), 0, None)


def select(scores: dict[str, float]) -> str:
    """The model with the lowest validation MAE (a tie goes to the one listed first)."""
    order = list(scores)
    return min(order, key=lambda name: (scores[name], order.index(name)))


@dataclass
class ForecastResult:
    windows: Windows
    candidates: list[dict[str, Any]]
    selected: str
    test_mae: float
    test_rmse: float
    baseline_mae: float
    baseline_rmse: float
    test: list[dict[str, Any]] = field(default_factory=list)
    future: list[dict[str, Any]] = field(default_factory=list)

    @property
    def beats_baseline(self) -> bool:
        return self.test_mae < self.baseline_mae

    def predictions(self) -> dict[str, Any]:
        return {
            "candidates": self.candidates,
            "beats_baseline": self.beats_baseline,
            "test": self.test,
            "future": self.future,
        }


def run_forecast(y: pd.Series) -> ForecastResult:
    w = split(y)
    train = _days(w.train_start, w.train_end)
    validation = _days(w.validation_start, w.validation_end)
    test = _days(w.test_start, w.test_end)
    seen = _days(w.train_start, w.validation_end)
    everything = _days(w.train_start, w.test_end)

    candidates, scores = [], {}
    for name in MODELS:
        predicted = _fit_predict(name, y, train, validation)
        scores[name] = mae(y.loc[validation], predicted)
        candidates.append(
            {
                "model": name,
                "validation_mae": round(scores[name], 2),
                "validation_rmse": round(rmse(y.loc[validation], predicted), 2),
            }
        )
    chosen = select(scores)

    predicted = _fit_predict(chosen, y, seen, test)
    actual = y.loc[test].to_numpy()
    baseline = build_features(y, test)[f"lag_{HORIZON}"].to_numpy()

    future_days = pd.date_range(y.index[-1] + pd.Timedelta(days=1), periods=HORIZON, freq="D")
    future = _fit_predict(chosen, y, everything, future_days)

    return ForecastResult(
        windows=w,
        candidates=candidates,
        selected=chosen,
        test_mae=mae(actual, predicted),
        test_rmse=rmse(actual, predicted),
        baseline_mae=mae(actual, baseline),
        baseline_rmse=rmse(actual, baseline),
        test=[
            {
                "date": d.date().isoformat(),
                "actual": round(float(a), 2),
                "predicted": round(float(p), 2),
                "baseline": round(float(b), 2),
            }
            for d, a, p, b in zip(test, actual, predicted, baseline, strict=True)
        ],  # fmt: skip
        future=[
            {"date": d.date().isoformat(), "forecast": round(float(v), 2)}
            for d, v in zip(future_days, future, strict=True)
        ],
    )
