-- Q07 · New vs returning customers' share of sales each month.
-- Grain: one row per month.
-- New = the customer's first sale in the data (fact_orders.customer_order_seq = 1). The data starts on 1 Apr 2024, so a
-- loyal customer's first order in April 2024 also counts as "new" (left-censoring): the early months overstate new
-- customers, and only the later months are a fair read. Guests and IDs missing from the CRM are excluded.
-- Techniques: join an order-level flag onto line-level sales, conditional aggregation, running count of known customers.
WITH o AS (
    SELECT order_id, customer_id, customer_order_seq = 1 AS is_first
    FROM fact_orders WHERE customer_sk > 0 AND customer_order_seq IS NOT NULL),
m AS (
    SELECT d.month_start, d.fy,
           count(DISTINCT o.customer_id) FILTER (WHERE o.is_first) AS new_customers,
           count(DISTINCT o.customer_id) FILTER (WHERE NOT o.is_first) AS returning_customers,
           sum(s.realised_ex_gst) FILTER (WHERE o.is_first) AS new_sales,
           sum(s.realised_ex_gst) FILTER (WHERE NOT o.is_first) AS returning_sales
    FROM fact_sales s JOIN o USING (order_id) JOIN dim_date d USING (date_key)
    GROUP BY ALL)
SELECT strftime(month_start, '%b %Y') AS month, fy, new_customers, returning_customers,
       round(new_sales) AS new_sales, round(returning_sales) AS returning_sales,
       round(100 * returning_sales / (new_sales + returning_sales), 1) AS returning_share_pct,
       sum(new_customers) OVER (ORDER BY month_start) AS customers_seen_to_date
FROM m ORDER BY month_start;
