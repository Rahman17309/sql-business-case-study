-- Q15 · GST on four categories was cut from 12% to 5% on 22 Sep 2025. How much of the cut reached shelf prices, by brand type?
-- Grain: one row per brand type x category (plus a row per brand type for all four categories).
-- Full pass-through: the GST-inclusive shelf price falls by 1 - 1.05/1.12 = 6.25%. Pass-through = actual fall / 6.25%.
-- Price before = list price in force on 21 Sep 2025; after = on 22 Sep 2025 (effective-dated dim_price, BETWEEN join).
-- SKUs that were not on sale on both days are excluded.
-- Techniques: two point-in-time lookups on an SCD-style price table, GROUPING SETS, FILTER for the full / none / partial split.
WITH px AS (
    SELECT p.sku, p.category, p.brand_type,
           b.list_price AS price_before, a.list_price AS price_after, a.list_price_ex_gst - b.list_price_ex_gst AS ex_gst_change
    FROM dim_product p
    JOIN dim_price b ON b.sku = p.sku AND DATE '2025-09-21' BETWEEN b.valid_from AND b.valid_to
    JOIN dim_price a ON a.sku = p.sku AND DATE '2025-09-22' BETWEEN a.valid_from AND a.valid_to
    WHERE p.category IN (SELECT category FROM tax_rates WHERE effective_from = DATE '2025-09-22' AND gst_rate = 0.05)),
pt AS (SELECT *, (1 - price_after / price_before) / (1 - 1.05 / 1.12) AS pass_through FROM px)
SELECT brand_type, coalesce(category, 'All four categories') AS category, count(*) AS skus,
       round(100 * avg(pass_through), 1) AS avg_pass_through_pct,
       round(100 * quantile_cont(pass_through, 0.5), 1) AS median_pass_through_pct,
       round(100 * avg((pass_through >= 0.95)::INT), 1) AS pct_skus_full,
       round(100 * avg((pass_through < 0.05)::INT), 1) AS pct_skus_none,
       round(100 * avg(1 - price_after / price_before), 2) AS avg_shelf_price_cut_pct
FROM pt
GROUP BY GROUPING SETS ((brand_type, category), (brand_type))
ORDER BY brand_type, category NULLS LAST;
