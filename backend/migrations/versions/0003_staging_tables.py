"""Staging tables for the olist_v1 profile: one per logical file, every column as text.

Rows are keyed by (dataset_id, source_row); the primary key also serves as the index on
dataset_id. Deleting a dataset cascades to its staging rows.

Revision ID: 0003_staging_tables
Revises: 0002_analytics_views
Create Date: 2026-12-13
"""

from alembic import op

revision = "0003_staging_tables"
down_revision = "0002_analytics_views"
branch_labels = None
depends_on = None

# Static copy of app/ingestion/profile_olist.py (a test checks they stay in sync).
TABLES = {
    "olist_customers": [
        "customer_id",
        "customer_unique_id",
        "customer_zip_code_prefix",
        "customer_city",
        "customer_state",
    ],
    "olist_orders": [
        "order_id",
        "customer_id",
        "order_status",
        "order_purchase_timestamp",
        "order_approved_at",
        "order_delivered_carrier_date",
        "order_delivered_customer_date",
        "order_estimated_delivery_date",
    ],
    "olist_order_items": [
        "order_id",
        "order_item_id",
        "product_id",
        "seller_id",
        "shipping_limit_date",
        "price",
        "freight_value",
    ],
    "olist_payments": [
        "order_id",
        "payment_sequential",
        "payment_type",
        "payment_installments",
        "payment_value",
    ],
    "olist_products": [
        "product_id",
        "product_category_name",
        "product_name_lenght",
        "product_description_lenght",
        "product_photos_qty",
        "product_weight_g",
        "product_length_cm",
        "product_height_cm",
        "product_width_cm",
    ],
    "olist_category_translation": [
        "product_category_name",
        "product_category_name_english",
    ],
}


def upgrade() -> None:
    for table, columns in TABLES.items():
        cols = ",\n    ".join(f"{c} text" for c in columns)
        op.execute(
            f"""
CREATE TABLE staging.{table} (
    dataset_id  bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    source_row  integer NOT NULL,
    {cols},
    PRIMARY KEY (dataset_id, source_row)
);
"""
        )
    # Default privileges from 0001 already grant DML to app_rw; nothing for analyst_ro.


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS staging.{table}")
