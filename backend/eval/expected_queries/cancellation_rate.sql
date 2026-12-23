SELECT CAST(COUNT(*) FILTER (WHERE o.status IN ('canceled', 'unavailable')) AS numeric)
       / COUNT(*) AS cancellation_rate
FROM core.orders o
WHERE o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
