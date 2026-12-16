-- Q09 · Concentration: what share of sales comes from the top 10% of customers?
-- Grain: one row per spend decile (1 = top 10%) over the two years.
-- Customers are all identified customers with a sale (including a few whose purchases were fully refunded, as in notebook 02);
-- guests are excluded (they are 51.6% of store sales).
-- Techniques: NTILE(10), share of total with SUM() OVER (), cumulative share with a running window.
WITH c AS (
    SELECT o.customer_id, sum(s.realised_ex_gst) AS realised_ex_gst, count(DISTINCT s.order_id) AS orders
    FROM fact_sales s JOIN fact_orders o USING (order_id)
    WHERE s.customer_sk > 0
    GROUP BY 1),
d AS (SELECT *, ntile(10) OVER (ORDER BY realised_ex_gst DESC, customer_id) AS decile FROM c)
SELECT decile, count(*) AS customers,
       round(sum(realised_ex_gst)) AS realised_ex_gst,
       round(100 * sum(realised_ex_gst) / sum(sum(realised_ex_gst)) OVER (), 1) AS share_pct,
       round(100 * sum(sum(realised_ex_gst)) OVER (ORDER BY decile) / sum(sum(realised_ex_gst)) OVER (), 1) AS cumulative_share_pct,
       round(avg(orders), 2) AS avg_orders,
       round(min(realised_ex_gst)) AS min_spend, round(max(realised_ex_gst)) AS max_spend
FROM d
GROUP BY decile ORDER BY decile;
