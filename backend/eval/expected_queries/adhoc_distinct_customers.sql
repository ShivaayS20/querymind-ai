SELECT COUNT(DISTINCT o.customer_id) AS customers
FROM core.orders o
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
