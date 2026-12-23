"""POST /api/datasets/{id}/rca against the hand-calculated synthetic fixture.

Dataset A, Feb 2018 vs Jan 2018 (valid orders):
  Jan: o1 150.00 (c1 SP/SE new; toys 100 + books 50), o2 30.00 (c2 SP/SE new; books 30)
  Feb: o3 100.00 (c1 SE returning; garden 80 + toys 20), o5 85.50 (c3 BA/NE new;
       garden 60 + books 25.50); o4 cancelled (40.00)
  R0 = 180, N0 = 2, A0 = 90 | R1 = 185.50, N1 = 2, A1 = 92.75 | ΔR = 5.50
  Volume effect = 0; AOV effect = 2.75 x 4 / 2 = 5.50
  category: garden +140, toys -80, books -54.50 | region: NE +85.50, SE -80
  customer_type: returning +100, new -94.50
  Top contributor garden: share 140 / 5.5 ≥ 40%, 140 ≥ 5% of 180 -> drill garden by region:
  SE +80 (o3), NE +60 (o5).
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.metrics.engine import ITEM_REVENUE_CAVEAT
from tests.fixtures.synthetic import SyntheticIds

FEB = {"start": "2018-02-01", "end": "2018-02-28"}
JAN = {"start": "2018-01-01", "end": "2018-01-31"}


def rca(client: TestClient, headers, dataset_id: int, **body) -> Any:
    return client.post(
        f"/api/datasets/{dataset_id}/rca", json={"metric": "revenue", **body}, headers=headers
    )


@pytest.fixture
def result_a(client, owner_headers, synthetic: SyntheticIds) -> dict:
    response = rca(client, owner_headers, synthetic.a, current=FEB)
    assert response.status_code == 200, response.text
    return response.json()


def segments(result: dict) -> dict:
    return {s["segment"]: s["delta"] for s in result["segments"]}


def test_response_schema(result_a) -> None:
    assert set(result_a) == {
        "metric", "measure_used", "status", "current", "baseline", "dimensions", "totals",
        "contributions", "contributors", "offsets", "drilldown", "cancellations", "refunds",
        "history", "caveats", "evidence", "run_id",
    }  # fmt: skip
    assert result_a["baseline"] == JAN  # default: the previous complete month
    assert result_a["dimensions"] == ["category", "region", "customer_type"]
    assert result_a["status"] == "ok" and result_a["measure_used"] == "item revenue"
    assert ITEM_REVENUE_CAVEAT in result_a["caveats"]


def test_totals_and_bridge(result_a) -> None:
    t = result_a["totals"]
    assert (t["revenue0"], t["orders0"], t["aov0"]) == (180.0, 2, 90.0)
    assert (t["revenue1"], t["orders1"], t["aov1"]) == (185.5, 2, 92.75)
    assert t["delta_revenue"] == pytest.approx(5.5)
    assert t["volume_effect"] == pytest.approx(0) and t["aov_effect"] == pytest.approx(5.5)
    assert abs(t["residual"]) <= 0.01
    assert t["growth"] == pytest.approx(5.5 / 180)


def test_contributions_sum_and_values(result_a) -> None:
    by_dim = {c["dimension"]: c for c in result_a["contributions"]}
    assert segments(by_dim["category"]) == pytest.approx(
        {"garden": 140, "toys": -80, "books": -54.5}
    )
    assert segments(by_dim["region"]) == pytest.approx({"NE": 85.5, "SE": -80})
    assert segments(by_dim["customer_type"]) == pytest.approx({"returning": 100, "new": -94.5})
    for c in result_a["contributions"]:
        assert sum(segments(c).values()) == pytest.approx(5.5)


def test_ranking_and_offsets(result_a) -> None:
    assert [(f["dimension"], f["segment"]) for f in result_a["contributors"]] == [
        ("category", "garden"),
        ("customer_type", "returning"),
        ("region", "NE"),
    ]
    assert result_a["contributors"][0]["share"] == pytest.approx(140 / 5.5)  # > 100%
    assert [(f["dimension"], f["segment"]) for f in result_a["offsets"]] == [
        ("customer_type", "new"),
        ("category", "toys"),
        ("region", "SE"),
        ("category", "books"),
    ]


def test_drilldown_one_level(result_a, app_conn) -> None:
    d = result_a["drilldown"]
    assert d["triggered"] is True
    assert d["parent"] == {"dimension": "category", "segment": "garden"}
    assert d["dimension"] == "region"
    assert segments(d) == pytest.approx({"SE": 80, "NE": 60})
    assert sum(segments(d).values()) == pytest.approx(140)
    assert "drilldown" not in d  # never more than one level
    queries = app_conn.execute(
        text(
            "SELECT count(*) FILTER (WHERE sql_text LIKE '%%(parent)s%%') AS drills, count(*) "
            "FROM meta.audit_queries q JOIN meta.audit_runs r USING (run_id) "
            "WHERE r.run_id = CAST(:run AS uuid)"
        ),
        {"run": result_a["run_id"]},
    ).one()
    # totals + 3 dimensions + 1 drill + cancellations + monthly history (no refunds on A)
    assert tuple(queries) == (1, 7)


def test_cancellations_refunds_history(result_a) -> None:
    c = result_a["cancellations"]
    assert (c["orders0"], c["cancelled0"], c["cancelled_value0"], c["rate0"]) == (2, 0, 0, 0)
    assert (c["orders1"], c["cancelled1"], c["cancelled_value1"]) == (3, 1, 40.0)
    assert c["rate1"] == pytest.approx(1 / 3)
    r = result_a["refunds"]
    assert r["status"] == "not_available" and r["missing"]
    evidence = {e["id"]: e for e in result_a["evidence"]}
    assert evidence[r["evidence_id"]]["status"] == "not_available"
    assert evidence[r["evidence_id"]]["value"] is None
    h = result_a["history"]
    # Only Jan and Feb 2018 are complete in A, so one comparable change: Feb vs Jan.
    assert h["status"] == "ok" and (h["of_n"], h["rank"], h["direction"]) == (1, 1, "increase")
    assert h["change"] == pytest.approx(5.5) and h["median_abs_change"] == pytest.approx(5.5)


def _numbers_have_evidence(node: Any, evidence: dict, path: str = "") -> int:
    """Every int/float in the result has an evidence item with the same value."""
    checked = 0
    if isinstance(node, dict):
        ids = node.get("evidence_ids", {})
        for key, value in node.items():
            if key in ("evidence_ids", "evidence"):
                continue
            if isinstance(value, int | float) and not isinstance(value, bool):
                assert key in ids, f"{path}.{key} = {value} has no evidence"
                assert evidence[ids[key]]["value"] == value, f"{path}.{key}"
                checked += 1
            else:
                checked += _numbers_have_evidence(value, evidence, f"{path}.{key}")
    elif isinstance(node, list):
        for i, item in enumerate(node):
            checked += _numbers_have_evidence(item, evidence, f"{path}[{i}]")
    return checked


def test_every_number_has_an_evidence_item(result_a) -> None:
    evidence = {e["id"]: e for e in result_a["evidence"]}
    assert len(evidence) == len(result_a["evidence"])  # unique ids
    assert _numbers_have_evidence(result_a, evidence) > 50
    shares = [e for e in result_a["evidence"] if "share of the change" in e["label"]]
    assert shares and all(e["unit"] == "ratio" and e["display"].endswith("%") for e in shares)
    effects = {e["label"]: e for e in result_a["evidence"]}
    assert effects["AOV effect"]["display"] == "R$ 5.50"
    assert effects["Revenue growth"]["display"] == "3.1%"
    assert effects["AOV effect"]["source_query_id"] is not None


def test_refund_impact_when_present(client, owner_headers, synthetic) -> None:
    # B: Jan b1 net 130 (refund 50) + b2 100; Feb b4 net 110 (refund 30), b3 unavailable.
    body = rca(client, owner_headers, synthetic.b, current=FEB).json()
    assert body["measure_used"] == "net revenue"
    assert ITEM_REVENUE_CAVEAT not in body["caveats"]
    t = body["totals"]
    assert (t["revenue0"], t["revenue1"], t["delta_revenue"]) == (230.0, 110.0, -120.0)
    r = body["refunds"]
    assert r["status"] == "ok"
    assert (r["refunds0"], r["refunds1"]) == (50.0, 30.0)
    assert r["rate0"] == pytest.approx(50 / 300) and r["rate1"] == pytest.approx(30 / 150)
    cat = {c["dimension"]: c for c in body["contributions"]}["category"]
    assert segments(cat) == pytest.approx({"toys": -100, "electronics": -20})


def test_partial_period_caveat(client, owner_headers, synthetic) -> None:
    body = rca(client, owner_headers, synthetic.a,
               current={"start": "2018-03-01", "end": "2018-03-31"}).json()  # fmt: skip
    assert body["status"] == "partial_period"
    assert any("2018-03" in c for c in body["caveats"])
    assert body["history"]["status"] == "not_available"


def test_same_period_and_custom_dimensions(client, owner_headers, synthetic) -> None:
    body = rca(client, owner_headers, synthetic.a, current=FEB, baseline=FEB,
               dimensions=["state"]).json()  # fmt: skip
    assert body["totals"]["delta_revenue"] == 0
    assert body["contributors"] == [] and body["offsets"] == []
    assert body["drilldown"]["triggered"] is False
    assert any("same" in c for c in body["caveats"])
    assert body["dimensions"] == ["state"]


def test_non_month_period_has_no_history(client, owner_headers, synthetic) -> None:
    body = rca(client, owner_headers, synthetic.a,
               current={"start": "2018-02-01", "end": "2018-02-14"}).json()  # fmt: skip
    assert body["baseline"] == {"start": "2018-01-18", "end": "2018-01-31"}
    assert body["history"]["status"] == "not_applicable"


@pytest.mark.parametrize(
    "body",
    [
        {"metric": "aov", "current": FEB},
        {"current": FEB, "dimensions": ["customer_id"]},
        {"current": FEB, "baseline": {"start": "2018-02-10", "end": "2018-03-10"}},  # overlap
        {"current": {"start": "2018-02-28", "end": "2018-02-01"}},
        {"current": FEB, "unexpected": 1},
    ],
)
def test_bad_requests(client, owner_headers, synthetic, body) -> None:
    response = client.post(f"/api/datasets/{synthetic.a}/rca", json=body, headers=owner_headers)
    assert response.status_code == 422
    assert set(response.json()["error"]) == {"code", "message", "details"}


def test_other_user_gets_404(client, other_headers, synthetic) -> None:
    assert rca(client, other_headers, synthetic.a, current=FEB).status_code == 404


def test_requires_auth(client, synthetic) -> None:
    assert client.post(f"/api/datasets/{synthetic.a}/rca", json={"current": FEB}).status_code == 401
