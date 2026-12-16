-- Q16 · Did units sold rise in the categories with the GST cut, compared with categories without it? (difference-in-differences)
-- Grain: one row per year x category group (treated = the four categories cut to 5%, control = Kitchen Appliances,
-- Storage & Containers, Cleaning at 18%), plus the DiD estimate.
-- Windows: 8 weeks before (28 Jul - 21 Sep 2025) vs 8 weeks after (22 Sep - 16 Nov 2025). The after window contains Diwali,
-- which may lift the two groups differently, so the same calendar windows a year earlier (no tax change) are a placebo:
--   DiD          = (ln T_after - ln T_before) - (ln C_after - ln C_before)          in FY26
--   placebo DiD  = the same in FY25 windows (Diwali 2024 fell inside its after window too)
--   net estimate = DiD - placebo DiD
-- Statistical significance comes on Thursday; this query gives the point estimate.
-- Techniques: CASE windows, pivot by FILTER, LN, a self-join of the two years.
WITH grp AS (
    SELECT DISTINCT category, gst_rate = 0.05 AS treated
    FROM tax_rates WHERE effective_from = DATE '2025-09-22' OR (effective_to = DATE '9999-12-31' AND gst_rate = 0.18)),
u AS (
    SELECT CASE WHEN d.date BETWEEN DATE '2025-07-28' AND DATE '2025-11-16' THEN 'FY26 (tax cut)' ELSE 'FY25 (placebo)' END AS yr,
           CASE WHEN d.date BETWEEN DATE '2025-07-28' AND DATE '2025-09-21' OR d.date BETWEEN DATE '2024-07-28' AND DATE '2024-09-21'
                THEN 'before' ELSE 'after' END AS win,
           g.treated, s.qty
    FROM fact_sales s JOIN dim_date d USING (date_key) JOIN dim_product p USING (product_key) JOIN grp g USING (category)
    WHERE s.booked_ex_gst > 0
      AND (d.date BETWEEN DATE '2025-07-28' AND DATE '2025-11-16' OR d.date BETWEEN DATE '2024-07-28' AND DATE '2024-11-16')),
t AS (
    SELECT yr, CASE WHEN treated THEN 'Treated (GST cut)' ELSE 'Control (18%)' END AS grp,
           sum(qty) FILTER (WHERE win = 'before') AS units_before,
           sum(qty) FILTER (WHERE win = 'after') AS units_after
    FROM u GROUP BY ALL),
did AS (
    SELECT yr,
           ln(max(units_after) FILTER (WHERE grp LIKE 'Treated%') / max(units_before) FILTER (WHERE grp LIKE 'Treated%'))
         - ln(max(units_after) FILTER (WHERE grp LIKE 'Control%') / max(units_before) FILTER (WHERE grp LIKE 'Control%')) AS did_log
    FROM t GROUP BY 1)
SELECT t.yr, t.grp, t.units_before, t.units_after,
       round(100 * (t.units_after / t.units_before - 1), 1) AS change_pct,
       round(100 * (exp(d.did_log) - 1), 1) AS did_pct,
       round(100 * (exp(d.did_log - (SELECT did_log FROM did WHERE yr LIKE 'FY25%')) - 1), 1) AS net_of_placebo_pct
FROM t JOIN did d USING (yr)
ORDER BY t.yr DESC, t.grp DESC;
