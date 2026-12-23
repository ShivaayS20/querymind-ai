SELECT c.state, COUNT(*) AS orders
FROM core.orders o
JOIN core.customers c ON c.dataset_id = o.dataset_id AND c.customer_id = o.customer_id
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
GROUP BY c.state
ORDER BY orders DESC
LIMIT 5
