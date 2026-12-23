-- Average price per unit sold: item revenue ÷ units.
SELECT SUM(i.unit_price * i.quantity) / SUM(i.quantity) AS avg_unit_price
FROM core.orders o
JOIN core.order_items i ON i.dataset_id = o.dataset_id AND i.order_id = o.order_id
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
