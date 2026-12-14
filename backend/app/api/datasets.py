"""Dataset routes: list, detail and delete (ownership enforced on every route)."""

from typing import Any

from fastapi import APIRouter, Response
from sqlalchemy import text

from app.api.deps import AnyOwnedDataset, CurrentUser
from app.db import app_engine

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


def _public(dataset: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in dataset.items() if k != "owner_user_id"}


@router.get("")
def list_datasets(user: CurrentUser) -> list[dict[str, Any]]:
    with app_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT dataset_id, name, source_profile, status, created_at, ready_at "
                "FROM meta.datasets WHERE owner_user_id = :uid ORDER BY dataset_id"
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
        return {**_public(dataset), "files": [dict(f) for f in files]}


@router.delete("/{dataset_id}", status_code=204)
def delete_dataset(dataset: AnyOwnedDataset) -> Response:
    # ON DELETE CASCADE removes files, jobs, issues, audit rows and every core row.
    with app_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM meta.datasets WHERE dataset_id = :id"),
            {"id": dataset["dataset_id"]},
        )
    return Response(status_code=204)
