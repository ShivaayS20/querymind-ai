"""Run the ingestion stages directly on a small Olist-shaped fixture."""

import hashlib
import uuid
from pathlib import Path

from sqlalchemy import Engine, text

from app.ingestion.load_core import load_core
from app.ingestion.staging import load_staging
from app.ingestion.upload import StoredFile, insert_records
from app.ingestion.validate import validate
from tests.fixtures.olist_files import write_files


def prepare_dataset(upload_dir: Path, owner_user_id: int, data: dict) -> tuple[int, int]:
    """Write the files under UPLOAD_DIR and create dataset, files and a queued job."""
    dataset_uuid = uuid.uuid4().hex
    paths = write_files(upload_dir / dataset_uuid, data)
    stored = [
        StoredFile(
            original_filename=path.name,
            kind="csv",
            path=path,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            size_bytes=path.stat().st_size,
            logical_table=logical,
        )
        for logical, path in paths.items()
    ]
    return insert_records(
        owner_user_id, f"ingest-{dataset_uuid[:10]}", "olist_v1", dataset_uuid, stored
    )


def mark_running(engine: Engine, job_id: int, attempt: int = 1) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'running', attempt = :a, "
                "heartbeat_at = now() WHERE job_id = :id"
            ),
            {"a": attempt, "id": job_id},
        )


def run_pipeline(engine: Engine, dataset_id: int, job_id: int) -> None:
    """load_staging → validate → load_core, as the runner would for attempt 1."""
    mark_running(engine, job_id)
    load_staging(dataset_id)
    validate(dataset_id)
    load_core(dataset_id, job_id, 1)


def issues(engine: Engine, dataset_id: int) -> list:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT q.check_name, q.severity, q.column_name, q.affected_rows, q.amount, "
                "q.action_taken, q.details FROM meta.data_quality_issues q "
                "WHERE q.dataset_id = :d ORDER BY q.issue_id"
            ),
            {"d": dataset_id},
        ).all()


def issue(engine: Engine, dataset_id: int, check: str, **match):
    """The single issue row for `check` (optionally filtered by details/severity)."""
    found = [
        r
        for r in issues(engine, dataset_id)
        if r.check_name == check
        and all(
            (r.details or {}).get(k) == v
            if k not in ("severity", "column_name")
            else getattr(r, k) == v
            for k, v in match.items()
        )
    ]
    assert len(found) == 1, (check, match, found)
    return found[0]


def quarantined(engine: Engine, dataset_id: int, staging_table: str) -> dict[int, str]:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    f"SELECT source_row, quarantine_reason FROM staging.{staging_table} "
                    "WHERE dataset_id = :d AND quarantine_reason IS NOT NULL"
                ),
                {"d": dataset_id},
            ).all()
        )


def core_rows(engine: Engine, dataset_id: int, sql: str) -> list:
    with engine.begin() as conn:
        conn.execute(text(f"SET LOCAL app.dataset_id = {int(dataset_id)}"))
        return conn.execute(text(sql)).all()
