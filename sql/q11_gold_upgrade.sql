-- Q11 · Do customers spend more after a Gold upgrade? (tier at order time, from the SCD2 customer dimension)
-- Grain: one row per comparison window.
-- Upgrade time = valid_from of the customer's first Gold version. For each upgrade with 180 days of history and 180 days of
-- follow-up inside the data, compare spend in the 180 days before with the 180 days after.
-- Caveat: Gold is earned by spending Rs 20,000, so the "before" window contains the burst of spend that earned the tier.
-- Part of any drop after the upgrade is regression to the mean, not the tier. The third row removes the qualifying order.
-- Techniques: SCD2 version lookup, a running SUM() OVER for the crossing order, FILTER windows, paired before/after per customer.
-- Comparison group and 95% interval: sql/stats/s1_threshold_windows.sql and src/validate_stats.py (placebo thresholds).
WITH up AS (
    SELECT customer_id, min(valid_from) AS upgraded_at
    FROM dim_customer WHERE loyalty_tier = 'Gold' AND valid_from > TIMESTAMP '1900-01-01'
    GROUP BY 1
    HAVING min(valid_from) BETWEEN TIMESTAMP '2024-09-28' AND TIMESTAMP '2025-10-02'),
o AS (
    SELECT o.customer_id, o.order_ts, o.order_id, sum(s.realised_ex_gst) AS realised
    FROM fact_orders o JOIN fact_sales s USING (order_id)
    WHERE o.customer_id IN (SELECT customer_id FROM up)
    GROUP BY ALL),
spend AS (                            -- the tier rule: cumulative order_total of delivered or completed orders
    SELECT customer_id, order_id, order_ts,
           sum(order_total) OVER (PARTITION BY customer_id ORDER BY order_ts, order_id) AS cum_spend
    FROM fact_orders WHERE customer_id IN (SELECT customer_id FROM up) AND status IN ('DELIVERED', 'COMPLETED')),
qual AS (                             -- the order that took the customer over Rs 20,000. Not "the last order before the
    SELECT customer_id, arg_min(order_id, order_ts) AS qualifying_order   -- upgrade": 4 customers ordered again in the two
    FROM spend WHERE cum_spend >= 20000 GROUP BY 1),                     -- hours before the upgrade was logged (Thu check)
per AS (
    SELECT up.customer_id,
           coalesce(sum(o.realised) FILTER (WHERE o.order_ts >= up.upgraded_at - INTERVAL 180 DAY AND o.order_ts < up.upgraded_at), 0) AS before_180,
           coalesce(sum(o.realised) FILTER (WHERE o.order_ts >= up.upgraded_at AND o.order_ts < up.upgraded_at + INTERVAL 180 DAY), 0) AS after_180,
           coalesce(sum(o.realised) FILTER (WHERE o.order_ts >= up.upgraded_at - INTERVAL 180 DAY AND o.order_ts < up.upgraded_at
                                            AND o.order_id <> q.qualifying_order), 0) AS before_180_ex_qual,
           count(*) FILTER (WHERE o.order_ts >= up.upgraded_at - INTERVAL 180 DAY AND o.order_ts < up.upgraded_at) AS orders_before,
           count(*) FILTER (WHERE o.order_ts >= up.upgraded_at AND o.order_ts < up.upgraded_at + INTERVAL 180 DAY) AS orders_after
    FROM up LEFT JOIN o USING (customer_id) LEFT JOIN qual q USING (customer_id)
    GROUP BY 1)
SELECT '180 days before upgrade' AS win, count(*) AS customers, round(avg(before_180)) AS avg_spend,
       round(quantile_cont(before_180, 0.5)) AS median_spend, round(avg(orders_before), 2) AS avg_orders FROM per
UNION ALL
SELECT '180 days after upgrade', count(*), round(avg(after_180)), round(quantile_cont(after_180, 0.5)), round(avg(orders_after), 2) FROM per
UNION ALL
SELECT '180 days before, without the qualifying order', count(*), round(avg(before_180_ex_qual)),
       round(quantile_cont(before_180_ex_qual, 0.5)), round(avg(orders_before) - 1, 2) FROM per;
