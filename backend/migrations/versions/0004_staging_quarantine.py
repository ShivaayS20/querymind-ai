"""Add quarantine_reason to every staging table (spec 6.4).

The validate stage marks rows it drops or quarantines; load_core loads only rows where
quarantine_reason IS NULL.

Revision ID: 0004_staging_quarantine
Revises: 0003_staging_tables
Create Date: 2026-12-13
"""

from alembic import op

revision = "0004_staging_quarantine"
down_revision = "0003_staging_tables"
branch_labels = None
depends_on = None

TABLES = (
    "olist_customers",
    "olist_orders",
    "olist_order_items",
    "olist_payments",
    "olist_products",
    "olist_category_translation",
)


def upgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE staging.{table} ADD COLUMN quarantine_reason text")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE staging.{table} DROP COLUMN quarantine_reason")
