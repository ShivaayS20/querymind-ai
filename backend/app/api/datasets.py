"""Dataset routes: upload, list, detail, retry and delete (ownership enforced everywhere)."""

import shutil
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Response, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import AnyOwnedDataset, CurrentUser, FullUser
from app.api.errors import ApiError
from app.config import get_settings
from app.db import app_engine
from app.ingestion.upload import handle_upload, preview_sales_file

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


def _public(dataset: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in dataset.items() if k != "owner_user_id"}


def _latest_job(conn, dataset_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            text(
                "SELECT job_id, status, stage, attempt, max_attempts, error_message, "
                "heartbeat_at, created_at, started_at, finished_at "
                "FROM meta.ingestion_jobs WHERE dataset_id = :ds "
                "ORDER BY job_id DESC LIMIT 1"
            ),
            {"ds": dataset_id},
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


def _upload_dir_of(conn, dataset_id: int) -> Path | None:
    path = conn.execute(
        text("SELECT storage_path FROM meta.dataset_files WHERE dataset_id = :ds LIMIT 1"),
        {"ds": dataset_id},
    ).scalar_one_or_none()
    if path is None:
        return None
    return Path(get_settings().upload_dir) / Path(path).parts[0]


@router.post("", status_code=202)
async def upload_dataset(
    user: FullUser,
    files: Annotated[list[UploadFile], File()],
    name: Annotated[str, Form()],
    profile: Annotated[str, Form()] = "olist_v1",
    mapping: Annotated[str | None, Form()] = None,
    currency: Annotated[str | None, Form()] = None,
) -> JSONResponse:
    dataset_id, job_id = await handle_upload(user.user_id, name, profile, files, mapping, currency)
    return JSONResponse(status_code=202, content={"dataset_id": dataset_id, "job_id": job_id})


@router.post("/preview")
async def preview_dataset(
    user: FullUser,
    file: Annotated[UploadFile, File()],
    mapping: Annotated[str | None, Form()] = None,
    sheet: Annotated[str | None, Form()] = None,
) -> dict[str, Any]:
    """Suggested columns for a sales file and what loading it would give; nothing is stored."""
    return await preview_sales_file(file, mapping, sheet)


@router.get("")
def list_datasets(user: CurrentUser) -> list[dict[str, Any]]:
    with app_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT d.dataset_id, d.name, d.source_profile, d.currency, d.status, "
                "d.created_at, d.ready_at, j.status AS job_status, j.stage AS job_stage "
                "FROM meta.datasets d "
                "LEFT JOIN LATERAL (SELECT status, stage FROM meta.ingestion_jobs "
                "  WHERE dataset_id = d.dataset_id ORDER BY job_id DESC LIMIT 1) j ON true "
                "WHERE d.owner_user_id = :uid ORDER BY d.dataset_id"
            ),
            {"uid": user.user_id},
        ).mappings()
        return [dict(r) for r in rows]


@router.get("/{dataset_id}")
def get_dataset(dataset: AnyOwnedDataset) -> dict[str, Any]:
    with app_engine().connect() as conn:
        files = conn.execute(
            text(
                "SELECT logical_table, original_filename, size_bytes, rows_read, rows_loaded, "
                "rows_rejected FROM meta.dataset_files WHERE dataset_id = :id "
                "ORDER BY logical_table"
            ),
            {"id": dataset["dataset_id"]},
        ).mappings()
        return {
            **_public(dataset),
            "job": _latest_job(conn, dataset["dataset_id"]),
            "files": [dict(f) for f in files],
        }


@router.get("/{dataset_id}/quality")
def get_quality(dataset: AnyOwnedDataset) -> dict[str, Any]:
    """The quality issues grouped by check, plus the reconciliation summary."""
    with app_engine().connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT q.check_name, q.severity, q.column_name, q.affected_rows, q.amount, "
                    "q.action_taken, q.details, f.logical_table "
                    "FROM meta.data_quality_issues q "
                    "LEFT JOIN meta.dataset_files f ON f.file_id = q.file_id "
                    "WHERE q.dataset_id = :ds ORDER BY q.issue_id"
                ),
                {"ds": dataset["dataset_id"]},
            )
            .mappings()
            .all()
        )
    checks: dict[str, list[dict[str, Any]]] = {}
    classes: list[dict[str, Any]] = []
    dataset_level: dict[str, Any] | None = None
    for row in rows:
        if row["check_name"] == "reconciliation":
            classes.append(
                {
                    "class": row["details"]["class"],
                    "severity": row["severity"],
                    "orders": row["affected_rows"],
                    "abs_diff_amount": row["amount"],
                    "sum_diff": row["details"]["sum_diff"],
                    "valid_orders": row["details"]["valid_orders"],
                }
            )
        elif row["check_name"] == "reconciliation_dataset":
            dataset_level = {"severity": row["severity"], **row["details"]}
        else:
            checks.setdefault(row["check_name"], []).append(
                {k: v for k, v in row.items() if k != "check_name"}
            )
    return {
        "dataset_id": dataset["dataset_id"],
        "status": dataset["status"],
        "checks": [{"check_name": name, "issues": issues} for name, issues in checks.items()],
        "reconciliation": {
            "classes": classes,
            "warning": bool(dataset_level and dataset_level.get("warning")),
            "dataset": dataset_level,
        },
    }


@router.post("/{dataset_id}/retry", status_code=202)
def retry_dataset(dataset: AnyOwnedDataset, _: FullUser) -> dict[str, Any]:
    dataset_id = dataset["dataset_id"]
    with app_engine().begin() as conn:
        job = _latest_job(conn, dataset_id)
        if job is None or job["status"] != "failed":
            raise ApiError(
                409,
                "only a failed ingestion job can be retried",
                {"job_status": job["status"] if job else None},
            )
        upload_dir = Path(get_settings().upload_dir)
        paths = conn.execute(
            text("SELECT storage_path FROM meta.dataset_files WHERE dataset_id = :ds"),
            {"ds": dataset_id},
        ).scalars()
        missing = [p for p in paths if not (upload_dir / p).is_file()]
        if missing:
            raise ApiError(
                409, "the stored files are missing; upload the dataset again", {"missing": missing}
            )
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'queued', attempt = 0, stage = NULL, "
                "error_message = NULL, started_at = NULL, finished_at = NULL, "
                "heartbeat_at = NULL, updated_at = now() WHERE job_id = :id"
            ),
            {"id": job["job_id"]},
        )
        conn.execute(
            text(
                "UPDATE meta.datasets SET status = 'uploaded', error_message = NULL "
                "WHERE dataset_id = :ds"
            ),
            {"ds": dataset_id},
        )
    return {"dataset_id": dataset_id, "job_id": job["job_id"], "status": "queued"}


@router.delete("/{dataset_id}", status_code=204)
def delete_dataset(dataset: AnyOwnedDataset, _: FullUser) -> Response:
    dataset_id = dataset["dataset_id"]
    with app_engine().begin() as conn:
        job = _latest_job(conn, dataset_id)
        if job is not None and job["status"] == "running":
            raise ApiError(409, "the dataset is being ingested; try again when the job ends")
        upload_dir = _upload_dir_of(conn, dataset_id)
        # ON DELETE CASCADE removes files, jobs, issues, staging, audit rows and core rows.
        conn.execute(text("DELETE FROM meta.datasets WHERE dataset_id = :id"), {"id": dataset_id})
    if upload_dir is not None:
        shutil.rmtree(upload_dir, ignore_errors=True)
    return Response(status_code=204)
