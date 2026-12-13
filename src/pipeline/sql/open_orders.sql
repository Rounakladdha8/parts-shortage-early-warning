-- Purchase orders that count as INCOMING at the end of :asof (only what was known that day).
-- Becomes the temp table open_orders.
--
-- An order counts when it was placed by :asof and, as of :asof, has not arrived:
--   * actual_date IS NULL (still open at the extract), or actual_date is after :asof
--     (it arrived later, but on :asof nobody knew that yet);
--   * orders with no usable arrival date (arrival_flag set) count until promised_date + 14 days
--     (project rule 4); after that they go on the buyer check list instead.
-- Expected arrival = promised_date. An OVERDUE order (promised on or before :asof) is assumed to
-- arrive tomorrow. That is the optimistic assumption the plain projection makes, and it is flagged.
SELECT
    s.po_id,
    s.part_id,
    s.order_date,
    s.qty_ordered                                           AS qty,
    s.promised_date,
    CASE WHEN s.promised_date <= :asof
         THEN date(:asof, '+1 day') ELSE s.promised_date END  AS expected_date,
    (s.promised_date <= :asof)                              AS is_overdue,
    s.arrival_flag
FROM shipments AS s
WHERE s.order_date <= :asof
  AND (
        (s.arrival_flag IS NULL AND (s.actual_date IS NULL OR s.actual_date > :asof))
     OR (s.arrival_flag IS NOT NULL AND :asof <= date(s.promised_date, '+14 days'))
  )
