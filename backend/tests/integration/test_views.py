"""Analytics views return the hand-calculated values for both capability variants."""

from decimal import Decimal

import pytest
from sqlalchemy import Connection, text

from app.db import bind_dataset
from tests.fixtures.synthetic import EXPECTED_A, EXPECTED_B, SyntheticIds

pytestmark = pytest.mark.usefixtures("synthetic")


def _rows(conn: Connection, dataset_id: int, sql: str) -> list:
    bind_dataset(conn, dataset_id)
    return conn.execute(text(sql)).all()


def test_order_facts_item_revenue_per_order(analyst_conn, synthetic: SyntheticIds) -> None:
    rows = _rows(
        analyst_conn, synthetic.a, "SELECT order_id, item_revenue FROM analytics.order_facts"
    )
    assert dict(rows) == EXPECTED_A["item_revenue_by_order"]


def test_unknown_capabilities_resolve_revenue_to_item_revenue(
    analyst_conn, synthetic: SyntheticIds
) -> None:
    rows = _rows(
        analyst_conn,
        synthetic.a,
        "SELECT order_id, item_revenue, discounts, refunds, net_revenue, revenue "
        "FROM analytics.order_facts",
    )
    for r in rows:
        assert r.discounts is None and r.refunds is None and r.net_revenue is None, r
        assert r.revenue == r.item_revenue, r


def test_present_capabilities_resolve_revenue_to_net_revenue(
    analyst_conn, synthetic: SyntheticIds
) -> None:
    rows = _rows(
        analyst_conn,
        synthetic.b,
        "SELECT order_id, net_revenue, revenue, discounts FROM analytics.order_facts",
    )
    assert {r.order_id: r.net_revenue for r in rows} == EXPECTED_B["net_revenue_by_order"]
    assert all(r.revenue == r.net_revenue for r in rows)
    # A missing discount on a 'present' dataset means 0, not unknown.
    assert {r.order_id: r.discounts for r in rows}["b2"] == Decimal("0.00")


def test_is_first_order_counts_only_valid_orders(analyst_conn, synthetic: SyntheticIds) -> None:
    rows = _rows(
        analyst_conn, synthetic.a, "SELECT order_id FROM analytics.order_facts WHERE is_first_order"
    )
    assert {r.order_id for r in rows} == EXPECTED_A["first_orders"]


def test_cancelled_order_is_not_valid(analyst_conn, synthetic: SyntheticIds) -> None:
    rows = _rows(
        analyst_conn, synthetic.a, "SELECT order_id FROM analytics.order_facts WHERE NOT is_valid"
    )
    assert {r.order_id for r in rows} == EXPECTED_A["invalid_orders"]


def test_order_facts_dimensions_and_units(analyst_conn, synthetic: SyntheticIds) -> None:
    rows = _rows(
        analyst_conn,
        synthetic.a,
        "SELECT order_id, state, region, order_month, order_date, units, shipping "
        "FROM analytics.order_facts ORDER BY order_id",
    )
    by_id = {r.order_id: r for r in rows}
    assert (by_id["o5"].state, by_id["o5"].region) == ("BA", "NE")
    assert (by_id["o1"].state, by_id["o1"].region) == ("SP", "SE")
    assert str(by_id["o3"].order_month) == "2018-02-01"
    assert str(by_id["o3"].order_date) == "2018-02-05"
    assert by_id["o2"].units == 2
    assert by_id["o1"].shipping == Decimal("15.00")


def test_order_line_facts_sum_to_order_facts(analyst_conn, synthetic: SyntheticIds) -> None:
    rows = _rows(
        analyst_conn,
        synthetic.a,
        "SELECT category, SUM(line_item_revenue) FROM analytics.order_line_facts "
        "WHERE is_valid GROUP BY category",
    )
    assert dict(rows) == EXPECTED_A["revenue_by_category"]
    lines = _rows(analyst_conn, synthetic.a, "SELECT line_discount FROM analytics.order_line_facts")
    assert len(lines) == 9 and all(r.line_discount is None for r in lines)


def test_payment_facts(analyst_conn, synthetic: SyntheticIds) -> None:
    rows = _rows(
        analyst_conn,
        synthetic.a,
        "SELECT order_id, payment_type, amount, is_valid FROM analytics.payment_facts",
    )
    assert len(rows) == 7
    assert sum(r.amount for r in rows) == Decimal("523.00")
    assert {r.order_id for r in rows if not r.is_valid} == {"o4"}


def test_views_are_owned_by_qm_owner_and_not_security_invoker(owner_conn) -> None:
    rows = owner_conn.execute(
        text(
            "SELECT c.relname, pg_get_userbyid(c.relowner) AS owner, c.reloptions "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'analytics' AND c.relkind = 'v'"
        )
    ).all()
    names = {r.relname for r in rows}
    assert {"order_facts", "order_line_facts", "payment_facts"} <= names
    for r in rows:
        assert r.owner == "qm_owner", r.relname
        assert not any("security_invoker" in opt for opt in (r.reloptions or [])), r.relname
