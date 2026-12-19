-- I8 · Placebo check for I7: how far does any one city's growth stray from the rest in the same two quarters?
-- Grain: one row per customer city (identified customers, city at order time), Jan-Mar 2025 vs Jan-Mar 2026.
-- Jaipur's gap to the comparison cities only means something if ordinary cities rarely show a gap that large. Each stable city's
-- growth is compared with the pooled growth of the other stable cities (leave-one-out), which gives the spread of gaps that
-- happen with no closure. Cities without a store are listed too, as a second reference group.
-- Techniques: SCD2 join for city at order time, FILTER, window sums for a leave-one-out pooled comparison.
WITH stores AS (SELECT * FROM dim_store WHERE channel = 'Store'),
stable AS (
    SELECT city FROM stores GROUP BY city
    HAVING bool_and(open_date <= DATE '2025-01-01' AND (close_date IS NULL OR close_date >= DATE '2026-03-31'))),
lines AS (SELECT order_id, sum(realised_ex_gst) AS realised FROM fact_sales GROUP BY 1),
c AS (
    SELECT dc.city,
           CASE WHEN dc.city = 'Jaipur' THEN 'Jaipur (store closed)'
                WHEN dc.city IN (SELECT city FROM stable) THEN 'Stable store city'
                WHEN dc.city IN (SELECT city FROM stores) THEN 'Store opened in the period'
                ELSE 'No store' END AS city_type,
           sum(l.realised) FILTER (WHERE o.order_date BETWEEN DATE '2025-01-01' AND DATE '2025-03-31') AS q1_2025,
           sum(l.realised) FILTER (WHERE o.order_date BETWEEN DATE '2026-01-01' AND DATE '2026-03-31') AS q1_2026
    FROM fact_orders o JOIN lines l USING (order_id)
    JOIN dim_customer dc ON dc.customer_sk = o.customer_sk AND o.customer_sk > 0
    WHERE NOT o.is_cancelled AND dc.city IS NOT NULL AND dc.city <> 'Unknown'
    GROUP BY ALL),
s AS (
    SELECT *,
           sum(q1_2025) FILTER (WHERE city_type = 'Stable store city') OVER () AS stable_2025,
           sum(q1_2026) FILTER (WHERE city_type = 'Stable store city') OVER () AS stable_2026
    FROM c)
SELECT city, city_type, round(q1_2025) AS q1_2025, round(q1_2026) AS q1_2026,
       round(100 * (q1_2026 / q1_2025 - 1), 1) AS growth_pct,
       round(100 * ((q1_2026 / q1_2025) /
             CASE WHEN city_type = 'Stable store city' THEN (stable_2026 - q1_2026) / (stable_2025 - q1_2025)
                  ELSE stable_2026 / stable_2025 END - 1), 1) AS gap_vs_other_stable_cities_pct
FROM s
ORDER BY city_type, city;
