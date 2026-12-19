-- I4 · How much of the 22 Sep 2025 GST cut did HomeCo keep as margin, by brand type, and on how many units?
-- Grain: one row per brand type x category in the four cut categories, plus a row per brand type.
-- A full pass-through leaves the ex-GST price unchanged (the shelf price falls by exactly the tax). Any rise in the ex-GST price
-- on 22 Sep is the part of the cut kept by the retailer. Rupees kept = that rise per unit x units sold at that price, counted
-- from 22 Sep 2025 until the SKU's next price change or 31 Mar 2026 (realised units: booked less returned less RTO).
-- Same SKU set and same before/after prices as Q15 (point-in-time joins on 21 and 22 Sep).
-- Techniques: two point-in-time lookups on the effective-dated price dimension, a range join of sales to each price's validity, GROUPING SETS.
-- Tie-out: SKU counts per brand type equal data/answers/q15.csv (checked in src/impact.py).
WITH px AS (
    SELECT p.sku, p.product_key, p.category, p.brand_type,
           b.list_price_ex_gst AS ex_before, a.list_price_ex_gst AS ex_after, a.valid_to AS after_valid_to
    FROM dim_product p
    JOIN dim_price b ON b.sku = p.sku AND DATE '2025-09-21' BETWEEN b.valid_from AND b.valid_to
    JOIN dim_price a ON a.sku = p.sku AND DATE '2025-09-22' BETWEEN a.valid_from AND a.valid_to
    WHERE p.category IN (SELECT category FROM tax_rates WHERE effective_from = DATE '2025-09-22' AND gst_rate = 0.05)),
units AS (
    SELECT px.sku, sum(s.qty - coalesce(s.returned_qty, 0)) FILTER (WHERE s.rto_ex_gst = 0) AS realised_units
    FROM px
    JOIN fact_sales s ON s.product_key = px.product_key AND s.booked_ex_gst > 0
    JOIN dim_date d ON d.date_key = s.date_key AND d.date BETWEEN DATE '2025-09-22' AND least(px.after_valid_to, DATE '2026-03-31')
    GROUP BY 1)
SELECT brand_type, coalesce(category, 'All four categories') AS category, count(*) AS skus,
       round(avg(ex_after - ex_before), 2) AS avg_kept_per_unit_rs,
       round(100 * avg(ex_after / ex_before - 1), 2) AS avg_ex_gst_rise_pct,
       sum(coalesce(u.realised_units, 0)) AS realised_units_at_new_price,
       round(sum((ex_after - ex_before) * coalesce(u.realised_units, 0))) AS kept_rs
FROM px LEFT JOIN units u USING (sku)
GROUP BY GROUPING SETS ((brand_type, category), (brand_type))
ORDER BY brand_type, category NULLS LAST;
