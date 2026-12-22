"""The durable ingestion job runner: claiming, recovery, failures and idempotent staging."""

import threading
import uuid
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from app.config import get_settings
from app.ingestion import runner
from app.ingestion.errors import DeterministicIngestionError
from app.ingestion.staging import load_staging
from tests.integration.test_upload_api import files_payload, post


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def no_other_active_jobs(engines: dict[str, Engine]) -> None:
    """Jobs left queued by other tests must not be claimed here."""
    with engines["app"].begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'failed' "
                "WHERE status IN ('queued', 'running')"
            )
        )


@pytest.fixture
def make_job(client, owner_headers, upload_dir):
    def _make() -> tuple[int, int]:
        response = post(client, owner_headers, files_payload(), f"job-{uuid.uuid4().hex[:8]}")
        assert response.status_code == 202, response.text
        body = response.json()
        return body["dataset_id"], body["job_id"]

    return _make


def job_row(engines, job_id: int):
    with engines["app"].connect() as conn:
        return conn.execute(
            text(
                "SELECT j.status, j.stage, j.attempt, j.error_message, d.status AS dataset_status "
                "FROM meta.ingestion_jobs j JOIN meta.datasets d USING (dataset_id) "
                "WHERE j.job_id = :id"
            ),
            {"id": job_id},
        ).one()


def staging_count(engines, dataset_id: int, table: str) -> int:
    with engines["app"].connect() as conn:
        return conn.execute(
            text(f"SELECT count(*) FROM staging.{table} WHERE dataset_id = :d"), {"d": dataset_id}
        ).scalar_one()


def replace_stage(monkeypatch, name: str, fn) -> None:
    stages = [(n, st, fn if n == name else f) for n, st, f in runner.STAGES]
    monkeypatch.setattr(runner, "STAGES", stages)


def make_stale(engines, job_id: int, attempt: int) -> None:
    with engines["app"].begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'running', attempt = :a, "
                "heartbeat_at = now() - interval '10 minutes' WHERE job_id = :id"
            ),
            {"a": attempt, "id": job_id},
        )


def test_concurrent_claims_never_return_the_same_job(make_job) -> None:
    created = {make_job()[1] for _ in range(4)}
    barrier = threading.Barrier(8)
    claimed: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        job = runner.claim_job()
        if job is not None:
            with lock:
                claimed.append(job.job_id)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(claimed) == len(set(claimed)) == 4
    assert set(claimed) == created


def test_claim_sets_running_and_increments_attempt(make_job, engines) -> None:
    _, job_id = make_job()
    job = runner.claim_job()
    assert job is not None and job.job_id == job_id and job.attempt == 1
    row = job_row(engines, job_id)
    assert (row.status, row.attempt) == ("running", 1)


def test_stale_heartbeat_is_requeued(make_job, engines) -> None:
    _, job_id = make_job()
    make_stale(engines, job_id, attempt=1)
    assert runner.recover_stale_jobs() == (1, 0)
    assert job_row(engines, job_id).status == "queued"


def test_third_stale_attempt_fails(make_job, engines) -> None:
    _, job_id = make_job()
    make_stale(engines, job_id, attempt=3)
    assert runner.recover_stale_jobs() == (0, 1)
    row = job_row(engines, job_id)
    assert (row.status, row.error_message, row.dataset_status) == (
        "failed",
        "interrupted repeatedly",
        "failed",
    )


def test_fresh_running_job_is_left_alone(make_job, engines) -> None:
    _, job_id = make_job()
    runner.claim_job()
    assert runner.recover_stale_jobs() == (0, 0)
    assert job_row(engines, job_id).status == "running"


def test_deterministic_error_fails_without_retry(make_job, engines, monkeypatch) -> None:
    dataset_id, job_id = make_job()

    def bad_validate(job):
        raise DeterministicIngestionError("required cast-failure rate 5% > 1%")

    replace_stage(monkeypatch, "validate", bad_validate)
    job = runner.claim_job()
    runner.process_job(job)
    row = job_row(engines, job_id)
    assert (row.status, row.stage, row.attempt) == ("failed", "validate", 1)
    assert "cast-failure" in row.error_message and row.dataset_status == "failed"
    assert staging_count(engines, dataset_id, "olist_orders") == 0
    assert runner.claim_job() is None  # not requeued


def test_transient_error_is_requeued_until_max_attempts(make_job, engines, monkeypatch) -> None:
    _, job_id = make_job()

    def flaky(job):
        raise ConnectionError("database went away")

    replace_stage(monkeypatch, "validate", flaky)
    for expected_attempt in (1, 2):
        job = runner.claim_job()
        assert job.attempt == expected_attempt
        runner.process_job(job)
        assert job_row(engines, job_id).status == "queued"
    job = runner.claim_job()
    runner.process_job(job)
    row = job_row(engines, job_id)
    assert (row.status, row.attempt) == ("failed", 3)
    assert "failed after 3 attempts" in row.error_message


def test_load_staging_is_idempotent(make_job, engines) -> None:
    dataset_id, _ = make_job()
    first = load_staging(dataset_id)
    second = load_staging(dataset_id)
    assert (
        first
        == second
        == {
            "customers": 3,
            "orders": 3,
            "order_items": 4,
            "payments": 3,
            "products": 2,
            "category_translation": 2,
        }
    )
    assert staging_count(engines, dataset_id, "olist_order_items") == 4
    with engines["app"].connect() as conn:
        rows_read = dict(
            conn.execute(
                text(
                    "SELECT logical_table, rows_read FROM meta.dataset_files WHERE dataset_id = :d"
                ),
                {"d": dataset_id},
            ).all()
        )
        empty_as_null = conn.execute(
            text(
                "SELECT order_approved_at IS NULL FROM staging.olist_orders "
                "WHERE dataset_id = :d AND order_id = 'or3'"
            ),
            {"d": dataset_id},
        ).scalar_one()
    assert rows_read == first
    assert empty_as_null


def test_missing_stored_file_is_deterministic(make_job, upload_dir) -> None:
    dataset_id, _ = make_job()
    for path in upload_dir.rglob("*.csv"):
        path.unlink()
    with pytest.raises(DeterministicIngestionError):
        load_staging(dataset_id)


def test_retry_requeues_only_failed_jobs(client, owner_headers, make_job, engines) -> None:
    dataset_id, job_id = make_job()
    url = f"/api/datasets/{dataset_id}/retry"
    queued = client.post(url, headers=owner_headers)
    assert queued.status_code == 409 and queued.json()["error"]["code"] == 409

    with engines["app"].begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'failed', attempt = 3 WHERE job_id = :id"
            ),
            {"id": job_id},
        )
    retried = client.post(url, headers=owner_headers)
    assert retried.status_code == 202, retried.text
    row = job_row(engines, job_id)
    assert (row.status, row.attempt, row.dataset_status) == ("queued", 0, "uploaded")


def test_retry_with_missing_files_fails_clearly(
    client, owner_headers, make_job, engines, upload_dir
) -> None:
    dataset_id, job_id = make_job()
    with engines["app"].begin() as conn:
        conn.execute(
            text("UPDATE meta.ingestion_jobs SET status = 'failed' WHERE job_id = :id"),
            {"id": job_id},
        )
    for path in upload_dir.rglob("*.csv"):
        path.unlink()
    response = client.post(f"/api/datasets/{dataset_id}/retry", headers=owner_headers)
    assert response.status_code == 409
    assert "missing" in response.json()["error"]["message"]


def test_dataset_detail_includes_job(client, owner_headers, make_job) -> None:
    dataset_id, job_id = make_job()
    body = client.get(f"/api/datasets/{dataset_id}", headers=owner_headers).json()
    assert body["job"]["job_id"] == job_id
    assert body["job"]["status"] == "queued"
    assert {"stage", "attempt", "error_message"} <= set(body["job"])


def test_staging_tables_match_the_profile(owner_conn) -> None:
    from app.ingestion import profile_olist

    for lf in profile_olist.FILES:
        columns = owner_conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'staging' AND table_name = :t ORDER BY ordinal_position"
            ),
            {"t": lf.staging_table},
        ).scalars()
        assert list(columns)[2 : 2 + len(lf.columns)] == list(lf.columns), lf.staging_table


def test_runner_takes_a_job_end_to_end_to_ready(make_job, engines) -> None:
    dataset_id, job_id = make_job()
    assert runner.run_once() is True
    row = job_row(engines, job_id)
    assert (row.status, row.stage, row.attempt, row.dataset_status) == (
        "succeeded",
        "load_core",
        1,
        "ready",
    )
