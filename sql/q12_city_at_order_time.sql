-- Q12 · Sales by the city a customer lived in at order time vs their current city: how much moves?
-- Grain: one row per city.
-- Order-time city comes from the SCD2 version the order joined to (fact_sales.customer_sk); current city from the
-- customer's is_current version. Sales whose order-time city is Unknown (movers with no store orders before the move)
-- are shown as their own row.
-- Techniques: two joins to the same dimension (role-playing), FULL OUTER JOIN of two aggregates, net flow per city.
-- Tie-out: both columns add to the same total (sales only move between cities, they are not created).
WITH s AS (
    SELECT oc.city AS city_then, cc.city AS city_now, s.realised_ex_gst
    FROM fact_sales s
    JOIN dim_customer oc ON oc.customer_sk = s.customer_sk
    JOIN dim_customer cc ON cc.customer_id = oc.customer_id AND cc.is_current
    WHERE s.customer_sk > 0),
a AS (SELECT city_then AS city, sum(realised_ex_gst) AS sales_then FROM s GROUP BY 1),
b AS (SELECT city_now AS city, sum(realised_ex_gst) AS sales_now FROM s GROUP BY 1),
moved AS (SELECT sum(realised_ex_gst) FILTER (WHERE city_then IS DISTINCT FROM city_now) AS moved, sum(realised_ex_gst) AS total FROM s)
SELECT coalesce(a.city, b.city) AS city,
       round(coalesce(a.sales_then, 0)) AS sales_order_time_city,
       round(coalesce(b.sales_now, 0)) AS sales_current_city,
       round(coalesce(b.sales_now, 0) - coalesce(a.sales_then, 0)) AS current_minus_order_time,
       round(100 * (coalesce(b.sales_now, 0) / nullif(a.sales_then, 0) - 1), 1) AS misstatement_pct,
       round(100 * (SELECT moved / total FROM moved), 2) AS pct_customer_sales_in_another_city
FROM a FULL OUTER JOIN b ON a.city = b.city
ORDER BY sales_order_time_city DESC;
