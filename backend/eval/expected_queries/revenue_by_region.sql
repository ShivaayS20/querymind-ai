SELECT g.region_code AS region, SUM(i.unit_price * i.quantity) AS revenue
FROM core.orders o
JOIN core.order_items i ON i.dataset_id = o.dataset_id AND i.order_id = o.order_id
JOIN core.customers c ON c.dataset_id = o.dataset_id AND c.customer_id = o.customer_id
LEFT JOIN core.geo_regions g ON g.state_code = c.state
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
GROUP BY g.region_code
ORDER BY revenue DESC
