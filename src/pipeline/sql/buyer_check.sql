-- Orders a buyer should check as of :asof: no usable arrival date and more than 14 days past
-- their promised date, so they no longer count as incoming (project rule 4).
SELECT po_id, part_id, qty_ordered, promised_date, arrival_flag,
       CAST(julianday(:asof) - julianday(promised_date) AS INT) AS days_past_promise
FROM shipments
WHERE arrival_flag IS NOT NULL
  AND order_date <= :asof
  AND :asof > date(promised_date, '+14 days')
ORDER BY promised_date
