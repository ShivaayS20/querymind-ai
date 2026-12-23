WITH ranked AS (
  SELECT o.order_id, o.ordered_at,
         ROW_NUMBER() OVER (PARTITION BY o.customer_id ORDER BY o.ordered_at, o.order_id) AS rn
  FROM core.orders o
  WHERE o.is_valid
)
SELECT SUM(COALESCE(t.revenue, 0)) / COUNT(*) AS aov_new
FROM ranked r
LEFT JOIN (
  SELECT order_id, SUM(unit_price * quantity) AS revenue FROM core.order_items GROUP BY order_id
) t ON t.order_id = r.order_id
WHERE r.rn = 1
  AND r.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
