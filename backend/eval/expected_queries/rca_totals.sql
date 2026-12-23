-- Current and baseline revenue, the change, and the valid order counts of both periods.
WITH orders AS (
  SELECT o.order_id,
         o.ordered_at::date BETWEEN CAST(:cur_start AS date) AND CAST(:cur_end AS date) AS cur,
         o.ordered_at::date BETWEEN CAST(:base_start AS date) AND CAST(:base_end AS date) AS base
  FROM core.orders o
  WHERE o.is_valid
), rev AS (
  SELECT o.order_id, o.cur, o.base, COALESCE(SUM(i.unit_price * i.quantity), 0) AS revenue
  FROM orders o
  LEFT JOIN core.order_items i ON i.order_id = o.order_id
  WHERE o.cur OR o.base
  GROUP BY o.order_id, o.cur, o.base
)
SELECT SUM(revenue) FILTER (WHERE cur) AS current_revenue,
       SUM(revenue) FILTER (WHERE base) AS baseline_revenue,
       SUM(revenue) FILTER (WHERE cur) - SUM(revenue) FILTER (WHERE base) AS change,
       COUNT(*) FILTER (WHERE cur) AS current_orders,
       COUNT(*) FILTER (WHERE base) AS baseline_orders
FROM rev
