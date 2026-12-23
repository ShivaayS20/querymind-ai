"""Robust anomaly detection on a daily series (spec 11).

For each day t: the median and MAD (median absolute deviation) of the previous 28 days,
excluding t; robust z = 0.6745 × (x − median) ÷ MAD; flagged when |z| > 3.5.
Days with fewer than 28 days of history are skipped. When MAD = 0 the z-score is
undefined: the day is flagged if x differs from the median, and z is reported as None.
"""

from typing import Any

import numpy as np
import pandas as pd

WINDOW = 28
THRESHOLD = 3.5
Z_FACTOR = 0.6745


def detect(series: pd.Series, start=None, end=None) -> list[dict[str, Any]]:
    """Flagged days of `series` between start and end (inclusive), oldest first.

    The series may begin before `start`: those days only serve as history.
    """
    values = series.to_numpy(dtype=float)
    flagged = []
    for i in range(WINDOW, len(values)):
        day = series.index[i]
        if (start is not None and day < pd.Timestamp(start)) or (
            end is not None and day > pd.Timestamp(end)
        ):
            continue
        history = values[i - WINDOW : i]
        median = float(np.median(history))
        mad = float(np.median(np.abs(history - median)))
        x = float(values[i])
        if mad == 0:
            if x == median:
                continue
            z = None
        else:
            z = Z_FACTOR * (x - median) / mad
            if abs(z) <= THRESHOLD:
                continue
        flagged.append(
            {
                "date": day.date(),
                "value": round(x, 2),
                "median": round(median, 2),
                "mad": round(mad, 2),
                "z": None if z is None else round(z, 2),
                "direction": "spike" if x > median else "drop",
            }
        )
    return flagged
