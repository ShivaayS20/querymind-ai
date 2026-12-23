-- Orders without items count as orders with 0 revenue.
SELECT SUM(COALESCE(t.revenue, 0)) / COUNT(*) AS aov
FROM core.orders o
LEFT JOIN (
  SELECT dataset_id, order_id, SUM(unit_price * quantity) AS revenue
  FROM core.order_items GROUP BY dataset_id, order_id
) t ON t.dataset_id = o.dataset_id AND t.order_id = o.order_id
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
