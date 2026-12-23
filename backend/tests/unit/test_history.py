"""Historical context (spec 8 step 7) on a known monthly series."""

from datetime import date
from decimal import Decimal

from app.rca.engine import add_months, history

D = Decimal
END = date(2018, 1, 1)
MONTHS = [add_months(END, -i) for i in range(12, -1, -1)]  # 2017-01 .. 2018-01


def series(values) -> dict:
    return {m: D(v) for m, v in zip(MONTHS, values, strict=True)}


# Changes: +10, +10, -5, +20, -30, +5, +5, -10, +15, -2, +8, -40
VALUES = [100, 110, 120, 115, 135, 105, 110, 115, 105, 120, 118, 126, 86]


def test_largest_decline_and_median() -> None:
    h = history(series(VALUES), set(MONTHS), END)
    assert h["status"] == "ok" and h["of_n"] == 12
    assert h["change"] == D(-40) and h["direction"] == "decline" and h["rank"] == 1
    assert h["label"] == "largest decline among the last 12 monthly changes"
    # |changes| sorted: 2 5 5 5 8 10 10 10 15 20 30 40 -> median (10 + 10) / 2
    assert h["median_abs_change"] == D(10)
    assert [m["revenue"] for m in h["months"]] == [D(v) for v in VALUES]


def test_rank_of_an_increase() -> None:
    values = VALUES[:-1] + [141]  # last change +15: larger increases are +20 -> rank 2
    h = history(series(values), set(MONTHS), END)
    assert (h["direction"], h["rank"], h["change"]) == ("increase", 2, D(15))
    assert h["label"] == "#2 largest increase among the last 12 monthly changes"


def test_incomplete_months_are_skipped() -> None:
    complete = set(MONTHS) - {MONTHS[4]}  # 2017-05 incomplete: drops 2 changes
    h = history(series(VALUES), complete, END)
    assert h["of_n"] == 10
    assert all(c["month"] not in (MONTHS[4], MONTHS[5]) for c in h["changes"])


def test_not_available_when_month_or_previous_is_incomplete() -> None:
    h = history(series(VALUES), set(MONTHS) - {MONTHS[-2]}, END)
    assert h["status"] == "not_available" and "rank" not in h


def test_missing_months_count_as_zero() -> None:
    h = history({END: D(50)}, set(MONTHS), END)
    assert h["change"] == D(50) and h["rank"] == 1 and h["of_n"] == 12
