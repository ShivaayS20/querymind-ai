-- (current − prior) ÷ prior; the prior window is given explicitly per question.
WITH rev AS (
  SELECT SUM(i.unit_price * i.quantity) FILTER (
           WHERE o.ordered_at::date BETWEEN CAST(:start AS date) AND CAST(:end AS date)) AS cur,
         SUM(i.unit_price * i.quantity) FILTER (
           WHERE o.ordered_at::date BETWEEN CAST(:prior_start AS date)
                                        AND CAST(:prior_end AS date)) AS prior
  FROM core.orders o
  JOIN core.order_items i ON i.dataset_id = o.dataset_id AND i.order_id = o.order_id
  WHERE o.is_valid
)
SELECT (cur - prior) / prior AS growth FROM rev
