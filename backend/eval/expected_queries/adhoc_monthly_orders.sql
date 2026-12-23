SELECT date_trunc('month', o.ordered_at)::date AS month, COUNT(*) AS orders
FROM core.orders o
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
GROUP BY 1
ORDER BY 1
