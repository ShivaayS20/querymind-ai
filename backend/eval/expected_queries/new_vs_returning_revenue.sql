-- A customer's first order: the earliest valid order over all time (ties by order_id).
WITH ranked AS (
  SELECT o.order_id, o.ordered_at,
         ROW_NUMBER() OVER (PARTITION BY o.customer_id ORDER BY o.ordered_at, o.order_id) AS rn
  FROM core.orders o
  WHERE o.is_valid
)
SELECT CASE WHEN r.rn = 1 THEN 'new' ELSE 'returning' END AS customer_type,
       SUM(i.unit_price * i.quantity) AS revenue
FROM ranked r
JOIN core.order_items i ON i.order_id = r.order_id
WHERE r.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
GROUP BY 1
ORDER BY 1
