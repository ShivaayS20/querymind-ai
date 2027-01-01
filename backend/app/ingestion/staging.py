"""Stage 1 — load_staging: copy every stored file into its staging table (idempotent)."""

from pathlib import Path

from sqlalchemy import Connection, text

from app.config import get_settings
from app.db import app_engine
from app.ingestion import load_sales, profile_olist, profile_sales
from app.ingestion.errors import DeterministicIngestionError
from app.ingestion.files import iter_rows


def source_profile(conn: Connection, dataset_id: int) -> tuple[str, dict | None]:
    """The dataset's profile name and, for a sales file, its confirmed import options."""
    row = conn.execute(
        text("SELECT source_profile, import_options FROM meta.datasets WHERE dataset_id = :ds"),
        {"ds": dataset_id},
    ).one()
    return row.source_profile, row.import_options


def delete_staging_rows(conn: Connection, dataset_id: int) -> None:
    for lf in profile_olist.FILES:
        conn.execute(
            text(f"DELETE FROM staging.{lf.staging_table} WHERE dataset_id = :ds"),
            {"ds": dataset_id},
        )
    conn.execute(text("DELETE FROM staging.sales_lines WHERE dataset_id = :ds"), {"ds": dataset_id})


def _copy_file(conn: Connection, dataset_id: int, lf, path: Path) -> int:
    rows = iter_rows(path, path.suffix.lstrip(".").lower())
    header = [(h or "").strip() for h in next(rows, None) or []]
    # Position of each profile column in this file (None when the file lacks it).
    positions = [header.index(c) if c in header else None for c in lf.columns]
    raw = conn.connection.driver_connection  # psycopg connection, same transaction
    columns = ", ".join(("dataset_id", "source_row", *lf.columns))
    count = 0
    with (
        raw.cursor() as cur,
        cur.copy(f"COPY staging.{lf.staging_table} ({columns}) FROM STDIN") as copy,
    ):
        for source_row, row in enumerate(rows, start=2):  # row 1 is the header
            if not any(v is not None for v in row):
                continue  # blank line
            values = [row[p] if p is not None and p < len(row) else None for p in positions]
            copy.write_row((dataset_id, source_row, *values))
            count += 1
    rows.close()
    return count


def analyze_tables(conn: Connection) -> None:
    """Refresh planner statistics on staging and core (see migration 0005).

    Without them the planner assumes 1-row tables and picks nested loops that are
    quadratic on real data. Rows inserted earlier in the same transaction are counted.
    """
    conn.execute(text("SELECT meta.analyze_ingestion_tables()"))


def load_staging(dataset_id: int) -> dict[str, int]:
    """Delete the dataset's staging rows, then COPY each file in. Returns rows read per file."""
    upload_dir = Path(get_settings().upload_dir)
    counts: dict[str, int] = {}
    with app_engine().begin() as conn:
        files = conn.execute(
            text(
                "SELECT file_id, logical_table, storage_path FROM meta.dataset_files "
                "WHERE dataset_id = :ds"
            ),
            {"ds": dataset_id},
        ).all()
        missing = [f.storage_path for f in files if not (upload_dir / f.storage_path).is_file()]
        if missing:
            raise DeterministicIngestionError(f"stored files are missing: {', '.join(missing)}")

        delete_staging_rows(conn, dataset_id)
        profile, options = source_profile(conn, dataset_id)
        for f in files:
            path = upload_dir / f.storage_path
            if profile == profile_sales.PROFILE_NAME:
                rows = load_sales.copy_lines(conn, dataset_id, path, options)
            else:
                lf = profile_olist.BY_LOGICAL_TABLE[f.logical_table]
                rows = _copy_file(conn, dataset_id, lf, path)
            counts[f.logical_table] = rows
            conn.execute(
                text("UPDATE meta.dataset_files SET rows_read = :n WHERE file_id = :id"),
                {"n": rows, "id": f.file_id},
            )
        analyze_tables(conn)
    return counts
