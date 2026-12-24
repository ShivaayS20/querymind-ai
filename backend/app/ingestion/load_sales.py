"""The three ingestion stages for a `sales_v1` file (spec 6.5).

  copy_lines      parse the file with the confirmed mapping and COPY it into staging;
  validate_lines  apply the row limits and record what was dropped, defaulted or changed;
  insert_core     staging -> core, inside load_core's single transaction.

Rows are parsed by profile_sales.read_lines, the same code the preview uses.
"""

import json
from pathlib import Path

from sqlalchemy import Connection, text

from app.config import get_settings
from app.ingestion.errors import DeterministicIngestionError
from app.ingestion.profile_sales import (
    TEXT_SEGMENTS,
    ImportOptions,
    SalesFileError,
    blocking_problem,
    read_lines,
)

LOGICAL_TABLE = "sales"

COLUMNS = (
    "order_ref", "ordered_at", "customer_key", "product", "category", "region", "state",
    "quantity", "unit_price", "line_amount", "discount", "refund", "shipping", "cancelled",
    "notes",
)  # fmt: skip

# Rows that are not loaded: problem -> (severity, action, field).
PROBLEM_ISSUES = {
    "exact_duplicate": ("info", "dropped", None),
    "summary_row": ("info", "dropped", None),
    "missing_date": ("warning", "quarantined", "order_date"),
    "invalid_date": ("warning", "quarantined", "order_date"),
    "missing_amount": ("warning", "quarantined", None),
    "invalid_amount": ("warning", "quarantined", None),
    "invalid_quantity": ("warning", "quarantined", "quantity"),
    "return_row": ("warning", "quarantined", None),
}
# Rows that are loaded with a change: note -> (severity, field).
NOTE_ISSUES = {
    "quantity_assumed": ("info", "quantity"),
    "fractional_quantity": ("info", "quantity"),
    "missing_order_id": ("info", "order_id"),
    "missing_customer": ("warning", "customer"),
    "missing_category": ("warning", "category"),
    "missing_region": ("warning", "region"),
    "missing_state": ("warning", "state"),
    "unreadable_discount": ("warning", "discount"),
    "unreadable_refund": ("warning", "refund"),
    "unreadable_shipping": ("warning", "shipping"),
}

# One order = one bill number on one day. Shops often restart their bill numbers, and
# merging bills from different days would move revenue between periods. Rows without a bill
# number are one order each. A line cancelled inside an order that still has other lines is
# left out; an order is cancelled when all its lines are.
# A line without a category takes the product's category when the file gives that product only
# one; a product with several categories is kept as one product per category.
LINES = """
WITH refs AS (
    SELECT order_ref, count(DISTINCT ordered_at::date) AS days
    FROM staging.sales_lines
    WHERE dataset_id = :ds AND quarantine_reason IS NULL AND order_ref IS NOT NULL
    GROUP BY order_ref
),
keyed AS (
    SELECT s.*,
           CASE WHEN s.order_ref IS NULL THEN 'row ' || s.source_row
                WHEN r.days > 1 THEN s.order_ref || ' (' || s.ordered_at::date || ')'
                ELSE s.order_ref END AS order_id
    FROM staging.sales_lines s
    LEFT JOIN refs r ON r.order_ref = s.order_ref
    WHERE s.dataset_id = :ds AND s.quarantine_reason IS NULL
),
flagged AS (
    SELECT k.*, bool_and(k.cancelled) OVER (PARTITION BY k.order_id) AS order_cancelled
    FROM keyed k
),
product_groups AS (
    SELECT product, count(DISTINCT category) AS categories, min(category) AS only_category
    FROM flagged WHERE product IS NOT NULL GROUP BY product
),
lines AS (
    SELECT f.*,
           COALESCE(f.category, CASE WHEN g.categories = 1 THEN g.only_category END, 'unknown')
               AS category_name,
           CASE WHEN f.product IS NULL
                     THEN COALESCE(f.category, 'unknown') || ' (no product name)'
                WHEN g.categories > 1
                     THEN f.product || ' (' || COALESCE(f.category, 'unknown') || ')'
                ELSE f.product END AS product_id,
           COALESCE(first_value(f.customer_key) OVER w, 'order ' || f.order_id) AS customer_id
    FROM flagged f
    LEFT JOIN product_groups g ON g.product = f.product
    WHERE f.order_cancelled OR NOT f.cancelled
    WINDOW w AS (PARTITION BY f.order_id ORDER BY (f.customer_key IS NULL), f.source_row
                 ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
)
"""

INSERTS = (
    """
INSERT INTO core.customers (dataset_id, customer_id)
SELECT DISTINCT CAST(:ds AS bigint), customer_id FROM lines
""",
    """
INSERT INTO core.products (dataset_id, product_id, category, category_source)
SELECT :ds, product_id, min(category_name),
       CASE WHEN min(category_name) = 'unknown' THEN 'missing' ELSE 'file' END
FROM lines GROUP BY product_id
""",
    """
INSERT INTO core.orders (dataset_id, order_id, customer_id, status, ordered_at, region, state)
SELECT :ds, order_id, min(customer_id),
       CASE WHEN bool_and(order_cancelled) THEN 'canceled' ELSE 'delivered' END,
       min(ordered_at),
       (array_agg(region ORDER BY source_row) FILTER (WHERE region IS NOT NULL))[1],
       (array_agg(state ORDER BY source_row) FILTER (WHERE state IS NOT NULL))[1]
FROM lines GROUP BY order_id
""",
    """
INSERT INTO core.order_items (dataset_id, order_id, line_number, product_id, quantity,
                              unit_price, line_amount, discount_amount, shipping_amount)
SELECT :ds, order_id, row_number() OVER (PARTITION BY order_id ORDER BY source_row),
       product_id, quantity, unit_price, line_amount, discount, COALESCE(shipping, 0)
FROM lines
""",
    """
INSERT INTO core.refunds (dataset_id, refund_id, order_id, refunded_at, amount)
SELECT :ds, 'row ' || source_row, order_id, ordered_at, refund
FROM lines WHERE refund > 0
""",
)


def copy_lines(conn: Connection, dataset_id: int, path: Path, options: dict) -> int:
    """Parse the file and COPY every row, with the reason when it will not be loaded."""
    raw = conn.connection.driver_connection  # psycopg connection, same transaction
    names = ", ".join(("dataset_id", "source_row", *COLUMNS, "quarantine_reason"))
    kind = path.suffix.lstrip(".").lower()
    count = 0
    try:
        with (
            raw.cursor() as cur,
            cur.copy(f"COPY staging.sales_lines ({names}) FROM STDIN") as copy,
        ):
            parsed = ImportOptions.model_validate(options)
            for line in read_lines(path, kind, parsed, str(dataset_id)):
                values = [getattr(line, c) for c in COLUMNS]
                copy.write_row((dataset_id, line.source_row, *values, line.problem))
                count += 1
    except SalesFileError as exc:
        raise DeterministicIngestionError(str(exc)) from exc
    return count


def _issue(
    conn: Connection, dataset_id: int, check: str, severity: str, rows: int, action: str,
    column: str | None = None, amount=None, details: dict | None = None,
) -> int:  # fmt: skip
    if not rows:
        return 0
    conn.execute(
        text(
            "INSERT INTO meta.data_quality_issues (dataset_id, file_id, check_name, severity, "
            "column_name, affected_rows, amount, action_taken, details) "
            "VALUES (:ds, (SELECT file_id FROM meta.dataset_files WHERE dataset_id = :ds "
            "  AND logical_table = :lt), :check, :sev, :col, :n, :amount, :action, "
            "CAST(:details AS jsonb))"
        ),
        {
            "ds": dataset_id, "lt": LOGICAL_TABLE, "check": check, "sev": severity,
            "col": column, "n": rows, "amount": amount, "action": action,
            "details": json.dumps({"table": LOGICAL_TABLE, **(details or {})}),
        },
    )  # fmt: skip
    return 1


def validate_lines(conn: Connection, dataset_id: int) -> int:
    """Check the row limits, then record the quality issues. Returns the issue rows written."""
    ds = {"ds": dataset_id}
    conn.execute(text("DELETE FROM meta.data_quality_issues WHERE dataset_id = :ds"), ds)
    options = ImportOptions.model_validate(
        conn.execute(
            text("SELECT import_options FROM meta.datasets WHERE dataset_id = :ds"), ds
        ).scalar_one()
    )
    amount_column = options.columns.get("line_total") or options.columns.get("unit_price")
    problems = dict(
        conn.execute(
            text(
                "SELECT quarantine_reason, count(*) FROM staging.sales_lines "
                "WHERE dataset_id = :ds AND quarantine_reason IS NOT NULL GROUP BY 1"
            ),
            ds,
        ).all()
    )
    distinct = ", ".join(f"count(DISTINCT {s}) AS {s}" for s in TEXT_SEGMENTS)
    totals = conn.execute(
        text(
            f"SELECT count(*) AS rows, count(*) FILTER (WHERE NOT cancelled) AS usable, {distinct} "
            "FROM staging.sales_lines WHERE dataset_id = :ds AND quarantine_reason IS NULL"
        ),
        ds,
    ).one()
    problem = blocking_problem(
        totals.rows + sum(problems.values()),
        problems,
        totals.usable,
        {s: getattr(totals, s) for s in TEXT_SEGMENTS},
        get_settings().sales_max_bad_row_rate,
    )
    if problem:
        raise DeterministicIngestionError(problem)

    written = 0
    for reason, (severity, action, name) in PROBLEM_ISSUES.items():
        column = options.columns.get(name) if name else None
        if reason.endswith("_amount") or reason == "return_row":
            column = amount_column
        written += _issue(
            conn, dataset_id, reason, severity, problems.get(reason, 0), action, column
        )
    notes = dict(
        conn.execute(
            text(
                "SELECT note, count(*) FROM staging.sales_lines, unnest(notes) AS note "
                "WHERE dataset_id = :ds AND quarantine_reason IS NULL GROUP BY 1"
            ),
            ds,
        ).all()
    )
    for note, (severity, name) in NOTE_ISSUES.items():
        written += _issue(
            conn, dataset_id, note, severity, notes.get(note, 0), "defaulted",
            options.columns.get(name),
        )  # fmt: skip

    grouped = conn.execute(
        text(
            LINES + "SELECT "
            "(SELECT count(*) FROM flagged WHERE cancelled AND NOT order_cancelled) AS lines, "
            "(SELECT sum(line_amount) FROM flagged WHERE cancelled AND NOT order_cancelled) "
            "  AS lines_amount, "
            "(SELECT count(*) FROM refs WHERE days > 1) AS reused, "
            "(SELECT count(*) FROM lines WHERE category IS NULL AND category_name <> 'unknown') "
            "  AS filled, "
            "(SELECT count(*) FROM (SELECT 1 FROM lines GROUP BY order_id "
            "  HAVING count(DISTINCT region) > 1 OR count(DISTINCT state) > 1) c) AS places"
        ),
        ds,
    ).one()
    written += _issue(
        conn, dataset_id, "cancelled_line", "info", grouped.lines, "dropped",
        options.columns.get("status"), grouped.lines_amount,
    )  # fmt: skip
    written += _issue(
        conn, dataset_id, "category_from_product", "info", grouped.filled, "defaulted",
        options.columns.get("category"),
        details={"rule": "the one category the file gives this product"},
    )  # fmt: skip
    written += _issue(
        conn, dataset_id, "order_number_reused", "info", grouped.reused, "kept",
        options.columns.get("order_id"),
        details={"rule": "one order per bill number and day"},
    )  # fmt: skip
    written += _issue(
        conn, dataset_id, "order_in_several_places", "warning", grouped.places, "defaulted",
        options.columns.get("region") or options.columns.get("state"),
        details={"rule": "the place on the order's first row"},
    )  # fmt: skip
    return written


def insert_core(conn: Connection, dataset_id: int) -> None:
    for sql in INSERTS:
        # The CTEs go between INSERT INTO ... (...) and SELECT.
        head, select = sql.split("\nSELECT ", 1)
        conn.execute(text(f"{head}\n{LINES}SELECT {select}"), {"ds": dataset_id})


def capabilities(options: dict) -> dict[str, str]:
    """What the file records. Metrics that need something else answer "not available"."""
    columns = ImportOptions.model_validate(options).columns

    def has(*names: str) -> str:
        return "present" if any(n in columns for n in names) else "unknown"

    return {
        "refunds": has("refund"),
        "discounts": has("discount"),
        "tax": "unknown",
        "shipping": has("shipping"),
        "cancellations": has("status"),
        "customers": has("customer"),
        "categories": has("category"),
        "regions": has("region"),
        "states": has("state"),
        "payments": "unknown",
    }


def update_file_counts(conn: Connection, dataset_id: int) -> None:
    conn.execute(
        text(
            "UPDATE meta.dataset_files f SET rows_rejected = s.rejected, rows_loaded = s.loaded "
            "FROM (SELECT count(*) FILTER (WHERE quarantine_reason IS NOT NULL) AS rejected, "
            "      count(*) FILTER (WHERE quarantine_reason IS NULL) AS loaded "
            "      FROM staging.sales_lines WHERE dataset_id = :ds) s "
            "WHERE f.dataset_id = :ds AND f.logical_table = :lt"
        ),
        {"ds": dataset_id, "lt": LOGICAL_TABLE},
    )
