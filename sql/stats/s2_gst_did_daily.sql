-- S2 · Daily units for the GST-cut difference-in-differences (Q16), for interval estimates.
-- Grain: one row per day x category group, for the Q16 windows in both years (8 weeks before and 8 weeks after 22 Sep).
-- Q16 gives one point estimate from four sums per year. A confidence interval needs to know how much those sums move from
-- week to week, so this query keeps the days. src/validate_stats.py resamples whole weeks (treated and control together, so
-- a busy week stays busy for both groups) and recomputes the Q16 estimate on every resample.
-- Definitions match Q16 exactly: treated = the four categories cut from 12% to 5%, control = the three at 18%, units from
-- booked lines; FY26 is the tax-cut year, FY25 the placebo year (same calendar weeks, no tax change).
-- Tie-out: summed over days, the units equal q16.csv's units_before and units_after (checked in src/validate_stats.py).
-- Techniques: CASE windows, week index from date_diff, GROUP BY ALL.
WITH grp AS (
    SELECT DISTINCT category, gst_rate = 0.05 AS treated
    FROM tax_rates WHERE effective_from = DATE '2025-09-22' OR (effective_to = DATE '9999-12-31' AND gst_rate = 0.18))
SELECT CASE WHEN d.date >= DATE '2025-07-28' THEN 'FY26 (tax cut)' ELSE 'FY25 (placebo)' END AS yr,
       d.date,
       CASE WHEN d.date BETWEEN DATE '2025-07-28' AND DATE '2025-09-21' OR d.date BETWEEN DATE '2024-07-28' AND DATE '2024-09-21'
            THEN 'before' ELSE 'after' END AS win,
       date_diff('day', CASE WHEN d.date >= DATE '2025-07-28' THEN DATE '2025-07-28' ELSE DATE '2024-07-28' END, d.date) // 7 AS week_idx,
       CASE WHEN g.treated THEN 'Treated (GST cut)' ELSE 'Control (18%)' END AS grp,
       sum(s.qty) AS units
FROM fact_sales s JOIN dim_date d USING (date_key) JOIN dim_product p USING (product_key) JOIN grp g USING (category)
WHERE s.booked_ex_gst > 0
  AND (d.date BETWEEN DATE '2025-07-28' AND DATE '2025-11-16' OR d.date BETWEEN DATE '2024-07-28' AND DATE '2024-11-16')
GROUP BY ALL
ORDER BY yr, d.date, grp;
