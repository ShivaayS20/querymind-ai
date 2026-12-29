"""Drill-down thresholds (spec 8 step 6): |share| ≥ 40% and |ΔR_s| ≥ 5% of R0."""

from decimal import Decimal

import pytest

from app.rca.engine import drill_decision
from app.rca.templates import DRILL_CHILD, get_rca_templates, render_segments
from app.sqlguard.validator import validate

D = Decimal
SHARE, RATIO = D("0.40"), D("0.05")
R0 = D(1000)  # 5% of R0 = 50


def factor(delta, share, segment="toys", dimension="category") -> dict:
    return {"dimension": dimension, "segment": segment, "delta": D(delta), "share": D(share)}


@pytest.mark.parametrize(
    ("delta", "share", "triggered"),
    [
        ("-50", "0.40", True),  # both exactly at the thresholds
        ("-50", "0.3999", False),  # share just below
        ("-49.99", "0.40", False),  # change just below 5% of R0
        ("-500", "-0.45", True),  # negative share uses |share|
        ("80", "2.5", True),  # share above 100% (offsetting segments)
    ],
)
def test_thresholds(delta, share, triggered) -> None:
    top, reason = drill_decision([factor(delta, share)], R0, SHARE, RATIO)
    assert (top is not None) is triggered, reason


def test_only_the_top_contributor_is_considered() -> None:
    contributors = [factor("-60", "0.39"), factor("-55", "0.90", segment="books")]
    top, reason = drill_decision(contributors, R0, SHARE, RATIO)
    assert top is None and "share" in reason


def test_no_contributor_or_unknown_segment() -> None:
    assert drill_decision([], R0, SHARE, RATIO)[0] is None
    top, reason = drill_decision([factor("-500", "0.9", segment="unknown")], R0, SHARE, RATIO)
    assert top is None and "unknown" in reason


def test_drill_children() -> None:
    assert DRILL_CHILD == {
        "category": "region",
        "region": "category",
        "customer_type": "category",
        "state": "category",
    }


@pytest.mark.parametrize("parent", DRILL_CHILD)
def test_drill_down_sql_reads_only_the_compared_periods(parent: str) -> None:
    """The date filter and both MATERIALIZED steps must survive sqlguard: without them a
    drill-down on full Olist came close to the statement timeout, or over it."""
    sql = validate(render_segments(get_rca_templates(), DRILL_CHILD[parent], parent)).sql
    assert sql.count("AS MATERIALIZED (") == 2
    assert "f.order_date BETWEEN" in sql
