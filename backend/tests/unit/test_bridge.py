"""Revenue bridge (spec 8 step 2) against hand-calculated values."""

from datetime import date
from decimal import Decimal

import pytest

from app.rca.engine import Period, RcaError, bridge, default_baseline, whole_months

D = Decimal
TOL = D("0.01")


def test_hand_values() -> None:
    # A0 = 1000/10 = 100, A1 = 1320/12 = 110.
    # Volume = (12-10) x (100+110)/2 = 210; AOV = (110-100) x (10+12)/2 = 110; sum = 320.
    b = bridge(D(1000), 10, D(1320), 12, TOL)
    assert (b["aov0"], b["aov1"]) == (D(100), D(110))
    assert b["volume_effect"] == D(210) and b["aov_effect"] == D(110)
    assert b["delta_revenue"] == D(320) and b["delta_orders"] == 2 and b["delta_aov"] == D(10)
    assert b["growth"] == D("0.32")
    assert b["residual"] == 0


def test_opposite_signs() -> None:
    # A0 = 100, A1 = 90. Volume = 1 x 190/2 = 95; AOV = -10 x 21/2 = -105; ΔR = -10.
    b = bridge(D(1000), 10, D(990), 11, TOL)
    assert b["volume_effect"] == D(95) and b["aov_effect"] == D(-105)
    assert b["volume_effect"] > 0 > b["aov_effect"]
    assert b["volume_effect"] + b["aov_effect"] == b["delta_revenue"] == D(-10)


def test_zero_change() -> None:
    b = bridge(D(500), 5, D(500), 5, TOL)
    assert b["delta_revenue"] == b["volume_effect"] == b["aov_effect"] == 0
    assert b["growth"] == 0 and b["residual"] == 0


def test_residual_within_tolerance_with_repeating_decimals() -> None:
    b = bridge(D(100), 3, D(200), 7, TOL)
    assert abs(b["residual"]) <= TOL
    assert abs(b["volume_effect"] + b["aov_effect"] - D(100)) <= TOL


def test_empty_baseline() -> None:
    # No baseline orders: A0 is reported as None and used as 0; effects still sum to ΔR.
    b = bridge(D(0), 0, D(300), 3, TOL)
    assert b["aov0"] is None and b["growth"] is None and b["delta_aov"] is None
    assert b["volume_effect"] == D(150) and b["aov_effect"] == D(150)


def test_residual_above_tolerance_raises() -> None:
    with pytest.raises(RcaError, match="residual"):
        bridge(D(1000), 10, D(1320), 12, D(-1))


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        # One calendar month -> the previous calendar month.
        ((date(2018, 3, 1), date(2018, 3, 31)), (date(2018, 2, 1), date(2018, 2, 28))),
        # Two whole months -> the two months before.
        ((date(2018, 1, 1), date(2018, 2, 28)), (date(2017, 11, 1), date(2017, 12, 31))),
        # Any other range -> the same number of days immediately before.
        ((date(2018, 1, 10), date(2018, 1, 16)), (date(2018, 1, 3), date(2018, 1, 9))),
    ],
)
def test_default_baseline(current, expected) -> None:
    assert default_baseline(Period(*current)) == Period(*expected)


def test_whole_months() -> None:
    assert whole_months(Period(date(2017, 12, 1), date(2017, 12, 31))) == 1
    assert whole_months(Period(date(2017, 1, 1), date(2017, 12, 31))) == 12
    assert whole_months(Period(date(2017, 12, 2), date(2017, 12, 31))) is None
