"""Write one data quality issue (meta.data_quality_issues), for every ingestion profile."""

import json

from sqlalchemy import Connection, text


def record_issue(
    conn: Connection,
    dataset_id: int,
    table: str | None,
    check: str,
    severity: str,
    rows: int,
    action: str,
    column: str | None = None,
    amount=None,
    details: dict | None = None,
) -> None:
    """`table` is the logical file the issue belongs to, or None for the whole dataset."""
    conn.execute(
        text(
            "INSERT INTO meta.data_quality_issues (dataset_id, file_id, check_name, severity, "
            "column_name, affected_rows, amount, action_taken, details) "
            "VALUES (:ds, (SELECT file_id FROM meta.dataset_files WHERE dataset_id = :ds "
            "  AND logical_table = :lt), :check, :sev, :col, :n, :amount, :action, "
            "CAST(:details AS jsonb))"
        ),
        {
            "ds": dataset_id, "lt": table, "check": check, "sev": severity, "col": column,
            "n": rows, "amount": amount, "action": action,
            "details": json.dumps({**({"table": table} if table else {}), **(details or {})}),
        },
    )  # fmt: skip
