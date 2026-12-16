-- Q05 · Top SKUs by gross margin within each category, and how few SKUs make 80% of category margin.
-- Grain: one row per category (the SKU-level ranking is in the CTE `ranked`).
-- Margin uses the current unit cost (no cost history: a stated limitation).
-- Techniques: ROW_NUMBER within category, running SUM() OVER (... ROWS UNBOUNDED PRECEDING) for the Pareto curve,
--             arg_max to pick the top SKU, FILTER to find the first SKU that crosses 80%.
-- Tie-out: category margins add to the fact_sales total realised margin.
WITH sku AS (
    SELECT p.category, p.sku, p.product_name, p.brand_type, sum(s.realised_margin_ex_gst) AS margin
    FROM fact_sales s JOIN dim_product p USING (product_key)
    GROUP BY ALL HAVING sum(s.realised_ex_gst) > 0),
ranked AS (
    SELECT *, row_number() OVER w AS margin_rank,
           sum(margin) OVER (w ROWS UNBOUNDED PRECEDING) / sum(margin) OVER (PARTITION BY category) AS cum_share,
           count(*) OVER (PARTITION BY category) AS skus
    FROM sku WINDOW w AS (PARTITION BY category ORDER BY margin DESC, sku))
SELECT category, max(skus) AS skus_sold,
       round(sum(margin)) AS category_margin,
       min(margin_rank) FILTER (WHERE cum_share >= 0.8) AS skus_for_80pct,
       round(100 * min(margin_rank) FILTER (WHERE cum_share >= 0.8) / max(skus), 1) AS pct_of_skus_for_80pct,
       arg_max(product_name, margin) AS top_sku,
       round(100 * max(margin) / sum(margin), 1) AS top_sku_share_pct,
       round(100 * sum(margin) FILTER (WHERE margin_rank <= 5) / sum(margin), 1) AS top5_share_pct,
       round(100 * sum(margin) FILTER (WHERE brand_type = 'Private label') / sum(margin), 1) AS private_label_share_pct
FROM ranked
GROUP BY category
ORDER BY category_margin DESC;
