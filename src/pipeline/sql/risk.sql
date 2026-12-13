-- One row per part: stock now, days of supply, first projected shortage and a risk level.
-- Needs temp tables projection and open_orders.
--
-- Risk (looking 7 days ahead):
--   HIGH   projected stock goes below zero within 7 days   -> the line is projected to stop
--   MEDIUM projected stock goes below safety stock within 7 days, but not below zero
--   LOW    neither
-- below_safety_now is the Phase 5 "basic rule" (system stock below safety stock today).
WITH
next7 AS (
    SELECT part_id,
           SUM(demand) / 7.0                                         AS avg_daily_demand,
           MIN(projected_end)                                        AS min_projected_7d,
           MIN(CASE WHEN projected_end < 0 THEN day END)            AS first_short_day,
           MIN(CASE WHEN projected_end < safety_stock THEN day END) AS first_below_safety_day,
           MAX(plan_changed)                                         AS plan_change_ahead
    FROM projection
    WHERE days_ahead <= 7
    GROUP BY part_id
),
first_rows AS (
    SELECT part_id, stock_now, safety_stock, oldest_snapshot_used
    FROM projection WHERE days_ahead = 1
),
orders AS (
    SELECT part_id,
           COUNT(*)                                      AS open_orders,
           SUM(is_overdue)                               AS overdue_orders,
           SUM(arrival_flag IS NOT NULL)                 AS undated_orders,
           MIN(CASE WHEN NOT is_overdue THEN promised_date END) AS next_promised_date
    FROM open_orders
    GROUP BY part_id
)
SELECT
    f.part_id,
    p.name,
    :asof                                                         AS asof_date,
    f.stock_now,
    f.safety_stock,
    (f.stock_now < f.safety_stock)                                AS below_safety_now,
    ROUND(n.avg_daily_demand, 1)                                  AS avg_daily_demand,
    CASE WHEN n.avg_daily_demand > 0
         THEN ROUND(f.stock_now / n.avg_daily_demand, 1) END     AS days_of_supply,
    n.min_projected_7d,
    n.first_short_day,
    CAST(julianday(n.first_short_day) - julianday(:asof) AS INT)  AS days_to_short,
    n.first_below_safety_day,
    CASE WHEN n.first_short_day IS NOT NULL THEN 'HIGH'
         WHEN n.first_below_safety_day IS NOT NULL THEN 'MEDIUM'
         ELSE 'LOW' END                                           AS risk,
    COALESCE(o.open_orders, 0)                                    AS open_orders,
    COALESCE(o.overdue_orders, 0)                                 AS overdue_orders,
    COALESCE(o.undated_orders, 0)                                 AS undated_orders,
    o.next_promised_date,
    n.plan_change_ahead,
    f.oldest_snapshot_used
FROM first_rows AS f
JOIN parts AS p USING (part_id)
JOIN next7 AS n USING (part_id)
LEFT JOIN orders AS o USING (part_id)
ORDER BY CASE risk WHEN 'HIGH' THEN 0 WHEN 'MEDIUM' THEN 1 ELSE 2 END,
         n.first_short_day, days_of_supply
