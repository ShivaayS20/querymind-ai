"""The daily revenue series for forecasting and anomaly detection (spec 11).

The values come from the metrics engine (registry template → sqlguard → analyst_ro), so
the ML code never writes SQL. The series covers the dataset's latest unbroken run of
complete months; days without orders are 0. Partial months are left out because their
missing days would look like real drops in revenue.
"""

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from app.audit.store import AuditContext
from app.metrics.engine import DatasetInfo, compute, measure_label
from app.metrics.registry import get_registry

CHUNK_DAYS = 365  # one query per year keeps every result below the executor's row cap


class SeriesError(Exception):
    """The dataset has no complete months to build a series from."""


@dataclass(frozen=True)
class DailySeries:
    values: pd.Series  # float, indexed by a daily DatetimeIndex
    measure_used: str | None
    query_ids: tuple[int, ...]


def _month_end(month: date) -> date:
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def complete_range(ds: DatasetInfo) -> tuple[date, date]:
    """First and last day of the latest run of consecutive complete months."""
    months = sorted(ds.complete_months)
    if not months:
        raise SeriesError("the dataset has no complete months")
    first = months[-1]
    for month in reversed(months[:-1]):
        if _month_end(month) + timedelta(days=1) != first:
            break
        first = month
    return first, _month_end(months[-1])


def daily_revenue(
    ds: DatasetInfo, ctx: AuditContext, start: date | None = None, end: date | None = None
) -> DailySeries:
    """Daily revenue between start and end, clipped to the complete range."""
    first, last = complete_range(ds)
    start = max(start or first, first)
    end = min(end or last, last)
    if start > end:
        raise SeriesError(
            f"the requested period is outside the complete months ({first} to {last})"
        )
    values: dict[date, float] = {}
    query_ids: list[int] = []
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(chunk_start + timedelta(days=CHUNK_DAYS - 1), end)
        result = compute(ds, "revenue", chunk_start, chunk_end, ctx, grain="day")
        query_ids += result["query_ids"]
        for point in result["series"]:
            values[point["period"]] = float(point["value"] or 0)
        chunk_start = chunk_end + timedelta(days=1)
    index = pd.date_range(start, end, freq="D")
    series = pd.Series([values.get(d.date(), 0.0) for d in index], index=index, name="revenue")
    label = measure_label(get_registry()["revenue"], ds)
    return DailySeries(series, label, tuple(query_ids))
