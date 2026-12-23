"""Index for the analytics views' first-order lookup.

Both order_facts and order_line_facts find each customer's first valid order with
DISTINCT ON (dataset_id, customer_id) ... ORDER BY ordered_at, order_id over the valid
orders. Without an index in that exact order, every metric query sorted all of a
dataset's orders by text keys first. This partial index matches the sort and the
is_valid filter, so the planner reads it in order instead.

Revision ID: 0006_first_order_index
Revises: 0005_analyze_function
Create Date: 2026-12-15
"""

from alembic import op

revision = "0006_first_order_index"
down_revision = "0005_analyze_function"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_orders_first_order "
        "ON core.orders (dataset_id, customer_id, ordered_at, order_id) WHERE is_valid"
    )
    # Existing datasets get statistics for the new index now; new loads already
    # run meta.analyze_ingestion_tables().
    op.execute("ANALYZE core.orders")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS core.ix_orders_first_order")
