"""Stage 3 — load_core: staging → core in ONE transaction with app.dataset_id bound.

Inside that single transaction:
  1. delete the dataset's core rows (children first);
  2. insert customers (deduplicated by customer_unique_id; city/state from the most recent
     valid order), products, orders, items and payments from non-quarantined staging rows;
  3. reconcile payments and write the summary issues;
     (a sales_v1 dataset uses app/ingestion/load_sales.py for 2 and has no payments);
  4. set coverage, complete months, capabilities, file row counts and status = ready;
  5. mark the job succeeded.
A crash anywhere before the commit leaves core, the dataset and the job unchanged.
"""

import json

from sqlalchemy import Connection, text

from app.config import get_settings
from app.db import app_engine, dataset_transaction
from app.ingestion import load_sales, profile_olist, profile_sales
from app.ingestion.completeness import complete_months
from app.ingestion.reconciliation import reconcile
from app.ingestion.staging import analyze_tables

# olist_v1 has no refunds, discounts or tax data (spec 6.1).
OLIST_CAPABILITIES = {"refunds": "unknown", "discounts": "unknown", "tax": "unknown"}

DELETE_ORDER = ("refunds", "payments", "order_items", "orders", "products", "customers")


def _ts(column: str) -> str:
    """A timestamp cast that yields NULL instead of failing (optional columns)."""
    return f"CASE WHEN pg_input_is_valid({column}, 'timestamp') THEN {column}::timestamp END"


INSERT_CUSTOMERS = """
INSERT INTO core.customers (dataset_id, customer_id, zip_prefix, city, state)
SELECT DISTINCT ON (c.customer_unique_id)
       :ds, c.customer_unique_id, c.customer_zip_code_prefix, c.customer_city,
       CASE WHEN upper(trim(c.customer_state)) IN (SELECT state_code FROM core.geo_regions)
            THEN upper(trim(c.customer_state)) END
FROM staging.olist_customers c
LEFT JOIN staging.olist_orders o
       ON o.dataset_id = :ds AND o.quarantine_reason IS NULL AND o.customer_id = c.customer_id
WHERE c.dataset_id = :ds AND c.quarantine_reason IS NULL
ORDER BY c.customer_unique_id,
         o.order_purchase_timestamp::timestamp DESC NULLS LAST,
         c.source_row DESC
"""

INSERT_PRODUCTS = """
INSERT INTO core.products (dataset_id, product_id, category, category_source)
SELECT :ds, p.product_id,
       COALESCE(t.product_category_name_english, p.product_category_name, 'unknown'),
       CASE WHEN p.product_category_name IS NULL THEN 'missing'
            WHEN t.product_category_name_english IS NOT NULL THEN 'translated'
            ELSE 'untranslated' END
FROM staging.olist_products p
LEFT JOIN staging.olist_category_translation t
       ON t.dataset_id = :ds AND t.quarantine_reason IS NULL
      AND t.product_category_name = p.product_category_name
WHERE p.dataset_id = :ds AND p.quarantine_reason IS NULL
"""

INSERT_ORDERS = f"""
INSERT INTO core.orders (dataset_id, order_id, customer_id, source_customer_ref, status,
                         ordered_at, approved_at, shipped_at, delivered_at,
                         estimated_delivery_date)
SELECT :ds, o.order_id, c.customer_unique_id, o.customer_id, lower(trim(o.order_status)),
       o.order_purchase_timestamp::timestamp,
       {_ts("o.order_approved_at")},
       {_ts("o.order_delivered_carrier_date")},
       {_ts("o.order_delivered_customer_date")},
       ({_ts("o.order_estimated_delivery_date")})::date
FROM staging.olist_orders o
JOIN staging.olist_customers c
  ON c.dataset_id = :ds AND c.quarantine_reason IS NULL AND c.customer_id = o.customer_id
WHERE o.dataset_id = :ds AND o.quarantine_reason IS NULL
"""

INSERT_ITEMS = """
INSERT INTO core.order_items (dataset_id, order_id, line_number, product_id, seller_id,
                              quantity, unit_price, discount_amount, shipping_amount,
                              tax_amount)
SELECT :ds, i.order_id, i.order_item_id::integer, i.product_id, i.seller_id,
       1, i.price::numeric(12,2), NULL, i.freight_value::numeric(12,2), NULL
FROM staging.olist_order_items i
WHERE i.dataset_id = :ds AND i.quarantine_reason IS NULL
"""

INSERT_PAYMENTS = """
INSERT INTO core.payments (dataset_id, order_id, payment_seq, payment_type, installments,
                           amount)
SELECT :ds, p.order_id, p.payment_sequential::integer, p.payment_type,
       p.payment_installments::integer, p.payment_value::numeric(12,2)
FROM staging.olist_payments p
WHERE p.dataset_id = :ds AND p.quarantine_reason IS NULL
"""

MONTHLY_VALID_ORDERS = """
SELECT m::date AS month, COUNT(o.order_id) AS orders
FROM generate_series(date_trunc('month', CAST(:start AS timestamp)),
                     date_trunc('month', CAST(:end AS timestamp)), interval '1 month') AS m
LEFT JOIN core.orders o
       ON o.is_valid AND date_trunc('month', o.ordered_at) = m
GROUP BY m ORDER BY m
"""


def delete_core_rows(conn: Connection) -> None:
    """Delete the bound dataset's core rows (RLS limits every statement to it)."""
    for table in DELETE_ORDER:
        conn.execute(text(f"DELETE FROM core.{table}"))


def _insert_core(conn: Connection, dataset_id: int) -> None:
    for sql in (INSERT_CUSTOMERS, INSERT_PRODUCTS, INSERT_ORDERS, INSERT_ITEMS, INSERT_PAYMENTS):
        conn.execute(text(sql), {"ds": dataset_id})


def _update_file_counts(conn: Connection, dataset_id: int) -> None:
    for lf in profile_olist.FILES:
        conn.execute(
            text(
                "UPDATE meta.dataset_files f SET "
                f"rows_rejected = (SELECT count(*) FROM staging.{lf.staging_table} s "
                "  WHERE s.dataset_id = :ds AND s.quarantine_reason IS NOT NULL), "
                f"rows_loaded = (SELECT count(*) FROM staging.{lf.staging_table} s "
                "  WHERE s.dataset_id = :ds AND s.quarantine_reason IS NULL) "
                "WHERE f.dataset_id = :ds AND f.logical_table = :lt"
            ),
            {"ds": dataset_id, "lt": lf.logical_table},
        )


def _coverage(conn: Connection, dataset_id: int, capabilities: dict[str, str]) -> None:
    settings = get_settings()
    start, end = conn.execute(
        text("SELECT min(ordered_at)::date, max(ordered_at)::date FROM core.orders")
    ).one()
    monthly = [
        (r.month, r.orders)
        for r in conn.execute(text(MONTHLY_VALID_ORDERS), {"start": start, "end": end})
    ]
    months = complete_months(monthly, end, settings.complete_month_min_ratio)
    conn.execute(
        text(
            "UPDATE meta.datasets SET coverage_start = :start, coverage_end = :end, "
            "complete_months = CAST(:months AS date[]), capabilities = CAST(:caps AS jsonb) "
            "WHERE dataset_id = :ds"
        ),
        {
            "start": start,
            "end": end,
            "months": [m.isoformat() for m in months],
            "caps": json.dumps(capabilities),
            "ds": dataset_id,
        },
    )


def _finish(conn: Connection, dataset_id: int, job_id: int, attempt: int) -> None:
    conn.execute(
        text(
            "UPDATE meta.datasets SET status = 'ready', ready_at = now(), error_message = NULL "
            "WHERE dataset_id = :ds"
        ),
        {"ds": dataset_id},
    )
    owned = conn.execute(
        text(
            "UPDATE meta.ingestion_jobs SET status = 'succeeded', finished_at = now(), "
            "updated_at = now(), error_message = NULL "
            "WHERE job_id = :id AND status = 'running' AND attempt = :attempt"
        ),
        {"id": job_id, "attempt": attempt},
    ).rowcount
    if owned != 1:
        # Another attempt took over (stale recovery): roll everything back.
        raise RuntimeError(f"job {job_id} attempt {attempt} is no longer running")


def load_core(dataset_id: int, job_id: int, attempt: int) -> None:
    settings = get_settings()
    with dataset_transaction(app_engine(), dataset_id) as conn:
        delete_core_rows(conn)
        conn.execute(
            text(
                "DELETE FROM meta.data_quality_issues WHERE dataset_id = :ds "
                "AND check_name IN ('reconciliation', 'reconciliation_dataset')"
            ),
            {"ds": dataset_id},
        )
        profile, options = conn.execute(
            text("SELECT source_profile, import_options FROM meta.datasets WHERE dataset_id = :ds"),
            {"ds": dataset_id},
        ).one()
        if profile == profile_sales.PROFILE_NAME:
            load_sales.insert_core(conn, dataset_id)
            analyze_tables(conn)
            _coverage(conn, dataset_id, load_sales.capabilities(options))
            load_sales.update_file_counts(conn, dataset_id)
        else:
            _insert_core(conn, dataset_id)
            analyze_tables(conn)
            reconcile(
                conn,
                dataset_id,
                settings.reconciliation_tolerance,
                settings.reconciliation_max_mismatch_order_rate,
                settings.reconciliation_max_mismatch_amount_rate,
            )
            _coverage(conn, dataset_id, OLIST_CAPABILITIES)
            _update_file_counts(conn, dataset_id)
        _finish(conn, dataset_id, job_id, attempt)
