"""Every registry metric against the hand-calculated synthetic values (tests/fixtures/synthetic)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from app.audit import store
from app.metrics import engine
from app.metrics.engine import ITEM_REVENUE_CAVEAT, DatasetInfo, MetricError
from app.metrics.registry import (
    REGISTRY_PATH,
    RegistryError,
    get_registry,
    load_registry,
    sync_registry,
)
from app.sqlguard.validator import ValidatedSQL, validate
from tests.fixtures.synthetic import EXPECTED_A, EXPECTED_B, SyntheticIds

D = Decimal
JAN1, FEB1, FEB28, MAR31 = date(2018, 1, 1), date(2018, 2, 1), date(2018, 2, 28), date(2018, 3, 31)

SPEC_METRICS = {
    "item_revenue", "net_revenue", "revenue", "shipping_revenue", "order_volume", "aov",
    "revenue_growth", "revenue_by_category", "revenue_by_region", "revenue_by_state",
    "new_vs_returning_revenue", "refund_rate_value", "refund_rate_orders", "cancellation_rate",
    "cancelled_order_value", "repeat_customer_share", "cohort_retention",
}  # fmt: skip


def dataset_info(app_conn, dataset_id: int) -> DatasetInfo:
    row = (
        app_conn.execute(
            text(
                "SELECT dataset_id, capabilities, complete_months, coverage_start, coverage_end "
                "FROM meta.datasets WHERE dataset_id = :d"
            ),
            {"d": dataset_id},
        )
        .mappings()
        .one()
    )
    return DatasetInfo.from_row(dict(row))


@pytest.fixture
def a(app_conn, synthetic: SyntheticIds) -> DatasetInfo:
    return dataset_info(app_conn, synthetic.a)


@pytest.fixture
def b(app_conn, synthetic: SyntheticIds) -> DatasetInfo:
    return dataset_info(app_conn, synthetic.b)


@pytest.fixture
def ctx(synthetic: SyntheticIds) -> store.AuditContext:
    return store.start_run(synthetic.owner_user_id, synthetic.a, route="api")


def segments(result: dict) -> dict:
    return {s["segment"]: s["value"] for s in result["breakdown"]}


def query_count(app_conn, ctx) -> int:
    return app_conn.execute(
        text("SELECT COUNT(*) FROM meta.audit_queries WHERE run_id = :r"), {"r": ctx.run_id}
    ).scalar_one()


# --- registry --------------------------------------------------------------------------------


def test_registry_has_every_spec_metric() -> None:
    assert set(get_registry()) == SPEC_METRICS


def test_every_registry_template_passes_sqlguard() -> None:
    for metric in get_registry().values():
        for grain, dimension in metric.variants():
            result = validate(metric.render(grain, dimension))
            assert isinstance(result, ValidatedSQL), (metric.key, grain, dimension, result)
            assert set(result.params) == {"start", "end"}
            assert result.tables and all(t.startswith("analytics.") for t in result.tables)


def test_invalid_template_fails_loading(tmp_path: Path) -> None:
    text_ = REGISTRY_PATH.read_text(encoding="utf-8")
    bad = text_.replace(
        "SELECT {group} AS bucket, SUM(shipping) AS value",
        "SELECT {group} AS bucket, SUM(shipping) + pg_sleep(1) AS value",
    )
    assert bad != text_
    path = tmp_path / "registry.yaml"
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(RegistryError, match="shipping_revenue"):
        load_registry(path)


def test_render_uses_fixed_lookups_only() -> None:
    metric = get_registry()["item_revenue"]
    with pytest.raises(KeyError):
        metric.render(grain="month; DROP TABLE core.orders")
    with pytest.raises(KeyError):
        metric.render(dimension="state; --")


def test_sync_stores_template_hashes(app_conn) -> None:
    registry = get_registry()
    sync_registry(registry)
    rows = {
        r.metric_key: r
        for r in app_conn.execute(
            text(
                "SELECT metric_key, template_sha256, is_active, allowed_dimensions "
                "FROM meta.metric_definitions WHERE is_active"
            )
        )
    }
    assert set(rows) == SPEC_METRICS
    for key, metric in registry.items():
        assert rows[key].template_sha256 == metric.template_sha256
        assert list(rows[key].allowed_dimensions) == list(metric.allowed_dimensions)


# --- dataset A (Olist-like: refunds and discounts unknown) ------------------------------------


def test_item_revenue_and_revenue_label(a, ctx) -> None:
    item = engine.compute(a, "item_revenue", JAN1, MAR31, ctx)
    assert item["value"] == EXPECTED_A["item_revenue"]
    assert item["measure_used"] == "item revenue" and item["unit"] == "currency"

    revenue = engine.compute(a, "revenue", JAN1, MAR31, ctx)
    assert revenue["value"] == EXPECTED_A["item_revenue"]
    assert revenue["measure_used"] == "item revenue"
    assert ITEM_REVENUE_CAVEAT in revenue["caveats"]


def test_partial_period_flag(a, ctx) -> None:
    # March 2018 is not a complete month in dataset A.
    full = engine.compute(a, "revenue", JAN1, MAR31, ctx)
    assert full["status"] == "partial_period"
    assert any("2018-03" in c for c in full["caveats"])
    complete = engine.compute(a, "revenue", JAN1, FEB28, ctx)
    assert complete["status"] == "ok"
    assert complete["value"] == D("365.50")


def test_net_revenue_not_available_without_query(a, ctx, app_conn) -> None:
    result = engine.compute(a, "net_revenue", JAN1, MAR31, ctx)
    assert result["status"] == "not_available" and result["value"] is None
    assert any("refunds" in m for m in result["missing"])
    assert query_count(app_conn, ctx) == 0


@pytest.mark.parametrize("key", ["refund_rate_value", "refund_rate_orders"])
def test_refund_rates_not_available_for_olist_like(a, ctx, app_conn, key) -> None:
    result = engine.compute(a, key, JAN1, MAR31, ctx)
    assert result["status"] == "not_available"
    assert result["value"] is None and result["series"] is None
    assert result["missing"] == ["refunds data is unknown in this dataset (needs present)"]
    assert query_count(app_conn, ctx) == 0


def test_shipping_volume_aov(a, ctx) -> None:
    assert engine.compute(a, "shipping_revenue", JAN1, MAR31, ctx)["value"] == D("43.50")
    assert engine.compute(a, "order_volume", JAN1, MAR31, ctx)["value"] == 5
    aov = engine.compute(a, "aov", JAN1, MAR31, ctx)
    assert aov["value"] == EXPECTED_A["aov"]
    assert aov["measure_used"] == "Item AOV" and ITEM_REVENUE_CAVEAT in aov["caveats"]
    assert (aov["numerator"], aov["denominator"]) == (D("435.50"), 5)


def test_monthly_series(a, ctx) -> None:
    result = engine.compute(a, "revenue", JAN1, MAR31, ctx, grain="month")
    assert [(p["period"].isoformat(), p["value"]) for p in result["series"]] == [
        (k, v) for k, v in EXPECTED_A["revenue_by_month"].items()
    ]


def test_weekly_and_daily_series_fill_gaps(a, ctx) -> None:
    weekly = engine.compute(a, "item_revenue", JAN1, date(2018, 1, 31), ctx, grain="week")
    assert [(p["period"].day, p["value"]) for p in weekly["series"]] == [
        (1, 0),
        (8, D("150.00")),
        (15, D("30.00")),
        (22, 0),
        (29, 0),
    ]
    daily = engine.compute(a, "order_volume", date(2018, 1, 9), date(2018, 1, 11), ctx, grain="day")
    assert [p["value"] for p in daily["series"]] == [0, 1, 0]


def test_revenue_by_dimension(a, ctx) -> None:
    by_region = engine.compute(a, "revenue_by_region", JAN1, MAR31, ctx)
    assert by_region["dimension"] == "region"
    assert segments(by_region) == EXPECTED_A["revenue_by_region"]
    by_state = engine.compute(a, "revenue_by_state", JAN1, MAR31, ctx)
    assert segments(by_state) == EXPECTED_A["revenue_by_state"]
    by_category = engine.compute(a, "revenue_by_category", JAN1, MAR31, ctx)
    assert segments(by_category) == EXPECTED_A["revenue_by_category"]
    assert by_category["breakdown"][0]["segment"] == "toys"  # sorted by value, descending
    new_ret = engine.compute(a, "new_vs_returning_revenue", JAN1, MAR31, ctx)
    assert segments(new_ret) == EXPECTED_A["new_vs_returning"]
    # Segments sum to the total.
    for result in (by_region, by_state, by_category, new_ret):
        assert sum(segments(result).values()) == EXPECTED_A["item_revenue"]


def test_dimension_on_base_metric(a, ctx) -> None:
    result = engine.compute(a, "item_revenue", JAN1, MAR31, ctx, dimension="category")
    assert segments(result) == EXPECTED_A["revenue_by_category"]
    volume = engine.compute(a, "order_volume", JAN1, MAR31, ctx, dimension="category")
    assert segments(volume) == {"toys": 3, "books": 3, "garden": 2}


def test_cancellation_metrics(a, ctx) -> None:
    rate = engine.compute(a, "cancellation_rate", JAN1, MAR31, ctx)
    assert rate["value"] == EXPECTED_A["cancellation_rate"]
    assert rate["display_name"] == "Cancellation rate" and rate["measure_used"] is None
    value = engine.compute(a, "cancelled_order_value", JAN1, MAR31, ctx)
    assert value["value"] == EXPECTED_A["cancelled_order_value"]


def test_repeat_customer_share(a, ctx) -> None:
    result = engine.compute(a, "repeat_customer_share", JAN1, MAR31, ctx)
    assert result["value"] == EXPECTED_A["repeat_customer_share"]
    assert (result["numerator"], result["denominator"]) == (2, 3)


def test_cohort_retention(a, ctx) -> None:
    result = engine.compute(a, "cohort_retention", JAN1, MAR31, ctx)
    cohorts = {c["cohort"].isoformat(): c for c in result["breakdown"]}
    assert {k: c["cohort_size"] for k, c in cohorts.items()} == EXPECTED_A["cohort_sizes"]
    for (cohort, n), retained in EXPECTED_A["cohort_retained"].items():
        point = cohorts[cohort]["retention"][n - 1]
        assert point["n"] == n and point["retained"] == retained
        assert point["value"] == D(retained) / D(EXPECTED_A["cohort_sizes"][cohort])
    assert [p["retained"] for p in cohorts["2018-01-01"]["retention"]] == [1, 1, 0, 0, 0, 0]
    assert [p["retained"] for p in cohorts["2018-02-01"]["retention"]] == [0] * 6


def test_revenue_growth_same_length_prior_period(a, ctx) -> None:
    result = engine.compute(a, "revenue_growth", FEB1, FEB28, ctx)
    # Prior period: the 28 days before 2018-02-01 = 2018-01-04 .. 2018-01-31 (o1 + o2 = 180).
    assert result["prior_period"] == {"start": date(2018, 1, 4), "end": date(2018, 1, 31)}
    assert (result["current"], result["prior"]) == (D("185.50"), D("180.00"))
    assert result["value"] == (D("185.50") - D("180.00")) / D("180.00")
    assert result["measure_used"] == "item revenue" and result["status"] == "ok"


def test_growth_with_zero_prior_is_undefined(a, ctx) -> None:
    result = engine.compute(a, "revenue_growth", date(2018, 1, 10), date(2018, 1, 10), ctx)
    assert result["current"] == D("150.00") and result["prior"] == 0
    assert result["value"] is None


def test_requests_outside_lookups_are_refused(a, ctx) -> None:
    with pytest.raises(MetricError, match="unknown metric"):
        engine.compute(a, "drop_table", JAN1, MAR31, ctx)
    with pytest.raises(MetricError, match="grain"):
        engine.compute(a, "repeat_customer_share", JAN1, MAR31, ctx, grain="month")
    with pytest.raises(MetricError, match="dimension"):
        engine.compute(a, "aov", JAN1, MAR31, ctx, dimension="category")
    with pytest.raises(MetricError, match="start"):
        engine.compute(a, "revenue", MAR31, JAN1, ctx)


def test_every_metric_call_is_audited_as_template(a, ctx, app_conn) -> None:
    engine.compute(a, "revenue", JAN1, MAR31, ctx)
    row = app_conn.execute(
        text(
            "SELECT origin, metric_key, validation_status, execution_status "
            "FROM meta.audit_queries WHERE run_id = :r"
        ),
        {"r": ctx.run_id},
    ).one()
    assert tuple(row) == ("template", "revenue", "passed", "succeeded")


# --- dataset B (refunds and discounts present) -----------------------------------------------


def test_net_revenue_and_label_when_present(b, ctx) -> None:
    net = engine.compute(b, "net_revenue", JAN1, MAR31, ctx)
    assert net["value"] == EXPECTED_B["net_revenue"] and net["status"] == "partial_period"
    revenue = engine.compute(b, "revenue", JAN1, MAR31, ctx)
    assert revenue["value"] == EXPECTED_B["net_revenue"]
    assert revenue["measure_used"] == "net revenue"
    assert ITEM_REVENUE_CAVEAT not in revenue["caveats"]
    item = engine.compute(b, "item_revenue", JAN1, MAR31, ctx)
    assert item["value"] == EXPECTED_B["item_revenue"]
    aov = engine.compute(b, "aov", JAN1, MAR31, ctx)
    assert aov["measure_used"] == "Net AOV" and aov["value"] == D("340.00") / 3


def test_refund_rates_when_present(b, ctx) -> None:
    value = engine.compute(b, "refund_rate_value", JAN1, MAR31, ctx)
    assert value["status"] != "not_available"
    assert value["value"] == EXPECTED_B["refund_rate_value"]
    orders = engine.compute(b, "refund_rate_orders", JAN1, MAR31, ctx)
    assert orders["value"] == EXPECTED_B["refund_rate_orders"]


def test_net_revenue_by_category_sums_to_total(b, ctx) -> None:
    result = engine.compute(b, "revenue_by_category", JAN1, MAR31, ctx)
    assert result["measure_used"] == "net revenue"
    assert segments(result) == EXPECTED_B["revenue_by_category"]
    assert sum(segments(result).values()) == EXPECTED_B["net_revenue"]
    net = engine.compute(b, "net_revenue", JAN1, MAR31, ctx, dimension="category")
    assert segments(net) == EXPECTED_B["revenue_by_category"]


def test_cancellation_rate_is_not_a_refund_rate(b, ctx) -> None:
    rate = engine.compute(b, "cancellation_rate", JAN1, MAR31, ctx)
    assert rate["value"] == D(1) / D(4)
    assert "refund" not in rate["display_name"].lower()


def test_catalogue_availability(a, b) -> None:
    cat_a = {m["key"]: m for m in engine.catalogue(a)}
    cat_b = {m["key"]: m for m in engine.catalogue(b)}
    assert set(cat_a) == SPEC_METRICS
    for key in ("refund_rate_value", "refund_rate_orders", "net_revenue"):
        assert cat_a[key]["available"] is False and cat_a[key]["missing"]
        assert cat_b[key]["available"] is True
    assert cat_a["revenue"]["measure_used"] == "item revenue"
    assert cat_b["revenue"]["measure_used"] == "net revenue"
