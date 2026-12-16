-- Q18 · Return rate by category and channel, rupees refunded and the main reasons.
-- Grain: one row per category x channel.
-- Return rate = returned units / units that reached the customer (sales lines not cancelled and not RTO).
-- Refunds are shown including GST (what left the bank) and ex-GST (what came off revenue).
-- Techniques: two aggregates at the same grain joined together, arg_max for the top reason, a window for the reason's share.
-- Tie-out: refunds add to fact_returns.
WITH sold AS (
    SELECT p.category, s.channel, sum(s.qty) AS units_delivered
    FROM fact_sales s JOIN dim_product p USING (product_key)
    WHERE s.booked_ex_gst > 0 AND s.status <> 'RTO'
    GROUP BY ALL),
reason AS (
    SELECT p.category, r.channel, r.reason, sum(r.return_qty) AS units
    FROM fact_returns r JOIN dim_product p USING (product_key) GROUP BY ALL),
ret AS (
    SELECT p.category, r.channel, sum(r.return_qty) AS units_returned,
           sum(r.refund_amount) AS refunds_rs, sum(r.refund_ex_gst) AS refunds_ex_gst
    FROM fact_returns r JOIN dim_product p USING (product_key) GROUP BY ALL),
top_reason AS (
    SELECT category, channel, arg_max(reason, units) AS top_reason,
           round(100 * max(units) / sum(units), 1) AS top_reason_share_pct
    FROM reason GROUP BY ALL)
SELECT s.category, s.channel, s.units_delivered, coalesce(r.units_returned, 0) AS units_returned,
       round(100 * coalesce(r.units_returned, 0) / s.units_delivered, 2) AS return_rate_pct,
       round(coalesce(r.refunds_rs, 0)) AS refunds_rs, round(coalesce(r.refunds_ex_gst, 0)) AS refunds_ex_gst,
       t.top_reason, t.top_reason_share_pct,
       rank() OVER (PARTITION BY s.channel ORDER BY coalesce(r.units_returned, 0) / s.units_delivered DESC) AS rank_in_channel
FROM sold s LEFT JOIN ret r USING (category, channel) LEFT JOIN top_reason t USING (category, channel)
ORDER BY s.category, s.channel;
