-- Average number of items (units) per valid order; orders without items count as 0.
SELECT CAST(COALESCE((SELECT SUM(i.quantity)
                      FROM core.order_items i
                      JOIN core.orders o2 ON o2.dataset_id = i.dataset_id
                                         AND o2.order_id = i.order_id
                      WHERE o2.is_valid AND o2.ordered_at::date
                            BETWEEN CAST(:start AS date) AND CAST(:end AS date)), 0) AS numeric)
       / COUNT(*) AS items_per_order
FROM core.orders o
WHERE o.is_valid
  AND o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)
