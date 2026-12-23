SELECT p.category, SUM(i.unit_price * i.quantity) AS revenue
FROM core.orders o
JOIN core.order_items i ON i.dataset_id = o.dataset_id AND i.order_id = o.order_id
JOIN core.products p ON p.dataset_id = i.dataset_id AND p.product_id = i.product_id
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
GROUP BY p.category
ORDER BY revenue DESC
LIMIT 5
