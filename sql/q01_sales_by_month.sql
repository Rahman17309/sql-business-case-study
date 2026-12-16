-- Q01 · Net sales, orders and average order value by month; FY26 growth over FY25
-- Grain: one row per calendar month (24 rows).
-- Measures: booked = what the e-commerce team counts; realised = booked − RTO − refunds (what finance reports). All ex-GST.
-- Techniques: CTE per grain (aggregate lines and orders separately, then join), LAG over the fiscal month for year-on-year,
--             a running FY total with SUM() OVER (PARTITION BY fy ORDER BY month).
-- Tie-out: sum(realised_ex_gst) = fact_sales total; sum(orders) = non-cancelled orders in fact_orders.
WITH lines AS (                       -- line grain -> month
    SELECT d.month_start, d.fy, d.fiscal_month,
           sum(s.booked_ex_gst)   AS booked_ex_gst,
           sum(s.realised_ex_gst) AS realised_ex_gst,
           sum(s.realised_margin_ex_gst) AS margin_ex_gst
    FROM fact_sales s JOIN dim_date d USING (date_key)
    GROUP BY ALL),
orders AS (                           -- order grain -> month (never count orders from the line table)
    SELECT d.month_start, count(*) AS orders
    FROM fact_orders o JOIN dim_date d USING (date_key)
    WHERE NOT o.is_cancelled
    GROUP BY 1)
SELECT strftime(l.month_start, '%b %Y') AS month, l.fy, l.fiscal_month,
       o.orders,
       round(l.booked_ex_gst)   AS booked_ex_gst,
       round(l.realised_ex_gst) AS realised_ex_gst,
       round(l.booked_ex_gst / o.orders) AS aov_booked_ex_gst,
       round(100 * l.margin_ex_gst / l.realised_ex_gst, 1) AS margin_pct,
       round(100 * (l.realised_ex_gst / lag(l.realised_ex_gst) OVER same_month_last_year - 1), 1) AS realised_yoy_pct,
       round(100 * (o.orders / lag(o.orders) OVER same_month_last_year - 1), 1) AS orders_yoy_pct,
       round(sum(l.realised_ex_gst) OVER fy_to_date) AS realised_fy_to_date
FROM lines l JOIN orders o USING (month_start)
WINDOW same_month_last_year AS (PARTITION BY l.fiscal_month ORDER BY l.fy),
       fy_to_date AS (PARTITION BY l.fy ORDER BY l.month_start)
ORDER BY l.month_start;
