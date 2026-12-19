-- I7 · JAI01 (Jaipur, closed 31 Dec 2025): how much of its business stayed with HomeCo?
-- Grain: one row per customer group x period. Periods: Jan-Mar 2025 (a year before) and Jan-Mar 2026 (after the closure),
-- the same calendar months so Diwali and the season do not distort the comparison; plus Jan-Dec 2025 (the store's last 12
-- months), used to scale a quarter to a year because Jan-Mar is a quiet quarter.
-- Groups: identified customers living in Jaipur at order time (SCD2 city), all channels; the same for comparison cities
-- (cities with a store open in both periods and no store opened or closed between them); and JAI01's walk-in guests, who have
-- no loyalty number and cannot be followed to another channel.
-- Jaipur's growth minus the comparison cities' growth is the change the closure caused (difference-in-differences);
-- src/impact.py turns it into rupees a year with the guest sales that stopped.
-- Techniques: SCD2 join for city at order time, a VALUES table of periods joined by range, a CTE of comparison cities built from store open/close dates, FILTER, window share.
-- Tie-out: JAI01 store sales in Jan-Mar 2025 match fact_sales for store JAI01 (checked in src/impact.py).
WITH stores AS (
    SELECT * FROM dim_store WHERE channel = 'Store'),
stable_cities AS (                       -- every store in the city open for both periods, none opened or closed in between
    SELECT city FROM stores GROUP BY city
    HAVING min(open_date) <= DATE '2025-01-01' AND bool_and(open_date <= DATE '2025-01-01' AND (close_date IS NULL OR close_date >= DATE '2026-03-31'))),
lines AS (
    SELECT s.order_id, sum(s.realised_ex_gst) AS realised, sum(s.realised_margin_ex_gst) AS margin
    FROM fact_sales s GROUP BY 1),
o AS (
    SELECT o.order_id, o.channel, o.store_id, o.customer_sk, c.city,
           o.order_date, l.realised, l.margin
    FROM fact_orders o JOIN lines l USING (order_id)
    LEFT JOIN dim_customer c ON c.customer_sk = o.customer_sk AND o.customer_sk > 0
    WHERE NOT o.is_cancelled),
periods AS (
    SELECT * FROM (VALUES ('Jan-Mar 2025', DATE '2025-01-01', DATE '2025-03-31'), ('Jan-Mar 2026', DATE '2026-01-01', DATE '2026-03-31'),
                          ('Jan-Dec 2025', DATE '2025-01-01', DATE '2025-12-31')) t(period, p_from, p_to)),
g AS (
    SELECT o.*, p.period, CASE WHEN customer_sk > 0 AND city = 'Jaipur' THEN 'Jaipur customers'
                   WHEN customer_sk > 0 AND city IN (SELECT city FROM stable_cities) THEN 'Comparison-city customers'
                   WHEN coalesce(customer_sk, 0) <= 0 AND store_id = 'JAI01' THEN 'JAI01 walk-in guests' END AS grp
    FROM o JOIN periods p ON o.order_date BETWEEN p.p_from AND p.p_to)
SELECT grp, period,
       count(*) AS orders, count(DISTINCT customer_sk) FILTER (WHERE customer_sk > 0) AS customer_versions,
       round(sum(realised)) AS realised_ex_gst, round(sum(margin)) AS margin_ex_gst,
       round(sum(realised) FILTER (WHERE channel = 'Store')) AS store_realised,
       round(sum(realised) FILTER (WHERE channel IN ('Web', 'App'))) AS web_app_realised,
       round(sum(realised) FILTER (WHERE channel = 'Marketplace')) AS marketplace_realised,
       round(100 * sum(realised) FILTER (WHERE channel = 'Store') / sum(realised), 1) AS store_share_pct,
       round(sum(realised) FILTER (WHERE store_id = 'JAI01')) AS jai01_realised
FROM g WHERE grp IS NOT NULL
GROUP BY grp, period
ORDER BY grp, period;
