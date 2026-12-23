-- Average shipping charged per valid order; orders without items count as 0.
SELECT SUM(COALESCE(t.shipping, 0)) / COUNT(*) AS avg_shipping
FROM core.orders o
LEFT JOIN (
  SELECT dataset_id, order_id, SUM(shipping_amount) AS shipping
  FROM core.order_items GROUP BY dataset_id, order_id
) t ON t.dataset_id = o.dataset_id AND t.order_id = o.order_id
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
