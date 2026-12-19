-- I1 · What do cash-on-delivery returns-to-origin cost, and is the sale recovered?
-- Grain: one row per financial year x payment type (online orders only).
-- An RTO order went out, came back undelivered and earned nothing. Two costs follow: logistics both ways (not in the data,
-- sized in src/impact.py from an assumption range) and the margin on the sale, unless the customer orders again soon.
-- Recovered = the same identified customer places another order that is not cancelled or RTO within 30 days of the RTO order
-- (guests cannot be followed, and are counted as not recovered). Customers reorder within 30 days anyway, so the same rate is
-- computed for delivered orders of the same payment type as the baseline: only the excess over it is a recovered sale. Margin rate = booked margin / booked sales ex-GST of
-- the same orders, so the margin lost is valued at what those baskets would have earned.
-- Techniques: a self-join to each customer's next good order (min over later orders), FILTER aggregates, a window share of the FY total.
-- Tie-out: FY25 + FY26 COD dispatched and RTO counts equal data/answers/q20.csv (All online, COD).
WITH lines AS (
    SELECT order_id, sum(booked_ex_gst) AS booked_ex_gst, sum(rto_ex_gst) AS rto_ex_gst,
           sum(booked_ex_gst - cost_ex_gst) AS booked_margin_ex_gst
    FROM fact_sales GROUP BY 1),
o AS (
    SELECT o.order_id, o.customer_id, o.order_ts, d.fy, o.channel, o.is_cancelled, o.is_rto, o.order_total, l.rto_ex_gst,
           l.booked_ex_gst, l.booked_margin_ex_gst,
           CASE WHEN o.payment_method = 'COD' THEN 'COD' WHEN o.payment_method = 'Marketplace' THEN 'Marketplace'
                ELSE 'Prepaid' END AS pay_type
    FROM fact_orders o JOIN dim_date d USING (date_key) JOIN lines l USING (order_id)
    WHERE o.channel <> 'Store'),
nxt AS (                                    -- next good order by the same customer, any channel
    SELECT a.order_id,
           min(b.order_ts) AS next_good_ts
    FROM o a JOIN fact_orders b ON b.customer_id = a.customer_id AND b.order_ts > a.order_ts
                                AND NOT b.is_cancelled AND NOT b.is_rto
    WHERE a.customer_id IS NOT NULL AND NOT a.is_cancelled
    GROUP BY 1),
x AS (
    SELECT o.*, (n.next_good_ts <= o.order_ts + INTERVAL 30 DAY) IS TRUE AS recovered_30d
    FROM o LEFT JOIN nxt n USING (order_id))
SELECT fy, pay_type,
       count(*) AS orders_placed,
       count(*) FILTER (WHERE NOT is_cancelled) AS dispatched,
       count(*) FILTER (WHERE is_rto) AS rto_orders,
       round(100 * count(*) FILTER (WHERE is_rto) / count(*) FILTER (WHERE NOT is_cancelled), 2) AS rto_rate_pct,
       round(100 * count(*) FILTER (WHERE NOT is_cancelled) / sum(count(*) FILTER (WHERE NOT is_cancelled)) OVER (PARTITION BY fy), 1)
           AS share_of_dispatched_pct,
       round(sum(order_total) FILTER (WHERE is_rto)) AS rto_value_incl_gst,
       round(sum(rto_ex_gst) FILTER (WHERE is_rto)) AS rto_value_ex_gst,
       round(100 * sum(booked_margin_ex_gst) FILTER (WHERE is_rto) / sum(booked_ex_gst) FILTER (WHERE is_rto), 1) AS rto_margin_rate_pct,
       count(*) FILTER (WHERE is_rto AND customer_id IS NOT NULL) AS rto_identified,
       count(*) FILTER (WHERE is_rto AND recovered_30d) AS rto_recovered_30d,
       round(100 * count(*) FILTER (WHERE is_rto AND recovered_30d) / nullif(count(*) FILTER (WHERE is_rto), 0), 1) AS recovered_30d_pct,
       round(100 * count(*) FILTER (WHERE NOT is_cancelled AND NOT is_rto AND recovered_30d)
                 / count(*) FILTER (WHERE NOT is_cancelled AND NOT is_rto), 1) AS delivered_reorder_30d_pct
FROM x
GROUP BY fy, pay_type
ORDER BY fy, pay_type;
