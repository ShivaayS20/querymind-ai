WITH per_customer AS (
  SELECT o.customer_id, COUNT(*) AS n
  FROM core.orders o
  WHERE o.is_valid
    AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
  GROUP BY o.customer_id
)
SELECT CAST(COUNT(*) FILTER (WHERE n >= 2) AS numeric) / COUNT(*) AS repeat_share
FROM per_customer
