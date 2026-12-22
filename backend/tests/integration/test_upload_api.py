"""POST /api/datasets: synchronous validation, storage, and atomic record creation."""

import io
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import Engine, text

from app.config import get_settings
from app.ingestion import profile_olist
from tests.fixtures import olist_files


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


def files_payload(data: dict | None = None, *, rename: dict[str, str] | None = None) -> list:
    data = olist_files.base() if data is None else data
    payload = []
    for logical, rows in data.items():
        name = (rename or {}).get(logical, profile_olist.BY_LOGICAL_TABLE[logical].example_filename)
        payload.append(("files", (name, olist_files.csv_bytes(logical, rows), "text/csv")))
    return payload


def post(client: TestClient, headers, files, name: str | None = None):
    return client.post(
        "/api/datasets",
        headers=headers,
        data={"name": name or f"upload-{uuid.uuid4().hex[:8]}", "profile": "olist_v1"},
        files=files,
    )


def _error(response, status: int) -> dict:
    assert response.status_code == status, response.text
    return response.json()["error"]


def _dataset_count(engines: dict[str, Engine], name: str) -> int:
    with engines["app"].connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM meta.datasets WHERE name = :n"), {"n": name}
        ).scalar_one()


def test_valid_upload_creates_dataset_files_and_job(
    client, owner_headers, upload_dir, engines
) -> None:
    name = f"valid-{uuid.uuid4().hex[:8]}"
    response = post(client, owner_headers, files_payload(), name)
    assert response.status_code == 202, response.text
    body = response.json()
    with engines["app"].connect() as conn:
        ds = conn.execute(
            text("SELECT name, status, source_profile FROM meta.datasets WHERE dataset_id = :d"),
            {"d": body["dataset_id"]},
        ).one()
        files = conn.execute(
            text(
                "SELECT logical_table, storage_path, sha256, size_bytes "
                "FROM meta.dataset_files WHERE dataset_id = :d"
            ),
            {"d": body["dataset_id"]},
        ).all()
        job = conn.execute(
            text("SELECT job_id, status FROM meta.ingestion_jobs WHERE dataset_id = :d"),
            {"d": body["dataset_id"]},
        ).one()
    assert (ds.name, ds.status, ds.source_profile) == (name, "uploaded", "olist_v1")
    assert {f.logical_table for f in files} == {lf.logical_table for lf in profile_olist.FILES}
    for f in files:
        stored = upload_dir / f.storage_path
        assert stored.is_file() and stored.stat().st_size == f.size_bytes
        assert len(f.sha256) == 64
    assert (job.job_id, job.status) == (body["job_id"], "queued")


def test_files_are_identified_by_header_not_filename(client, owner_headers, upload_dir) -> None:
    renamed = {lf.logical_table: f"export_{i}.csv" for i, lf in enumerate(profile_olist.FILES)}
    assert post(client, owner_headers, files_payload(rename=renamed)).status_code == 202


def test_xlsx_file_is_accepted(client, owner_headers, upload_dir) -> None:
    workbook = Workbook()
    sheet = workbook.active
    columns = profile_olist.BY_LOGICAL_TABLE["orders"].columns
    sheet.append(list(columns))
    for row in olist_files.BASE["orders"]:
        sheet.append([row[c] or None for c in columns])
    buffer = io.BytesIO()
    workbook.save(buffer)
    payload = [f for f in files_payload() if not f[1][0].startswith("olist_orders")]
    payload.append(("files", ("orders.xlsx", buffer.getvalue(), "application/octet-stream")))
    assert post(client, owner_headers, payload).status_code == 202


def test_wrong_extension_is_400(client, owner_headers, upload_dir) -> None:
    payload = files_payload(rename={"customers": "customers.txt"})
    assert "csv" in _error(post(client, owner_headers, payload), 400)["message"]


def test_fake_xlsx_is_400(client, owner_headers, upload_dir) -> None:
    payload = files_payload()
    payload[0] = ("files", ("customers.xlsx", b"not a zip file", "application/octet-stream"))
    _error(post(client, owner_headers, payload), 400)


def test_oversized_file_is_413(client, owner_headers, upload_dir, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_file_bytes", 100)
    _error(post(client, owner_headers, files_payload()), 413)


def test_oversized_total_is_413(client, owner_headers, upload_dir, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_total_bytes", 600)
    _error(post(client, owner_headers, files_payload()), 413)


def test_too_many_files_is_400(client, owner_headers, upload_dir) -> None:
    payload = files_payload()
    payload.append(payload[0])
    _error(post(client, owner_headers, payload), 400)


def test_missing_file_is_422(client, owner_headers, upload_dir) -> None:
    data = olist_files.base()
    del data["payments"]
    details = _error(post(client, owner_headers, files_payload(data)), 422)["details"]
    assert [m["logical_table"] for m in details["missing_files"]] == ["payments"]


def test_missing_column_is_422(client, owner_headers, upload_dir) -> None:
    payload = files_payload()
    csv_text = "order_id,order_item_id,product_id,seller_id,price\nor1,1,pr1,se1,100.00\n"
    payload = [p for p in payload if not p[1][0].startswith("olist_order_items")]
    payload.append(("files", ("olist_order_items_dataset.csv", csv_text.encode(), "text/csv")))
    details = _error(post(client, owner_headers, payload), 422)["details"]
    problem = details["file_problems"][0]
    assert problem["logical_table"] == "order_items"
    assert problem["missing_columns"] == ["freight_value"]


def test_non_utf8_csv_is_400(client, owner_headers, upload_dir) -> None:
    payload = files_payload()
    latin1 = (
        "customer_id,customer_unique_id,customer_zip_code_prefix,customer_city,customer_state\n"
    )
    latin1 += "cu1,U1,01000,são paulo,SP\n"
    payload[0] = ("files", ("olist_customers_dataset.csv", latin1.encode("latin-1"), "text/csv"))
    assert "UTF-8" in _error(post(client, owner_headers, payload), 400)["message"]


def test_not_used_olist_file_is_rejected(client, owner_headers, upload_dir) -> None:
    payload = files_payload()
    sellers = b"seller_id,seller_zip_code_prefix,seller_city,seller_state\nse1,01000,sp,SP\n"
    payload[0] = ("files", ("olist_sellers_dataset.csv", sellers, "text/csv"))
    details = _error(post(client, owner_headers, payload), 422)["details"]
    assert "not used by olist_v1" in details["file_problems"][0]["problem"]


def test_duplicate_name_is_409(client, owner_headers, upload_dir) -> None:
    name = f"dup-{uuid.uuid4().hex[:8]}"
    assert post(client, owner_headers, files_payload(), name).status_code == 202
    _error(post(client, owner_headers, files_payload(), name), 409)
    # The rejected upload left no directory behind (only the first one exists).
    assert len([p for p in upload_dir.iterdir() if p.is_dir()]) == 1


def test_failure_after_storing_leaves_no_rows_and_no_files(
    client, owner_headers, upload_dir, engines, monkeypatch
) -> None:
    from app.ingestion import upload

    def boom(*args, **kwargs):
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(upload, "insert_records", boom)
    name = f"boom-{uuid.uuid4().hex[:8]}"
    response = post(client, owner_headers, files_payload(), name)
    _error(response, 500)
    assert _dataset_count(engines, name) == 0
    assert list(upload_dir.iterdir()) == []


def test_upload_requires_auth(client, upload_dir) -> None:
    _error(post(client, {}, files_payload()), 401)
