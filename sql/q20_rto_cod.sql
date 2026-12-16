-- Q20 · Return-to-origin (RTO) rate for cash-on-delivery vs prepaid orders, and the value tied up.
-- Grain: one row per payment type x online channel, plus a total per payment type.
-- RTO rate = RTO orders / dispatched orders (online orders not cancelled). Value tied up = GST-inclusive value of RTO orders:
-- stock that went out and came back, with no revenue (and for COD, no cash).
-- Techniques: CASE grouping, GROUPING SETS, a ratio of rates computed with a window over the result.
WITH o AS (
    SELECT CASE WHEN payment_method = 'COD' THEN 'COD' WHEN payment_method = 'Marketplace' THEN 'Marketplace' ELSE 'Prepaid' END AS pay_type,
           channel, is_rto, order_total
    FROM fact_orders WHERE channel <> 'Store' AND NOT is_cancelled)
SELECT pay_type, coalesce(channel, 'All online') AS channel,
       count(*) AS dispatched, count(*) FILTER (WHERE is_rto) AS rto_orders,
       round(100 * avg(is_rto::INT), 2) AS rto_rate_pct,
       round(sum(order_total) FILTER (WHERE is_rto)) AS rto_value_rs,
       round(avg(order_total) FILTER (WHERE is_rto)) AS avg_rto_order_rs
FROM o
GROUP BY GROUPING SETS ((pay_type, channel), (pay_type))
ORDER BY pay_type, channel NULLS LAST;
