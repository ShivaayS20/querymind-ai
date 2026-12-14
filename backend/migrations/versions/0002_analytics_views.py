"""Analytics views: the semantic layer (spec 5.4).

The views are owned by qm_owner and use owner rights (no security_invoker), so analyst_ro
needs SELECT on the views only. Every core table has FORCE ROW LEVEL SECURITY, so the RLS
policies still filter the rows read through a view by the *calling session's*
app.dataset_id.

Capabilities are read from meta.datasets inside the views, so `net_revenue` and `revenue`
are resolved here and ad-hoc SQL cannot mislabel item revenue as net revenue:
  - discounts: NULL when the capability is not 'present'/'none' (unknown); 0 when 'none';
  - refunds:   NULL when unknown; 0 when 'none'; refunds of the order when 'present'
               (attributed to the original order, hence to the order's month);
  - net_revenue = item_revenue - discounts - refunds, only when both are known;
  - revenue     = net_revenue when available, otherwise item_revenue.

Revision ID: 0002_analytics_views
Revises: 0001_foundation
Create Date: 2026-12-13
"""

from alembic import op

revision = "0002_analytics_views"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None

# Shared CTEs: dataset capabilities and each customer's first *valid* order
# (earliest ordered_at, ties broken by order_id).
_CAPS_AND_FIRST_ORDERS = """
caps AS (
    SELECT d.dataset_id,
           COALESCE(d.capabilities ->> 'discounts', 'unknown') AS discounts_cap,
           COALESCE(d.capabilities ->> 'refunds', 'unknown')   AS refunds_cap
    FROM meta.datasets d
),
first_orders AS (
    SELECT DISTINCT ON (o.dataset_id, o.customer_id) o.dataset_id, o.order_id
    FROM core.orders o
    WHERE o.is_valid
    ORDER BY o.dataset_id, o.customer_id, o.ordered_at, o.order_id
)"""

ORDER_FACTS = f"""
CREATE VIEW analytics.order_facts AS
WITH {_CAPS_AND_FIRST_ORDERS},
items AS (
    SELECT i.dataset_id, i.order_id,
           SUM(i.unit_price * i.quantity)        AS item_revenue,
           SUM(COALESCE(i.discount_amount, 0))   AS known_discounts,
           SUM(i.shipping_amount)                AS shipping,
           SUM(i.quantity)                       AS units
    FROM core.order_items i
    GROUP BY i.dataset_id, i.order_id
),
refund_totals AS (
    SELECT r.dataset_id, r.order_id, SUM(r.amount) AS refunds
    FROM core.refunds r
    GROUP BY r.dataset_id, r.order_id
),
base AS (
    SELECT o.dataset_id,
           o.order_id,
           o.customer_id,
           o.status,
           o.is_valid,
           o.ordered_at,
           o.ordered_at::date                              AS order_date,
           date_trunc('month', o.ordered_at)::date         AS order_month,
           c.state::text                                   AS state,
           g.region_code                                   AS region,
           (fo.order_id IS NOT NULL)                       AS is_first_order,
           COALESCE(it.item_revenue, 0)::numeric(14,2)     AS item_revenue,
           CASE caps.discounts_cap
               WHEN 'present' THEN COALESCE(it.known_discounts, 0)
               WHEN 'none'    THEN 0
           END::numeric(14,2)                              AS discounts,
           CASE caps.refunds_cap
               WHEN 'present' THEN COALESCE(rt.refunds, 0)
               WHEN 'none'    THEN 0
           END::numeric(14,2)                              AS refunds,
           COALESCE(it.shipping, 0)::numeric(14,2)         AS shipping,
           COALESCE(it.units, 0)::integer                  AS units
    FROM core.orders o
    JOIN caps ON caps.dataset_id = o.dataset_id
    JOIN core.customers c
         ON c.dataset_id = o.dataset_id AND c.customer_id = o.customer_id
    LEFT JOIN core.geo_regions g ON g.state_code = c.state
    LEFT JOIN first_orders fo
         ON fo.dataset_id = o.dataset_id AND fo.order_id = o.order_id
    LEFT JOIN items it ON it.dataset_id = o.dataset_id AND it.order_id = o.order_id
    LEFT JOIN refund_totals rt ON rt.dataset_id = o.dataset_id AND rt.order_id = o.order_id
)
SELECT dataset_id, order_id, customer_id, status, is_valid, ordered_at, order_date,
       order_month, state, region, is_first_order, item_revenue, discounts, refunds,
       (item_revenue - discounts - refunds)::numeric(14,2)                    AS net_revenue,
       COALESCE(item_revenue - discounts - refunds, item_revenue)::numeric(14,2) AS revenue,
       shipping, units
FROM base;
"""

ORDER_LINE_FACTS = f"""
CREATE VIEW analytics.order_line_facts AS
WITH {_CAPS_AND_FIRST_ORDERS}
SELECT i.dataset_id,
       i.order_id,
       i.line_number,
       o.customer_id,
       i.product_id,
       o.status,
       o.is_valid,
       o.ordered_at,
       o.ordered_at::date                          AS order_date,
       date_trunc('month', o.ordered_at)::date     AS order_month,
       p.category,
       c.state::text                               AS state,
       g.region_code                               AS region,
       (fo.order_id IS NOT NULL)                   AS is_first_order,
       (i.unit_price * i.quantity)::numeric(14,2)  AS line_item_revenue,
       CASE caps.discounts_cap
           WHEN 'present' THEN COALESCE(i.discount_amount, 0)
           WHEN 'none'    THEN 0
       END::numeric(14,2)                          AS line_discount,
       i.shipping_amount::numeric(14,2)            AS line_shipping,
       i.quantity
FROM core.order_items i
JOIN core.orders o ON o.dataset_id = i.dataset_id AND o.order_id = i.order_id
JOIN caps ON caps.dataset_id = i.dataset_id
JOIN core.products p ON p.dataset_id = i.dataset_id AND p.product_id = i.product_id
JOIN core.customers c ON c.dataset_id = o.dataset_id AND c.customer_id = o.customer_id
LEFT JOIN core.geo_regions g ON g.state_code = c.state
LEFT JOIN first_orders fo ON fo.dataset_id = o.dataset_id AND fo.order_id = o.order_id;
"""

PAYMENT_FACTS = """
CREATE VIEW analytics.payment_facts AS
SELECT pm.dataset_id,
       pm.order_id,
       date_trunc('month', o.ordered_at)::date AS order_month,
       o.is_valid,
       pm.payment_type,
       pm.installments,
       pm.amount
FROM core.payments pm
JOIN core.orders o ON o.dataset_id = pm.dataset_id AND o.order_id = pm.order_id;
"""

VIEWS = ("order_facts", "order_line_facts", "payment_facts")


def upgrade() -> None:
    op.execute(ORDER_FACTS)
    op.execute(ORDER_LINE_FACTS)
    op.execute(PAYMENT_FACTS)
    # Default privileges already cover new analytics views; grant explicitly as well.
    for view in VIEWS:
        op.execute(f"GRANT SELECT ON analytics.{view} TO analyst_ro")


def downgrade() -> None:
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS analytics.{view}")
