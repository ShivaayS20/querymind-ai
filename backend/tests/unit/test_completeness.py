"""Period completeness rule (spec 6.4)."""

from datetime import date

from app.ingestion.completeness import complete_months, last_day


def months(*counts: int, start: date = date(2017, 1, 1)) -> list[tuple[date, int]]:
    result = []
    year, month = start.year, start.month
    for count in counts:
        result.append((date(year, month, 1), count))
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return result


def test_last_day() -> None:
    assert last_day(date(2018, 2, 1)) == date(2018, 2, 28)
    assert last_day(date(2016, 2, 1)) == date(2016, 2, 29)


def test_sparse_final_month_is_partial() -> None:
    series = months(100, 100, 100, 100, 10)
    result = complete_months(series, coverage_end=date(2017, 5, 31), min_ratio=0.3)
    assert result == [m for m, _ in series[:4]]


def test_month_at_threshold_is_complete() -> None:
    series = months(100, 100, 100, 100, 30)
    assert date(2017, 5, 1) in complete_months(series, date(2017, 5, 31), 0.3)


def test_month_past_coverage_end_is_partial() -> None:
    series = months(100, 100, 100, 100, 100)
    result = complete_months(series, coverage_end=date(2017, 5, 30), min_ratio=0.3)
    assert date(2017, 5, 1) not in result and len(result) == 4


def test_first_three_months_compare_with_the_months_after_them() -> None:
    # Month 1 has 5 orders vs a median of 100 in months 4-6: partial. Months 2-3 are fine.
    series = months(5, 90, 100, 100, 100, 100)
    result = complete_months(series, coverage_end=date(2017, 6, 30), min_ratio=0.3)
    assert result == [m for m, _ in series[1:]]


def test_no_reference_months_uses_only_the_last_day_rule() -> None:
    series = months(3, 4)
    assert complete_months(series, date(2017, 2, 28), 0.3) == [date(2017, 1, 1), date(2017, 2, 1)]


def test_zero_order_gap_month_is_partial() -> None:
    series = months(100, 100, 100, 0, 100)
    result = complete_months(series, date(2017, 5, 31), 0.3)
    assert date(2017, 4, 1) not in result
    # A gap drags the median of the following month's reference down, not below 30%.
    assert date(2017, 5, 1) in result
