"""Metrics and dashboard routes against the synthetic fixture."""

import pytest
from fastapi.testclient import TestClient

from app.metrics.engine import ITEM_REVENUE_CAVEAT
from tests.fixtures.synthetic import SyntheticIds


def kpi(body: dict, key: str) -> dict:
    return next(k for k in body["kpis"] if k["metric"] == key)


def test_dashboard_kpis_match_fixture(client: TestClient, owner_headers, synthetic: SyntheticIds):
    response = client.get(
        f"/api/datasets/{synthetic.a}/dashboard",
        params={"start": "2018-02-01", "end": "2018-02-28"},
        headers=owner_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["previous_period"] == {"start": "2018-01-04", "end": "2018-01-31"}
    assert body["measure_used"] == "item revenue"

    revenue = kpi(body, "revenue")
    assert revenue["measure_used"] == "item revenue"
    assert revenue["value"] == pytest.approx(185.50)  # o3 100.00 + o5 85.50
    assert revenue["previous"] == pytest.approx(180.00)  # o1 150.00 + o2 30.00
    assert revenue["change"] == pytest.approx(5.50 / 180.00)
    orders = kpi(body, "order_volume")
    assert (orders["value"], orders["previous"], orders["change"]) == (2, 2, 0)
    aov = kpi(body, "aov")
    assert aov["measure_used"] == "Item AOV"
    assert aov["value"] == pytest.approx(92.75) and aov["previous"] == pytest.approx(90.00)
    assert ITEM_REVENUE_CAVEAT in body["caveats"]

    series = body["revenue_series"]
    assert series["measure_used"] == "item revenue" and series["grain"] == "month"
    assert series["points"] == [{"period": "2018-02-01", "value": pytest.approx(185.50)}]
    assert body["top_categories"]["measure_used"] == "item revenue"
    assert [(s["segment"], s["value"]) for s in body["top_categories"]["segments"]] == [
        ("garden", pytest.approx(140.00)),
        ("books", pytest.approx(25.50)),
        ("toys", pytest.approx(20.00)),
    ]
    assert {s["segment"]: s["value"] for s in body["regions"]["segments"]} == {
        "SE": pytest.approx(100.00),
        "NE": pytest.approx(85.50),
    }
    assert body["run_id"]


def test_dashboard_defaults_to_coverage_and_net_label(client, owner_headers, synthetic):
    body = client.get(f"/api/datasets/{synthetic.b}/dashboard", headers=owner_headers).json()
    assert body["period"] == {"start": "2018-01-10", "end": "2018-03-03"}
    assert body["measure_used"] == "net revenue"
    assert kpi(body, "aov")["measure_used"] == "Net AOV"
    assert kpi(body, "revenue")["value"] == pytest.approx(340.00)
    assert ITEM_REVENUE_CAVEAT not in body["caveats"]
    assert any("2018-03" in c for c in body["caveats"])  # March is incomplete


def test_metric_route_not_available(client, owner_headers, synthetic):
    response = client.get(
        f"/api/datasets/{synthetic.a}/metrics/refund_rate_value", headers=owner_headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "not_available" and body["value"] is None and body["missing"]


def test_metric_route_series_and_breakdown(client, owner_headers, synthetic):
    series = client.get(
        f"/api/datasets/{synthetic.a}/metrics/revenue",
        params={"start": "2018-01-01", "end": "2018-03-31", "grain": "month"},
        headers=owner_headers,
    ).json()
    assert series["measure_used"] == "item revenue" and series["status"] == "partial_period"
    assert [p["value"] for p in series["series"]] == [
        pytest.approx(180.0),
        pytest.approx(185.5),
        pytest.approx(70.0),
    ]
    breakdown = client.get(
        f"/api/datasets/{synthetic.b}/metrics/revenue",
        params={"start": "2018-01-01", "end": "2018-02-28", "dimension": "category"},
        headers=owner_headers,
    ).json()
    assert breakdown["status"] == "ok" and breakdown["measure_used"] == "net revenue"
    assert {s["segment"]: s["value"] for s in breakdown["breakdown"]} == {
        "electronics": pytest.approx(240.0),
        "toys": pytest.approx(100.0),
    }


def test_catalogue_route(client, owner_headers, synthetic):
    body = client.get(f"/api/datasets/{synthetic.a}/metrics", headers=owner_headers).json()
    entries = {m["key"]: m for m in body}
    assert len(entries) == 17
    assert entries["refund_rate_value"]["available"] is False
    assert entries["item_revenue"]["available"] is True


@pytest.mark.parametrize(
    ("path", "params", "status"),
    [
        ("metrics/nope", {}, 404),
        ("metrics/revenue", {"grain": "year"}, 422),
        ("metrics/revenue", {"dimension": "customer_id"}, 422),
        ("metrics/aov", {"dimension": "category"}, 422),
        ("metrics/revenue", {"start": "2018-03-01", "end": "2018-01-01"}, 422),
        ("dashboard", {"start": "not-a-date"}, 422),
    ],
)
def test_bad_requests_use_error_shape(client, owner_headers, synthetic, path, params, status):
    response = client.get(
        f"/api/datasets/{synthetic.a}/{path}", params=params, headers=owner_headers
    )
    assert response.status_code == status
    assert set(response.json()["error"]) == {"code", "message", "details"}


def test_other_user_gets_404(client, other_headers, synthetic):
    for path in ("metrics", "metrics/revenue", "dashboard"):
        response = client.get(f"/api/datasets/{synthetic.a}/{path}", headers=other_headers)
        assert response.status_code == 404


def test_requires_auth(client, synthetic):
    assert client.get(f"/api/datasets/{synthetic.a}/dashboard").status_code == 401
