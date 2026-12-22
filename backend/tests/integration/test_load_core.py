"""load_core: mapping, dedupe, atomicity and idempotency."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.ingestion import load_core as load_core_module
from app.ingestion.load_core import load_core
from tests.fixtures import olist_files
from tests.fixtures.ingest import core_rows, mark_running, prepare_dataset, run_pipeline
from tests.fixtures.synthetic import SyntheticIds


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


@pytest.fixture
def loaded(upload_dir, synthetic: SyntheticIds, engines):
    def _load(mutate=None) -> tuple[int, int]:
        data = olist_files.base()
        if mutate:
            mutate(data)
        dataset_id, job_id = prepare_dataset(upload_dir, synthetic.owner_user_id, data)
        run_pipeline(engines["app"], dataset_id, job_id)
        return dataset_id, job_id

    return _load


def counts(engine, ds) -> dict[str, int]:
    return {
        t: core_rows(engine, ds, f"SELECT count(*) FROM core.{t}")[0][0]
        for t in ("customers", "orders", "order_items", "payments", "products")
    }


def test_full_load_counts_and_status(loaded, engines) -> None:
    ds, job_id = loaded()
    assert counts(engines["app"], ds) == {
        "customers": 2,
        "orders": 3,
        "order_items": 4,
        "payments": 3,
        "products": 2,
    }
    with engines["app"].connect() as conn:
        d = conn.execute(
            text(
                "SELECT status, ready_at, coverage_start, coverage_end, complete_months, "
                "capabilities FROM meta.datasets WHERE dataset_id = :d"
            ),
            {"d": ds},
        ).one()
        job = conn.execute(
            text("SELECT status, finished_at FROM meta.ingestion_jobs WHERE job_id = :j"),
            {"j": job_id},
        ).one()
        files = dict(
            conn.execute(
                text(
                    "SELECT logical_table, rows_loaded FROM meta.dataset_files "
                    "WHERE dataset_id = :d"
                ),
                {"d": ds},
            ).all()
        )
    assert d.status == "ready" and d.ready_at is not None
    assert (d.coverage_start, d.coverage_end) == (date(2018, 1, 10), date(2018, 2, 12))
    # January is complete; February ends after coverage_end (2018-02-12), so it is partial.
    assert d.complete_months == [date(2018, 1, 1)]
    assert d.capabilities == {"refunds": "unknown", "discounts": "unknown", "tax": "unknown"}
    assert job.status == "succeeded" and job.finished_at is not None
    assert files["customers"] == 3 and files["order_items"] == 4


def test_customers_deduplicated_most_recent_state_wins(loaded, engines) -> None:
    ds, _ = loaded()
    rows = core_rows(
        engines["app"],
        ds,
        "SELECT customer_id, city, state FROM core.customers " "ORDER BY customer_id",
    )
    # U1 ordered as cu1 (SP, Jan) and cu2 (RJ, Feb): the most recent order wins.
    assert [tuple(r) for r in rows] == [("U1", "rio de janeiro", "RJ"), ("U2", "salvador", "BA")]


def test_order_customer_maps_to_unique_id(loaded, engines) -> None:
    ds, _ = loaded()
    rows = core_rows(
        engines["app"],
        ds,
        "SELECT order_id, customer_id, source_customer_ref, "
        "status, approved_at FROM core.orders ORDER BY order_id",
    )
    assert [(r.order_id, r.customer_id, r.source_customer_ref) for r in rows] == [
        ("or1", "U1", "cu1"),
        ("or2", "U1", "cu2"),
        ("or3", "U2", "cu3"),
    ]
    assert rows[2].status == "canceled" and rows[2].approved_at is None


def test_item_mapping(loaded, engines) -> None:
    ds, _ = loaded()
    row = core_rows(
        engines["app"],
        ds,
        "SELECT * FROM core.order_items " "WHERE order_id = 'or1' AND line_number = 1",
    )[0]
    assert (row.quantity, row.unit_price, row.shipping_amount) == (
        1,
        Decimal("100.00"),
        Decimal("10.00"),
    )
    assert row.discount_amount is None and row.tax_amount is None
    assert (row.product_id, row.seller_id) == ("pr1", "se1")


def test_product_categories(loaded, engines) -> None:
    def mutate(d):
        d["products"].append(
            {**d["products"][0], "product_id": "pr3", "product_category_name": "cama_mesa"}
        )
        d["products"].append({**d["products"][0], "product_id": "pr4", "product_category_name": ""})

    ds, _ = loaded(mutate)
    rows = core_rows(
        engines["app"],
        ds,
        "SELECT product_id, category, category_source " "FROM core.products ORDER BY product_id",
    )
    assert [tuple(r) for r in rows] == [
        ("pr1", "health_beauty", "translated"),
        ("pr2", "toys", "translated"),
        ("pr3", "cama_mesa", "untranslated"),
        ("pr4", "unknown", "missing"),
    ]


def test_crash_before_commit_leaves_core_empty(upload_dir, synthetic, engines, monkeypatch):
    ds, job_id = prepare_dataset(upload_dir, synthetic.owner_user_id, olist_files.base())

    def crash(*args, **kwargs):
        raise RuntimeError("simulated crash before commit")

    monkeypatch.setattr(load_core_module, "reconcile", crash)
    from app.ingestion.staging import load_staging
    from app.ingestion.validate import validate

    mark_running(engines["app"], job_id)
    load_staging(ds)
    validate(ds)
    with pytest.raises(RuntimeError, match="simulated crash"):
        load_core(ds, job_id, 1)
    assert counts(engines["app"], ds) == dict.fromkeys(
        ("customers", "orders", "order_items", "payments", "products"), 0
    )
    with engines["app"].connect() as conn:
        status = conn.execute(
            text("SELECT status FROM meta.datasets WHERE dataset_id = :d"), {"d": ds}
        ).scalar_one()
    assert status != "ready"


def test_rerun_gives_identical_counts(loaded, engines) -> None:
    ds, job_id = loaded()
    first = counts(engines["app"], ds)
    mark_running(engines["app"], job_id)
    load_core(ds, job_id, 1)
    assert counts(engines["app"], ds) == first


def test_load_core_refuses_a_job_it_no_longer_owns(upload_dir, synthetic, engines) -> None:
    ds, job_id = prepare_dataset(upload_dir, synthetic.owner_user_id, olist_files.base())
    from app.ingestion.staging import load_staging
    from app.ingestion.validate import validate

    mark_running(engines["app"], job_id, attempt=2)
    load_staging(ds)
    validate(ds)
    with pytest.raises(RuntimeError, match="no longer running"):
        load_core(ds, job_id, 1)  # attempt 1 was superseded by attempt 2
    assert counts(engines["app"], ds)["orders"] == 0


def test_quality_endpoint(loaded, client, owner_headers) -> None:
    def mutate(d):
        d["payments"].append(dict(d["payments"][0]))
        d["orders"][0]["order_approved_at"] = "bad"

    ds, _ = loaded(mutate)
    body = client.get(f"/api/datasets/{ds}/quality", headers=owner_headers).json()
    names = {c["check_name"] for c in body["checks"]}
    assert {"exact_duplicate", "cast_failure_optional"} <= names
    classes = {c["class"]: c["orders"] for c in body["reconciliation"]["classes"]}
    assert classes == {"matched": 3}
    assert body["reconciliation"]["warning"] is False
