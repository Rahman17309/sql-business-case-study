-- Q22 · Cancellation rate by payment method.
-- Grain: one row per payment method, with channel kept for store voids vs online cancellations.
-- Cancelled = CANCELLED (online, before dispatch) or VOIDED (store, same day). Lost value is GST-inclusive.
-- Techniques: conditional aggregation, ratio to the overall rate with a window over the grouped result.
-- Tie-out: cancelled orders add to fact_orders.
SELECT payment_method,
       CASE WHEN channel = 'Store' THEN 'Store' ELSE 'Online' END AS channel_type,
       count(*) AS orders,
       count(*) FILTER (WHERE is_cancelled) AS cancelled,
       round(100 * avg(is_cancelled::INT), 2) AS cancel_rate_pct,
       round(avg(is_cancelled::INT) / (sum(count(*) FILTER (WHERE is_cancelled)) OVER (PARTITION BY channel = 'Store')
                                      / sum(count(*)) OVER (PARTITION BY channel = 'Store')), 2) AS vs_channel_avg,
       round(sum(order_total) FILTER (WHERE is_cancelled)) AS cancelled_value_rs
FROM fact_orders
GROUP BY payment_method, channel = 'Store', channel_type
ORDER BY channel_type, cancel_rate_pct DESC;
