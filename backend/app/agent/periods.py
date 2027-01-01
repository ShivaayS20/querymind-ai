"""Turn the classifier's period specs into dates (spec 9.2, resolve_periods).

The anchor is the dataset's last complete month, not today's date:
  latest / no period          → the last complete month
  relative month, offset -1   → the last complete month ("last month"); -2 the month before
  relative quarter/year, -1   → the latest calendar quarter/year that ends by that month
  offset 0                    → the unit containing coverage_end; if it is not complete,
                                a warning and the offset -1 period instead
  explicit dates              → used as given when every month is complete; otherwise a
                                warning and the nearest complete period instead
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.agent.schemas import PeriodSpec
from app.ingestion.completeness import last_day
from app.metrics.engine import DatasetInfo, months_between
from app.rca.engine import Period, add_months

UNIT_MONTHS = {"month": 1, "quarter": 3, "year": 12}


class PeriodError(ValueError):
    """The period cannot be resolved; the user gets this message as a clarification."""


@dataclass(frozen=True)
class Resolved:
    period: Period
    warning: str | None = None


def period_from(raw: dict[str, Any] | None) -> Period | None:
    """The Period of a {"start", "end"} mapping (dates or ISO text) from the run's state."""
    if not raw:
        return None
    return Period(date.fromisoformat(str(raw["start"])), date.fromisoformat(str(raw["end"])))


def _span(start_month: date, months: int) -> Period:
    return Period(start_month, last_day(add_months(start_month, months - 1)))


def describe_period(period: Period) -> str:
    if period.start.day == 1 and period.end == last_day(period.start):
        return period.start.strftime("%Y-%m")
    return f"{period.start.isoformat()} to {period.end.isoformat()}"


def _unit_start(month: date, unit: str) -> date:
    size = UNIT_MONTHS[unit]
    return date(month.year, (month.month - 1) // size * size + 1, 1)


def _complete(period: Period, complete: set[date]) -> bool:
    return all(m in complete for m in months_between(period.start, period.end))


def _relative(spec: PeriodSpec, ds: DatasetInfo, last: date, complete: set[date]) -> Resolved:
    unit = spec.unit or "month"
    size = UNIT_MONTHS[unit]
    offset = spec.offset if spec.offset is not None else -1
    # The latest unit that ends on or before the last complete month.
    newest = _unit_start(last, unit)
    if add_months(newest, size - 1) > last:
        newest = add_months(newest, -size)
    if offset == 0:
        anchor = ds.coverage_end.replace(day=1) if ds.coverage_end else last
        current = _span(_unit_start(anchor, unit), size)
        if _complete(current, complete):
            return Resolved(current)
        fallback = _span(newest, size)
        return Resolved(
            fallback,
            f"The current {unit} ({describe_period(current)}) is incomplete in this dataset; "
            f"using the last complete {unit}, {describe_period(fallback)}.",
        )
    return Resolved(_span(add_months(newest, (offset + 1) * size), size))


def _nearest_complete(period: Period, complete: list[date]) -> Period:
    """The latest run of consecutive complete months inside the period, else the complete
    month nearest to it (the earlier one on a tie)."""
    inside = [m for m in complete if period.start.replace(day=1) <= m <= period.end]
    if inside:
        end = inside[-1]
        start = end
        while add_months(start, -1) in inside:
            start = add_months(start, -1)
        return _span(start, (end.year - start.year) * 12 + end.month - start.month + 1)

    def distance(m: date) -> int:
        if m > period.end:
            return (m - period.end).days
        return (period.start - last_day(m)).days

    return _span(min(complete, key=lambda m: (distance(m), m)), 1)


def _explicit(spec: PeriodSpec, complete: list[date]) -> Resolved:
    if spec.start is None or spec.end is None:
        raise PeriodError("An explicit period needs both a start and an end date.")
    if spec.start > spec.end:
        raise PeriodError("The period's start date is after its end date.")
    requested = Period(spec.start, spec.end)
    missing = [m for m in months_between(spec.start, spec.end) if m not in set(complete)]
    if not missing:
        return Resolved(requested)
    fallback = _nearest_complete(requested, complete)
    months = ", ".join(m.strftime("%Y-%m") for m in missing)
    return Resolved(
        fallback,
        f"The requested period {describe_period(requested)} includes incomplete or missing "
        f"months ({months}); using {describe_period(fallback)} instead.",
    )


def resolve(spec: PeriodSpec | None, ds: DatasetInfo) -> Resolved:
    complete = sorted(ds.complete_months)
    if not complete:
        raise PeriodError("This dataset has no complete month to analyse.")
    last = complete[-1]
    if spec is None or spec.kind == "latest":
        return Resolved(_span(last, 1))
    if spec.kind == "relative":
        return _relative(spec, ds, last, set(complete))
    return _explicit(spec, complete)


def resolve_all(periods: dict[str, Any] | None, ds: DatasetInfo) -> tuple[dict, list[str]]:
    """{'current': Period, 'baseline': Period | None} and the warnings."""
    periods = periods or {}
    warnings: list[str] = []
    current = resolve(_spec(periods.get("current")), ds)
    if current.warning:
        warnings.append(current.warning)
    baseline = None
    if periods.get("baseline"):
        resolved = resolve(_spec(periods["baseline"]), ds)
        baseline = resolved.period
        if resolved.warning:
            warnings.append("Baseline: " + resolved.warning)
    return {"current": current.period, "baseline": baseline}, warnings


def _spec(raw: Any) -> PeriodSpec | None:
    if raw is None or isinstance(raw, PeriodSpec):
        return raw
    return PeriodSpec.model_validate(raw)
