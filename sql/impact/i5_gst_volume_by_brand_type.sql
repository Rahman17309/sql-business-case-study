-- I5 · Did keeping part of the GST cut cost national brands volume? Daily units for a difference-in-differences by brand type.
-- Grain: one row per day x group, for the Q16 windows in both years (8 weeks before and 8 weeks after 22 Sep).
-- Q16 pooled the four cut categories (+12.9% net of a placebo year). Here the treated group is split into the private label
-- (passed on 95% of the cut) and national brands (55%). If shoppers respond to the shelf price, the private label should gain
-- more units. src/impact.py computes each group's DiD against the 18% control categories, net of the FY25 placebo year, and
-- resamples whole weeks for 95% intervals, exactly as src/validate_stats.py does for Q16.
-- Techniques: CASE windows, week index from date_diff, GROUP BY ALL.
-- Tie-out: summed over both treated groups, units equal sql/stats/s2_gst_did_daily.sql's treated units (checked in src/impact.py).
WITH grp AS (
    SELECT DISTINCT category, gst_rate = 0.05 AS treated
    FROM tax_rates WHERE effective_from = DATE '2025-09-22' OR (effective_to = DATE '9999-12-31' AND gst_rate = 0.18))
SELECT CASE WHEN d.date >= DATE '2025-07-28' THEN 'FY26 (tax cut)' ELSE 'FY25 (placebo)' END AS yr,
       d.date,
       CASE WHEN d.date BETWEEN DATE '2025-07-28' AND DATE '2025-09-21' OR d.date BETWEEN DATE '2024-07-28' AND DATE '2024-09-21'
            THEN 'before' ELSE 'after' END AS win,
       date_diff('day', CASE WHEN d.date >= DATE '2025-07-28' THEN DATE '2025-07-28' ELSE DATE '2024-07-28' END, d.date) // 7 AS week_idx,
       CASE WHEN NOT g.treated THEN 'Control (18%)'
            WHEN p.brand_type = 'Private label' THEN 'Cut: private label' ELSE 'Cut: national brands' END AS grp,
       sum(s.qty) AS units
FROM fact_sales s JOIN dim_date d USING (date_key) JOIN dim_product p USING (product_key) JOIN grp g USING (category)
WHERE s.booked_ex_gst > 0
  AND (d.date BETWEEN DATE '2025-07-28' AND DATE '2025-11-16' OR d.date BETWEEN DATE '2024-07-28' AND DATE '2024-11-16')
GROUP BY ALL
ORDER BY yr, d.date, grp;
