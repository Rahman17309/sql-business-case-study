-- Q10 · Omnichannel customers (store + online) vs single-channel: frequency and annual spend.
-- Grain: one row per customer segment x "all customers" / "customers with 2+ orders".
-- Annual spend = two-year realised sales / years active in the data (first order to 31 Mar 2026, at least 90 days).
-- Caveat: an omnichannel customer has at least two orders by definition, so the fair comparison is the 2+ orders row.
-- Techniques: BOOL_OR to classify customers, UNION ALL of two populations, conditional medians with quantile_cont.
WITH c AS (
    SELECT customer_id,
           bool_or(channel = 'Store') AS has_store, bool_or(channel <> 'Store') AS has_online,
           count(*) AS orders, sum(net_ex_gst) AS booked_ex_gst, min(order_date) AS first_order
    FROM fact_orders WHERE customer_sk > 0 AND NOT is_cancelled
    GROUP BY 1),
r AS (
    SELECT o.customer_id, sum(s.realised_ex_gst) AS realised_ex_gst
    FROM fact_sales s JOIN fact_orders o USING (order_id) WHERE s.customer_sk > 0 GROUP BY 1),
seg AS (
    SELECT c.*, r.realised_ex_gst,
           CASE WHEN has_store AND has_online THEN 'Omnichannel' WHEN has_store THEN 'Store only' ELSE 'Online only' END AS segment,
           greatest(date_diff('day', first_order, DATE '2026-03-31'), 90) / 365.25 AS years_active
    FROM c JOIN r USING (customer_id)),
pop AS (
    SELECT 'All customers' AS population, * FROM seg
    UNION ALL
    SELECT 'Customers with 2+ orders', * FROM seg WHERE orders >= 2)
SELECT population, segment, count(*) AS customers,
       round(100 * count(*) / sum(count(*)) OVER (PARTITION BY population), 1) AS pct_customers,
       round(100 * sum(realised_ex_gst) / sum(sum(realised_ex_gst)) OVER (PARTITION BY population), 1) AS pct_sales,
       round(avg(orders / years_active), 2) AS orders_per_year,
       round(avg(realised_ex_gst / years_active)) AS annual_spend,
       round(quantile_cont(realised_ex_gst / years_active, 0.5)) AS median_annual_spend,
       round(sum(booked_ex_gst) / sum(orders)) AS aov_ex_gst
FROM pop GROUP BY population, segment ORDER BY population, segment;
