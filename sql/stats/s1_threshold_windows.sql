-- S1 · Gold upgrade vs placebo spend thresholds: spend before and after crossing a cumulative-spend threshold.
-- Grain: one row per customer x threshold crossed. Thresholds run from Rs 8,000 to Rs 32,000 in steps of Rs 2,000; only
-- Rs 20,000 changes anything (the customer becomes Gold). The other twelve are placebos.
-- Why: Q11 compared spend before and after the Gold upgrade and found a fall. Gold is earned by a burst of spend, so a fall is
-- expected even if the tier does nothing (regression to the mean). Crossing any other threshold is earned the same way but
-- changes nothing, so the placebo thresholds trace what "no effect" looks like at each spend level. If Gold matters, the
-- after/before ratio at Rs 20,000 sits off the line through its neighbours (a regression discontinuity across thresholds).
-- Event time = the tier rule from the warehouse build: cumulative order_total of delivered or completed orders, upgrade logged 2 h
-- after the order that crosses the threshold. For Rs 20,000 this reproduces the valid_from of the first Gold version (tested in
-- src/validate_stats.py). Windows and the event-date filter are the same as Q11: 180 days each side, crossings from 28 Sep 2024
-- to 2 Oct 2025. Spend is realised ex-GST, the qualifying order is removed from the "before" window.
-- Techniques: running SUM() OVER for cumulative spend, first crossing with arg_min, a range join to the thresholds, FILTER windows.
WITH spend AS (
    SELECT customer_id, order_id, order_ts,
           sum(order_total) OVER (PARTITION BY customer_id ORDER BY order_ts, order_id) AS cum_spend
    FROM fact_orders WHERE customer_id IS NOT NULL AND status IN ('DELIVERED', 'COMPLETED')),
thr AS (
    SELECT threshold, threshold = 20000 AS is_gold FROM range(8000, 32001, 2000) t(threshold)),
cross_ AS (
    SELECT s.customer_id, t.threshold, t.is_gold,
           arg_min(s.order_id, s.order_ts) AS qualifying_order,
           min(s.order_ts) + INTERVAL 2 HOUR AS event_at
    FROM spend s JOIN thr t ON s.cum_spend >= t.threshold
    GROUP BY ALL
    HAVING min(s.order_ts) + INTERVAL 2 HOUR BETWEEN TIMESTAMP '2024-09-28' AND TIMESTAMP '2025-10-02'),
o AS (
    SELECT o.customer_id, o.order_id, o.order_ts, sum(s.realised_ex_gst) AS realised
    FROM fact_orders o JOIN fact_sales s USING (order_id)
    WHERE o.customer_id IN (SELECT customer_id FROM cross_)
    GROUP BY ALL)
SELECT c.customer_id, c.threshold, c.is_gold, c.event_at,
       coalesce(sum(o.realised) FILTER (WHERE o.order_ts >= c.event_at - INTERVAL 180 DAY AND o.order_ts < c.event_at), 0) AS before_180,
       coalesce(sum(o.realised) FILTER (WHERE o.order_ts >= c.event_at - INTERVAL 180 DAY AND o.order_ts < c.event_at
                                        AND o.order_id <> c.qualifying_order), 0) AS before_180_ex_qual,
       coalesce(sum(o.realised) FILTER (WHERE o.order_ts >= c.event_at AND o.order_ts < c.event_at + INTERVAL 180 DAY), 0) AS after_180
FROM cross_ c LEFT JOIN o USING (customer_id)
GROUP BY ALL
ORDER BY c.threshold, c.customer_id;
