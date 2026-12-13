-- Day-by-day projected stock per part for :horizon days after :asof.
-- Becomes the temp table projection. Needs temp table open_orders.
--
-- projected_end(day) = stock now + all receipts so far - all demand so far
-- computed with a running SUM (a window function) per part, ordered by day.
-- A negative projected_end means the plan cannot be built that day: a projected line stop.
WITH RECURSIVE
-- the future days to project: :asof + 1 ... :asof + :horizon
days(day, n) AS (
    SELECT date(:asof, '+1 day'), 1
    UNION ALL
    SELECT date(day, '+1 day'), n + 1 FROM days WHERE n < :horizon
),

-- 1. STOCK NOW: the latest system snapshot per part and location, known by :asof.
--    ROW_NUMBER picks the newest; a missing (rejected) day falls back to the day before.
ranked_snapshots AS (
    SELECT part_id, location, snapshot_date, system_qty,
           ROW_NUMBER() OVER (PARTITION BY part_id, location ORDER BY snapshot_date DESC) AS rn
    FROM inventory_snapshots
    WHERE snapshot_date <= :asof
),
stock_now AS (
    SELECT part_id,
           SUM(system_qty)    AS stock_now,
           MIN(snapshot_date) AS oldest_snapshot_used
    FROM ranked_snapshots
    WHERE rn = 1
    GROUP BY part_id
),

-- 2. THE PLAN: the normal daily plan is the most common daily total of the last 28 days;
--    working weekdays are those that had production in that time.
recent_days AS (
    SELECT prod_date, SUM(planned_units) AS day_plan
    FROM production
    WHERE prod_date <= :asof AND prod_date > date(:asof, '-28 days')
    GROUP BY prod_date
),
normal_plan AS (
    SELECT day_plan FROM recent_days
    GROUP BY day_plan ORDER BY COUNT(*) DESC, day_plan DESC LIMIT 1
),
working_weekdays AS (
    SELECT DISTINCT strftime('%w', prod_date) AS weekday FROM recent_days
),
--    plan changes ENTERED by :asof override the normal plan; the latest entry wins
known_changes AS (
    SELECT affected_date, new_units,
           ROW_NUMBER() OVER (PARTITION BY affected_date
                              ORDER BY change_date DESC, source_row DESC) AS rn
    FROM plan_changes
    WHERE change_date <= :asof AND affected_date > :asof
),
future_plan AS (
    SELECT d.day, d.n,
           COALESCE(k.new_units,
                    CASE WHEN strftime('%w', d.day) IN (SELECT weekday FROM working_weekdays)
                         THEN (SELECT day_plan FROM normal_plan) ELSE 0 END) AS planned_units,
           (k.new_units IS NOT NULL) AS plan_changed
    FROM days AS d
    LEFT JOIN known_changes AS k ON k.affected_date = d.day AND k.rn = 1
),

-- 3. INCOMING: open orders grouped by part and expected day
receipts AS (
    SELECT part_id, expected_date AS day, SUM(qty) AS receipts
    FROM open_orders
    GROUP BY part_id, expected_date
),

-- 4. one row per part per future day, then the running balance
grid AS (
    SELECT p.part_id, p.safety_stock, f.day, f.n, f.planned_units, f.plan_changed,
           f.planned_units * p.qty_per_unit AS demand,
           COALESCE(r.receipts, 0)         AS receipts
    FROM parts AS p
    CROSS JOIN future_plan AS f
    LEFT JOIN receipts AS r ON r.part_id = p.part_id AND r.day = f.day
)
SELECT
    g.part_id,
    :asof                AS asof_date,
    g.day,
    g.n                  AS days_ahead,
    g.planned_units,
    g.plan_changed,
    g.demand,
    g.receipts,
    s.stock_now,
    s.oldest_snapshot_used,
    g.safety_stock,
    s.stock_now + SUM(g.receipts - g.demand)
        OVER (PARTITION BY g.part_id ORDER BY g.day ROWS UNBOUNDED PRECEDING) AS projected_end
FROM grid AS g
JOIN stock_now AS s USING (part_id)
ORDER BY g.part_id, g.day
