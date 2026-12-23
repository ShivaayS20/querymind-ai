"""Robust anomaly detection (spec 11) on synthetic series with hand-checked values."""

import numpy as np
import pandas as pd
import pytest

from app.ml.anomaly import THRESHOLD, WINDOW, detect


def series(values, start="2018-01-01") -> pd.Series:
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="D"), dtype=float)


def noisy(n: int = 120, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return 1000 + 50 * np.sin(np.arange(n) * 2 * np.pi / 7) + rng.normal(0, 20, n)


def test_an_injected_spike_is_flagged() -> None:
    values = noisy()
    values[80] += 1500
    flagged = detect(series(values))
    assert [f["date"].isoformat() for f in flagged] == ["2018-03-22"]  # index 80
    assert flagged[0]["direction"] == "spike" and flagged[0]["z"] > THRESHOLD


def test_an_injected_drop_is_flagged() -> None:
    values = noisy()
    values[90] = 0
    (flagged,) = detect(series(values))
    assert flagged["direction"] == "drop" and flagged["z"] < -THRESHOLD


def test_a_flat_series_is_not_flagged() -> None:
    assert detect(series([500.0] * 90)) == []


def test_the_robust_z_formula() -> None:
    # History alternates 10 and 12: median 11, MAD 1 → z = 0.6745 × (20 − 11) ÷ 1 = 6.07.
    history = [10.0, 12.0] * (WINDOW // 2)
    (flagged,) = detect(series([*history, 20.0]))
    assert (flagged["median"], flagged["mad"], flagged["z"]) == (11.0, 1.0, 6.07)
    # 0.6745 × (16 − 11) = 3.37: inside the threshold, so not flagged.
    assert detect(series([*history, 16.0])) == []


def test_mad_zero_guard() -> None:
    # Every history day equals the median, so MAD = 0 and z is undefined: flag only x ≠ median.
    (flagged,) = detect(series([0.0] * WINDOW + [42.5]))
    assert flagged["z"] is None and flagged["value"] == 42.5 and flagged["median"] == 0.0
    assert detect(series([0.0] * WINDOW + [0.0])) == []


@pytest.mark.parametrize("n", [1, WINDOW - 1, WINDOW, WINDOW + 1])
def test_days_without_full_history_are_skipped(n: int) -> None:
    # A huge value on the last day: only checked when it has 28 earlier days.
    values = [100.0] * (n - 1) + [10_000.0]
    flagged = detect(series(values))
    assert flagged == [] if n <= WINDOW else len(flagged) == 1


def test_start_and_end_limit_the_output_not_the_history() -> None:
    values = noisy()
    values[40] += 1500
    values[100] += 1500
    days = series(values).index
    flagged = detect(series(values), start=days[60], end=days[110])
    assert [f["date"] for f in flagged] == [days[100].date()]
