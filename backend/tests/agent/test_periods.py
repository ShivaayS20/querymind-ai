"""resolve_periods rules: last complete month, partial-period warnings and defaults."""

from datetime import date

import pytest

from app.agent.periods import PeriodError, resolve
from app.agent.schemas import PeriodSpec
from app.metrics.engine import DatasetInfo
from app.rca.engine import Period

DS = DatasetInfo(
    dataset_id=1,
    capabilities={},
    complete_months=(date(2018, 1, 1), date(2018, 2, 1)),
    coverage_start=date(2018, 1, 10),
    coverage_end=date(2018, 3, 3),
)
JAN = Period(date(2018, 1, 1), date(2018, 1, 31))
FEB = Period(date(2018, 2, 1), date(2018, 2, 28))


def spec(**fields) -> PeriodSpec:
    return PeriodSpec.model_validate(fields)


def test_no_period_and_latest_mean_the_last_complete_month() -> None:
    assert resolve(None, DS).period == FEB
    assert resolve(spec(kind="latest"), DS).period == FEB


def test_last_month_is_the_last_complete_month() -> None:
    resolved = resolve(spec(kind="relative", unit="month", offset=-1), DS)
    assert resolved.period == FEB and resolved.warning is None
    assert resolve(spec(kind="relative", unit="month", offset=-2), DS).period == JAN


def test_current_partial_month_warns_and_defaults_to_last_complete() -> None:
    resolved = resolve(spec(kind="relative", unit="month", offset=0), DS)
    assert resolved.period == FEB
    assert "2018-03" in resolved.warning and "incomplete" in resolved.warning


def test_partial_requested_month_warns_and_defaults_to_nearest_complete() -> None:
    resolved = resolve(spec(kind="explicit", start="2018-03-01", end="2018-03-31"), DS)
    assert resolved.period == FEB
    assert "2018-03" in resolved.warning and "using 2018-02" in resolved.warning


def test_partial_range_keeps_its_complete_months() -> None:
    resolved = resolve(spec(kind="explicit", start="2018-01-01", end="2018-03-31"), DS)
    assert resolved.period == Period(date(2018, 1, 1), date(2018, 2, 28))
    assert resolved.warning is not None


def test_complete_explicit_period_is_used_as_given() -> None:
    resolved = resolve(spec(kind="explicit", start="2018-02-03", end="2018-02-20"), DS)
    assert resolved.period == Period(date(2018, 2, 3), date(2018, 2, 20))
    assert resolved.warning is None


def test_last_quarter_is_the_latest_quarter_ending_by_the_last_complete_month() -> None:
    # Q1 2018 ends in March, after Feb 2018, so "last quarter" is Q4 2017.
    resolved = resolve(spec(kind="relative", unit="quarter", offset=-1), DS)
    assert resolved.period == Period(date(2017, 10, 1), date(2017, 12, 31))


def test_unresolvable_periods_raise() -> None:
    with pytest.raises(PeriodError):
        resolve(spec(kind="explicit", start="2018-02-10", end="2018-02-01"), DS)
    with pytest.raises(PeriodError):
        resolve(spec(kind="explicit", start="2018-02-10"), DS)
    empty = DatasetInfo(1, {}, (), None, None)
    with pytest.raises(PeriodError):
        resolve(None, empty)
