SELECT COUNT(DISTINCT o.order_id) AS orders
FROM core.orders o
JOIN core.payments p ON p.dataset_id = o.dataset_id AND p.order_id = o.order_id
WHERE o.is_valid AND p.payment_type = 'credit_card'
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
