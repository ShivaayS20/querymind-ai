"""A sales_v1 file from preview to dashboard, root cause and capabilities."""

import json
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.ingestion.runner import run_once
from tests.fixtures.ingest import core_rows, issue, issues

HEADER = "Bill No,Date,Item,Category,Qty,Amount,Customer,Branch\n"


def shop_csv(rows: list[str] | None = None) -> bytes:
    """Six months with sales on every 1st to last day; July (month 7) sells less Tea."""
    if rows is None:
        rows = []
        bill = 0
        for month, days in ((3, 31), (4, 30), (5, 31), (6, 30), (7, 31)):
            for day in range(1, days + 1):
                bill += 1
                tea = 50 if month == 7 else 100
                branch = "Andheri" if day % 2 else "Bandra"
                date = f"{day:02d}/{month:02d}/2024"
                rows.append(f"{bill},{date},Tea 250 g,Drinks,1,{tea},C{bill % 9},{branch}")
                rows.append(f"{bill},{date},Rice,Food,2,200,C{bill % 9},{branch}")
    return (HEADER + "\n".join(rows) + "\n").encode()


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


def preview(client, headers, content: bytes, name: str = "shop.csv", **data):
    return client.post("/api/datasets/preview", headers=headers, data=data,
                       files={"file": (name, content)})  # fmt: skip


def upload(client, headers, content: bytes, mapping: dict, **data):
    form = {"name": f"shop-{uuid.uuid4().hex[:8]}", "profile": "sales_v1", "currency": "INR",
            "mapping": json.dumps(mapping), **data}  # fmt: skip
    return client.post("/api/datasets", headers=headers, data=form,
                       files=[("files", ("shop.csv", content, "text/csv"))])  # fmt: skip


def load(client, headers, content: bytes, **columns) -> int:
    """Preview, accept the suggestion (with changes), upload and run the job."""
    body = preview(client, headers, content).json()
    mapping = body["mapping"]
    mapping["columns"].update(columns)
    mapping["columns"] = {k: v for k, v in mapping["columns"].items() if v}
    response = upload(client, headers, content, mapping)
    assert response.status_code == 202, response.text
    while run_once():
        pass
    return response.json()["dataset_id"]


def get(client, headers, path: str, **params):
    response = client.get(path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def shop(client, owner_headers, upload_dir) -> int:
    return load(client, owner_headers, shop_csv())


def test_preview_needs_login_and_stores_nothing(client, owner_headers, upload_dir) -> None:
    assert preview(client, {}, shop_csv()).status_code == 401
    body = preview(client, owner_headers, shop_csv()).json()
    assert body["mapping_problems"] == []
    assert body["check"]["blocking"] is None
    assert body["check"]["orders"] == 153
    assert Decimal(str(body["check"]["sales"])) == 122 * 300 + 31 * 250
    assert list(upload_dir.iterdir()) == []


def test_loaded_totals_equal_the_preview(client, owner_headers, shop) -> None:
    dataset = get(client, owner_headers, f"/api/datasets/{shop}")
    assert (dataset["status"], dataset["currency"]) == ("ready", "INR")
    assert dataset["complete_months"] == [f"2024-0{m}-01" for m in (3, 4, 5, 6, 7)]
    assert dataset["files"][0]["rows_loaded"] == 306
    dash = get(client, owner_headers, f"/api/datasets/{shop}/dashboard",
               start="2024-03-01", end="2024-07-31")  # fmt: skip
    kpis = {k["metric"]: k["value"] for k in dash["kpis"]}
    assert kpis["revenue"] == 122 * 300 + 31 * 250
    assert kpis["order_volume"] == 153
    assert {s["segment"] for s in dash["regions"]["segments"]} == {"Andheri", "Bandra"}
    assert {s["segment"]: s["value"] for s in dash["top_categories"]["segments"]} == {
        "Food": 153 * 200, "Drinks": 122 * 100 + 31 * 50,
    }  # fmt: skip


def test_no_change_against_months_before_the_file(client, owner_headers, shop) -> None:
    def dash(start: str) -> dict:
        return get(client, owner_headers, f"/api/datasets/{shop}/dashboard",
                   start=start, end="2024-07-31")  # fmt: skip

    whole = dash("2024-03-01")
    assert all(k["change"] is None and k["previous"] is None for k in whole["kpis"])
    assert any("No comparison with" in c for c in whole["caveats"])
    fair = dash("2024-07-01")  # the previous 31 days are in the file
    assert fair["kpis"][0]["previous"] == 31 * 300
    assert fair["kpis"][0]["change"] == pytest.approx(-50 / 300)


def test_root_cause_on_a_shop_file(client, owner_headers, shop) -> None:
    response = client.post(
        f"/api/datasets/{shop}/rca", headers=owner_headers,
        json={"metric": "revenue", "current": {"start": "2024-07-01", "end": "2024-07-31"},
              "baseline": {"start": "2024-05-01", "end": "2024-05-31"}},
    )  # fmt: skip
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["totals"]["delta_revenue"] == -31 * 50
    assert body["totals"]["volume_effect"] == 0
    top = body["contributors"][0]
    assert (top["dimension"], top["segment"], top["delta"]) == ("category", "Drinks", -1550)
    assert body["drilldown"]["dimension"] == "region"
    assert body["cancellations"]["status"] == "not_available"
    assert "refunds and discounts" in body["caveats"][0]
    history = body["history"]["months"]
    assert [m["month"] for m in history] == [f"2024-0{m}-01" for m in (3, 4, 5, 6, 7)]


def test_missing_columns_are_not_available_never_zero(client, owner_headers, upload_dir) -> None:
    rows = b"Date,Amount\n" + b"".join(b"%d/01/2024,10\n" % d for d in range(1, 32))
    ds = load(client, owner_headers, rows)
    dataset = get(client, owner_headers, f"/api/datasets/{ds}")
    for cap in ("customers", "categories", "regions", "cancellations", "shipping", "refunds"):
        assert dataset["capabilities"][cap] == "unknown"
    period = {"start": "2024-01-01", "end": "2024-01-31"}
    for key in ("cancellation_rate", "shipping_revenue", "repeat_customer_share",
                "revenue_by_region", "new_vs_returning_revenue", "refund_rate_value"):  # fmt: skip
        result = get(client, owner_headers, f"/api/datasets/{ds}/metrics/{key}", **period)
        assert (result["status"], result["value"]) == ("not_available", None), key
    dash = get(client, owner_headers, f"/api/datasets/{ds}/dashboard", **period)
    assert dash["kpis"][0]["value"] == 310
    assert dash["regions"]["segments"] == dash["top_categories"]["segments"] == []
    rca = client.post(f"/api/datasets/{ds}/rca", headers=owner_headers, json={
        "metric": "revenue", "current": {"start": "2024-01-16", "end": "2024-01-31"},
        "baseline": {"start": "2024-01-01", "end": "2024-01-15"}})  # fmt: skip
    assert rca.status_code == 200, rca.text
    assert rca.json()["contributions"] == []
    assert any("No breakdown by" in c for c in rca.json()["caveats"])


def test_refunds_and_discounts_give_net_revenue(client, owner_headers, upload_dir) -> None:
    content = (
        b"Order ID,Date,Item,Amount,Discount Amount,Refund Amount\n"
        b"A,13/01/2024,Tea,100,10,0\nB,14/01/2024,Rice,200,0,50\n"
    )
    ds = load(client, owner_headers, content, discount="Discount Amount")
    result = get(client, owner_headers, f"/api/datasets/{ds}/metrics/revenue",
                 start="2024-01-01", end="2024-01-31")  # fmt: skip
    assert (result["value"], result["measure_used"]) == (240, "net revenue")


def test_reused_bill_numbers_and_cancelled_lines(
    client, owner_headers, upload_dir, engines
) -> None:
    content = (
        b"Bill No,Date,Item,Amount,Branch,Status\n"
        b"1,13/01/2024,Tea,100,Andheri,ok\n"
        b"1,14/02/2024,Tea,70,Andheri,ok\n"  # bill 1 again, a month later
        b"2,14/01/2024,Tea,50,Andheri,ok\n"
        b"2,14/01/2024,Rice,30,Bandra,cancelled\n"  # one line of bill 2 cancelled
        b"3,15/01/2024,Rice,40,,cancelled\n"  # the whole bill cancelled
    )
    ds = load(client, owner_headers, content)
    engine = engines["app"]
    months = core_rows(
        engine, ds,
        "SELECT to_char(o.ordered_at, 'YYYY-MM') AS m, sum(i.line_amount) FROM core.orders o "
        "JOIN core.order_items i USING (dataset_id, order_id) WHERE o.is_valid "
        "GROUP BY 1 ORDER BY 1",
    )  # fmt: skip
    assert [tuple(r) for r in months] == [("2024-01", 150), ("2024-02", 70)]
    assert core_rows(engine, ds, "SELECT count(*) FROM core.orders WHERE NOT is_valid") == [(1,)]
    assert issue(engine, ds, "order_number_reused").affected_rows == 1
    assert issue(engine, ds, "cancelled_line").amount == 30


def test_one_product_in_two_categories_keeps_both(client, owner_headers, upload_dir) -> None:
    content = (
        HEADER + "1,13/01/2024,Mix,Food,1,10,A,X\n2,14/01/2024,Mix,Drinks,1,5,A,X\n"
    ).encode()
    ds = load(client, owner_headers, content)
    result = get(client, owner_headers, f"/api/datasets/{ds}/metrics/revenue_by_category",
                 start="2024-01-01", end="2024-01-31")  # fmt: skip
    assert {s["segment"]: s["value"] for s in result["breakdown"]} == {"Food": 10, "Drinks": 5}


def test_blank_category_takes_the_products_only_category(
    client, owner_headers, upload_dir, engines
) -> None:
    content = (
        HEADER + "1,13/01/2024,Rice,Food,1,10,A,X\n2,14/01/2024,Rice,,1,5,A,X\n"
        "3,15/01/2024,Mix,Food,1,1,A,X\n4,15/01/2024,Mix,Drinks,1,2,A,X\n"
        "5,15/01/2024,Mix,,1,4,A,X\n6,15/01/2024,Pen,,1,7,A,X\n"
    ).encode()
    ds = load(client, owner_headers, content)
    rows = core_rows(
        engines["app"], ds,
        "SELECT p.product_id, p.category, sum(i.line_amount)::int FROM core.order_items i "
        "JOIN core.products p USING (dataset_id, product_id) GROUP BY 1, 2 ORDER BY 1",
    )  # fmt: skip
    assert [tuple(r) for r in rows] == [
        ("Mix (Drinks)", "Drinks", 2), ("Mix (Food)", "Food", 1), ("Mix (unknown)", "unknown", 4),
        ("Pen", "unknown", 7), ("Rice", "Food", 15),
    ]  # fmt: skip
    assert issue(engines["app"], ds, "category_from_product").affected_rows == 1


def test_no_customer_name_reaches_the_database(client, owner_headers, upload_dir, engines) -> None:
    content = (HEADER + "1,13/01/2024,Tea,Food,1,10,Ravi Kumar,X\n").encode()
    ds = load(client, owner_headers, content)
    rows = core_rows(engines["app"], ds, "SELECT customer_id FROM core.customers")
    with engines["app"].connect() as conn:
        staged = conn.execute(
            text("SELECT s::text FROM staging.sales_lines s WHERE dataset_id = :d"), {"d": ds}
        ).scalar_one()
    assert "ravi" not in (str(rows) + staged).lower()


def test_bad_uploads_are_refused_with_a_reason(client, owner_headers, upload_dir) -> None:
    good = preview(client, owner_headers, shop_csv()).json()["mapping"]
    cases = [
        (upload(client, owner_headers, shop_csv(), good, currency="XXX"), "currency"),
        (upload(client, owner_headers, shop_csv(), {**good, "sql": "x"}), "mapping"),
        (upload(client, owner_headers, shop_csv(), {**good, "columns": {"order_date": "Date"}}),
         "sales amount"),
        (upload(client, owner_headers, shop_csv(), {**good, "columns": {
            **good["columns"], "line_total": "Item"}}), "No row has"),
        (client.post("/api/datasets", headers=owner_headers, data={
            "name": "x", "profile": "sales_v1", "currency": "INR"},
            files=[("files", ("s.csv", shop_csv(), "text/csv"))]), "mapping is required"),
    ]  # fmt: skip
    for response, message in cases:
        assert response.status_code == 422, response.text
        assert message in response.json()["error"]["message"]
    assert preview(client, owner_headers, b"hello\n").status_code == 422
    assert preview(client, owner_headers, b"PK\x03\x04junk", "a.xlsx").status_code == 400
    assert preview(client, owner_headers, b"x", "a.pdf").status_code == 400
    assert list(upload_dir.iterdir()) == []


def test_retry_reads_the_file_the_same_way(client, owner_headers, shop, engines) -> None:
    before = issues(engines["app"], shop)
    with engines["app"].begin() as conn:
        conn.execute(text("UPDATE meta.ingestion_jobs SET status = 'failed' WHERE dataset_id = :d"),
                     {"d": shop})  # fmt: skip
    assert client.post(f"/api/datasets/{shop}/retry", headers=owner_headers).status_code == 202
    while run_once():
        pass
    dash = get(client, owner_headers, f"/api/datasets/{shop}/dashboard",
               start="2024-03-01", end="2024-07-31")  # fmt: skip
    assert dash["kpis"][0]["value"] == 122 * 300 + 31 * 250
    assert len(issues(engines["app"], shop)) == len(before)


def test_other_users_cannot_see_a_shop_dataset(client, other_headers, shop) -> None:
    assert client.get(f"/api/datasets/{shop}", headers=other_headers).status_code == 404
