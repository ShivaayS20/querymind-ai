"""Let the ingestion pipeline refresh planner statistics on staging and core tables.

Freshly COPYed or inserted rows have no statistics, so the planner estimates 1 row per
table and picks nested loops; on the full Olist data one validation UPDATE ran for minutes
instead of under a second. ANALYZE needs the table owner (qm_owner) in PostgreSQL 16, and
app_rw deliberately is not the owner, so a SECURITY DEFINER function owned by qm_owner runs
ANALYZE on a fixed list of tables. It takes no arguments, so it cannot be pointed elsewhere.

Revision ID: 0005_analyze_function
Revises: 0004_staging_quarantine
Create Date: 2026-12-14
"""

from alembic import op

revision = "0005_analyze_function"
down_revision = "0004_staging_quarantine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION meta.analyze_ingestion_tables() RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            ANALYZE staging.olist_customers, staging.olist_orders, staging.olist_order_items,
                    staging.olist_payments, staging.olist_products,
                    staging.olist_category_translation,
                    core.customers, core.products, core.orders, core.order_items,
                    core.payments, core.refunds;
        END
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION meta.analyze_ingestion_tables() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION meta.analyze_ingestion_tables() TO app_rw")


def downgrade() -> None:
    op.execute("DROP FUNCTION meta.analyze_ingestion_tables()")
