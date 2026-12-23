SELECT AVG(p.installments) AS avg_installments
FROM core.payments p
JOIN core.orders o ON o.dataset_id = p.dataset_id AND o.order_id = p.order_id
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
