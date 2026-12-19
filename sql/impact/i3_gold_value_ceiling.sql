-- I3 · How much could the Gold tier be worth at most? The spend base that the Day 4 interval is applied to.
-- Grain: one row per financial year of upgrade (customers whose first Gold version starts in that year), plus a total.
-- Day 4 found no measurable Gold effect on 180-day spend: +0.4%, 95% CI -3.1% to +4.0% (placebo-calibrated). The most Gold can be
-- adding is therefore 4.0% of what Gold members spend in their first 180 days. This query measures that base: realised sales and
-- realised margin (ex-GST, after returns and RTO) in the 180 days after the upgrade, for upgrades with a full window
-- (upgraded by 2 Oct 2025). Upgrades per year are counted for every upgrade, so the ceiling can be scaled to a year.
-- Techniques: SCD2 version lookup with min(valid_from), a range join of orders to each customer's 180-day window, FILTER, GROUPING SETS.
-- Tie-out: upgrades with a 180-day window and history from 28 Sep 2024 match the 2,121 customers in data/answers/q11.csv (checked in src/impact.py).
WITH up AS (
    SELECT customer_id, min(valid_from) AS upgraded_at
    FROM dim_customer WHERE loyalty_tier = 'Gold' AND valid_from > TIMESTAMP '1900-01-01'
    GROUP BY 1),
upd AS (
    SELECT up.*, d.fy FROM up JOIN dim_date d ON d.date = CAST(up.upgraded_at AS DATE)),
after AS (
    SELECT u.customer_id, sum(s.realised_ex_gst) AS realised, sum(s.realised_margin_ex_gst) AS margin
    FROM upd u
    JOIN fact_orders o ON o.customer_id = u.customer_id AND o.order_ts > u.upgraded_at
                      AND o.order_ts <= u.upgraded_at + INTERVAL 180 DAY
    JOIN fact_sales s USING (order_id)
    WHERE u.upgraded_at <= TIMESTAMP '2025-10-02 23:59:59'
    GROUP BY 1)
SELECT coalesce(u.fy, 'All') AS fy_of_upgrade,
       count(*) AS upgrades,
       count(*) FILTER (WHERE u.upgraded_at <= TIMESTAMP '2025-10-02 23:59:59') AS upgrades_with_180d_window,
       count(*) FILTER (WHERE u.upgraded_at BETWEEN TIMESTAMP '2024-09-28' AND TIMESTAMP '2025-10-02') AS upgrades_as_in_q11,
       round(sum(coalesce(a.realised, 0)) FILTER (WHERE u.upgraded_at <= TIMESTAMP '2025-10-02 23:59:59')
             / count(*) FILTER (WHERE u.upgraded_at <= TIMESTAMP '2025-10-02 23:59:59')) AS avg_realised_180d,
       round(sum(coalesce(a.margin, 0)) FILTER (WHERE u.upgraded_at <= TIMESTAMP '2025-10-02 23:59:59')
             / count(*) FILTER (WHERE u.upgraded_at <= TIMESTAMP '2025-10-02 23:59:59')) AS avg_margin_180d,
       round(100 * sum(a.margin) / sum(a.realised), 1) AS margin_rate_pct
FROM upd u LEFT JOIN after a USING (customer_id)
GROUP BY GROUPING SETS ((u.fy), ())
ORDER BY fy_of_upgrade;
