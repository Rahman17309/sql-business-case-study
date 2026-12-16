-- Q04 · Store productivity: FY26 net sales per square foot by format, and each store's rank within its region.
-- Grain: one row per physical store that traded in FY26.
-- Stores that traded part of the year are annualised: sales / months traded x 12 (months traded = months with a sale).
-- Techniques: RANK() and AVG() windows partitioned by region and by format; PERCENT_RANK for the company-wide position.
WITH fy26 AS (
    SELECT st.store_id, st.store_name, st.city, st.region, st.format, st.sqft,
           sum(s.realised_ex_gst) AS realised_ex_gst,
           count(DISTINCT d.month_start) AS months_traded
    FROM fact_sales s JOIN dim_store st USING (store_key) JOIN dim_date d USING (date_key)
    WHERE st.channel = 'Store' AND d.fy = 'FY26'
    GROUP BY ALL),
p AS (SELECT *, realised_ex_gst / months_traded * 12 / sqft AS sales_per_sqft FROM fy26)
SELECT store_id, store_name, city, region, format, sqft, months_traded,
       round(realised_ex_gst) AS fy26_realised,
       round(sales_per_sqft) AS annual_sales_per_sqft,
       rank() OVER (PARTITION BY region ORDER BY sales_per_sqft DESC) AS rank_in_region,
       count(*) OVER (PARTITION BY region) AS stores_in_region,
       round(avg(sales_per_sqft) OVER (PARTITION BY format)) AS format_avg_per_sqft,
       round(100 * (sales_per_sqft / avg(sales_per_sqft) OVER (PARTITION BY format) - 1), 1) AS vs_format_avg_pct,
       round(100 * percent_rank() OVER (ORDER BY sales_per_sqft), 0) AS company_percentile
FROM p
ORDER BY region, rank_in_region;
