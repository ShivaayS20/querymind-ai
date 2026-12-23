-- States with the highest average order value among states with at least :min_orders
-- valid orders in the period.
WITH per_order AS (
  SELECT c.state, COALESCE(SUM(i.unit_price * i.quantity), 0) AS revenue
  FROM core.orders o
  JOIN core.customers c ON c.dataset_id = o.dataset_id AND c.customer_id = o.customer_id
  LEFT JOIN core.order_items i ON i.dataset_id = o.dataset_id AND i.order_id = o.order_id
  WHERE o.is_valid
    AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
  GROUP BY o.order_id, c.state
)
SELECT state, AVG(revenue) AS aov
FROM per_order
GROUP BY state
HAVING COUNT(*) >= :min_orders
ORDER BY aov DESC
LIMIT 5
