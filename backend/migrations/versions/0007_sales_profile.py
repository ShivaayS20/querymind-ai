"""Support for `sales_v1`: one sales file of any layout, with mapped columns (spec 6.5).

- meta.datasets: the new profile name, and `import_options` (the confirmed column mapping).
- staging.sales_lines: one parsed row per source row.
- core.orders.region / state: place names from the file. Olist keeps using the customer's
  state and core.geo_regions, so both columns stay NULL there.
- core.order_items.line_amount: the exact line total when the file gives one. NULL means
  unit_price x quantity, as before.
- The two sales views read the new columns; their names and column types do not change.

Revision ID: 0007_sales_profile
Revises: 0006_first_order_index
Create Date: 2026-12-24
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "0007_sales_profile"
down_revision = "0006_first_order_index"
branch_labels = None
depends_on = None

OLIST_TABLES = """
            ANALYZE staging.olist_customers, staging.olist_orders, staging.olist_order_items,
                    staging.olist_payments, staging.olist_products,
                    staging.olist_category_translation,{extra}
                    core.customers, core.products, core.orders, core.order_items,
                    core.payments, core.refunds;"""


def _original_views() -> tuple[str, str]:
    """The view definitions from migration 0002 (an applied migration never changes)."""
    path = Path(__file__).with_name("0002_analytics_views.py")
    spec = importlib.util.spec_from_file_location("migration_0002", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(
        sql.replace("CREATE VIEW", "CREATE OR REPLACE VIEW")
        for sql in (module.ORDER_FACTS, module.ORDER_LINE_FACTS)
    )


def _replace(sql: str, old: str, new: str) -> str:
    if sql.count(old) != 1:
        raise RuntimeError(f"expected exactly one {old!r} in the view definition")
    return sql.replace(old, new)


def _new_views() -> tuple[str, str]:
    orders, lines = _original_views()
    amount = "COALESCE(i.line_amount, i.unit_price * i.quantity)"
    orders = _replace(orders, "SUM(i.unit_price * i.quantity)", f"SUM({amount})")
    lines = _replace(lines, "(i.unit_price * i.quantity)", f"({amount})")
    views = []
    for sql in (orders, lines):
        sql = _replace(sql, "c.state::text ", "COALESCE(o.state, c.state::text) ")
        sql = _replace(sql, "g.region_code ", "COALESCE(o.region, g.region_code) ")
        views.append(sql)
    return tuple(views)


def _analyze_function(extra: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION meta.analyze_ingestion_tables() RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN{OLIST_TABLES.format(extra=extra)}
        END
        $$"""


def upgrade() -> None:
    op.execute("ALTER TABLE meta.datasets DROP CONSTRAINT datasets_source_profile_check")
    op.execute(
        "ALTER TABLE meta.datasets ADD CONSTRAINT datasets_source_profile_check "
        "CHECK (source_profile IN ('olist_v1', 'sales_v1'))"
    )
    op.execute("ALTER TABLE meta.datasets ADD COLUMN import_options jsonb")
    op.execute(
        """
        CREATE TABLE staging.sales_lines (
            dataset_id         bigint NOT NULL
                               REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
            source_row         integer NOT NULL,
            order_ref          text,
            ordered_at         timestamp,
            customer_key       text,
            product            text,
            category           text,
            region             text,
            state              text,
            quantity           integer,
            unit_price         numeric(12,2),
            line_amount        numeric(12,2),
            discount           numeric(12,2),
            refund             numeric(12,2),
            shipping           numeric(12,2),
            cancelled          boolean NOT NULL DEFAULT false,
            notes              text[] NOT NULL DEFAULT '{}',
            quarantine_reason  text,
            PRIMARY KEY (dataset_id, source_row)
        )
        """
    )
    op.execute("ALTER TABLE core.orders ADD COLUMN region text, ADD COLUMN state text")
    op.execute(
        "ALTER TABLE core.order_items ADD COLUMN line_amount numeric(12,2) CHECK (line_amount >= 0)"
    )
    for view in _new_views():
        op.execute(view)
    op.execute(_analyze_function(" staging.sales_lines,"))


def downgrade() -> None:
    # The older schema cannot hold these datasets.
    op.execute("DELETE FROM meta.datasets WHERE source_profile = 'sales_v1'")
    op.execute(_analyze_function(""))
    for view in _original_views():
        op.execute(view)
    op.execute("ALTER TABLE core.order_items DROP COLUMN line_amount")
    op.execute("ALTER TABLE core.orders DROP COLUMN region, DROP COLUMN state")
    op.execute("DROP TABLE staging.sales_lines")
    op.execute("ALTER TABLE meta.datasets DROP COLUMN import_options")
    op.execute("ALTER TABLE meta.datasets DROP CONSTRAINT datasets_source_profile_check")
    op.execute(
        "ALTER TABLE meta.datasets ADD CONSTRAINT datasets_source_profile_check "
        "CHECK (source_profile IN ('olist_v1'))"
    )
