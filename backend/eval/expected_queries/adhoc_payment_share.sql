-- Share of payment value by payment type, valid orders placed in the period.
SELECT p.payment_type, SUM(p.amount) / SUM(SUM(p.amount)) OVER () AS share
FROM core.payments p
JOIN core.orders o ON o.dataset_id = p.dataset_id AND o.order_id = p.order_id
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
GROUP BY p.payment_type
ORDER BY share DESC
