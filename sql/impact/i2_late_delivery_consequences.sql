-- I2 · Does a late delivery cost HomeCo anything it can measure: more returns, or fewer customers coming back?
-- Grain: one row per customer region (as in Q19: region at order time, 'Other cities' = no HomeCo store) x courier x on-time flag (delivered online orders with a valid delivery time).
-- Measures per group: share of orders with any line returned, and the share of identified customers who place another good
-- order within 180 days of delivery. Only deliveries up to 2 Oct 2025 are used for the 180-day measure, so every customer has a
-- full window inside the data (the data end on 31 Mar 2026); returns use all deliveries.
-- Lateness is not random (Courier C is late more often and 'Other cities' take longer), so src/impact.py compares late with
-- on-time inside each region x courier cell and pools the differences, weighted by orders, rather than comparing raw rates.
-- Techniques: a CTE per grain (shipment, order, next order), an anti-censoring window filter, FILTER aggregates, GROUPING SETS.
-- Tie-out: shipments per courier equal data/answers/q19.csv (shipments - no_valid_delivery_time) for delivered orders.
WITH sh AS (
    SELECT s.order_id, s.courier, s.on_time, s.delivered_at, o.customer_id, o.order_ts, o.net_ex_gst,
           coalesce(c.region, 'Other cities') AS customer_region
    FROM fact_shipments s
    JOIN fact_orders o USING (order_id)
    LEFT JOIN dim_customer c ON c.customer_sk = o.customer_sk AND o.customer_sk > 0
    WHERE s.delivered_at IS NOT NULL AND NOT s.delivered_time_invalid),
ret AS (SELECT DISTINCT order_id FROM fact_returns),
nxt AS (
    SELECT a.order_id, min(b.order_ts) AS next_good_ts
    FROM sh a JOIN fact_orders b ON b.customer_id = a.customer_id AND b.order_ts > a.delivered_at
                                AND NOT b.is_cancelled AND NOT b.is_rto
    GROUP BY 1),
x AS (
    SELECT sh.*, r.order_id IS NOT NULL AS returned,
           sh.delivered_at <= TIMESTAMP '2025-10-02 23:59:59' AND sh.customer_id IS NOT NULL AS has_window,
           (n.next_good_ts <= sh.delivered_at + INTERVAL 180 DAY) IS TRUE AS reorder_180d
    FROM sh LEFT JOIN ret r USING (order_id) LEFT JOIN nxt n USING (order_id))
SELECT coalesce(customer_region, 'All') AS region, coalesce(courier, 'All') AS courier,
       CASE WHEN on_time THEN 'on time' ELSE 'late' END AS delivery,
       count(*) AS delivered_orders,
       round(sum(net_ex_gst)) AS net_ex_gst,
       count(*) FILTER (WHERE returned) AS orders_with_return,
       round(100 * avg(returned::INT), 2) AS return_rate_pct,
       count(*) FILTER (WHERE has_window) AS orders_with_180d_window,
       count(*) FILTER (WHERE has_window AND reorder_180d) AS reordered_180d,
       round(100 * count(*) FILTER (WHERE has_window AND reorder_180d) / nullif(count(*) FILTER (WHERE has_window), 0), 2) AS reorder_180d_pct
FROM x
GROUP BY GROUPING SETS ((customer_region, courier, on_time), (courier, on_time), (on_time))
ORDER BY region, courier, delivery;
