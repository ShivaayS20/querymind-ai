-- The region whose revenue changed the most (by absolute change) between the periods.
WITH by_region AS (
  SELECT g.region_code AS region,
         COALESCE(SUM(i.unit_price * i.quantity) FILTER (WHERE o.ordered_at::date
           BETWEEN CAST(:cur_start AS date) AND CAST(:cur_end AS date)), 0) AS cur,
         COALESCE(SUM(i.unit_price * i.quantity) FILTER (WHERE o.ordered_at::date
           BETWEEN CAST(:base_start AS date) AND CAST(:base_end AS date)), 0) AS base
  FROM core.orders o
  JOIN core.order_items i ON i.dataset_id = o.dataset_id AND i.order_id = o.order_id
  JOIN core.customers c ON c.dataset_id = o.dataset_id AND c.customer_id = o.customer_id
  LEFT JOIN core.geo_regions g ON g.state_code = c.state
  WHERE o.is_valid
  GROUP BY g.region_code
)
SELECT region, cur - base AS change
FROM by_region
ORDER BY abs(cur - base) DESC
LIMIT 1
