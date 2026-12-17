-- S3 · One row per list-price increase (the events behind Q17), for interval estimates.
-- Grain: one row per price-increase event (SKU x change date).
-- Q17 pools 343 events into one ratio: actual units after / expected units after - 1, where expected = the SKU's units before x
-- its category's change over the same 60 days. A pooled ratio has no textbook standard error, so src/validate_stats.py
-- bootstraps it: resample SKUs (a SKU with two increases moves together), recompute the pooled ratio, repeat.
-- Event rules, windows and the category control are copied from Q17 unchanged; only the final SELECT differs.
-- Tie-out: summed over events, units and expected units equal the "All increases" row of q17.csv (checked in src/validate_stats.py).
-- Techniques: LAG/LEAD on the price history, a range join of events to daily sales, FILTER aggregates.
WITH ev AS (
    SELECT sku, valid_from AS change_date, list_price, prev_price,
           list_price / prev_price - 1 AS price_change,
           lag(valid_from) OVER (PARTITION BY sku ORDER BY valid_from) AS prev_change,
           lead(valid_from) OVER (PARTITION BY sku ORDER BY valid_from) AS next_change
    FROM price_history),
events AS (
    SELECT e.*, p.category FROM ev e JOIN dim_product p USING (sku)
    JOIN price_history ph ON ph.sku = e.sku AND ph.valid_from = e.change_date AND ph.reason = 'list price change'
    WHERE e.price_change > 0
      AND e.change_date BETWEEN DATE '2024-05-01' AND DATE '2026-03-01'
      AND (e.prev_change IS NULL OR e.prev_change <= e.change_date - 30)
      AND (e.next_change IS NULL OR e.next_change >= e.change_date + 30)),
daily AS (
    SELECT s.sku, p.category, d.date, sum(s.qty) AS units
    FROM fact_sales s JOIN dim_date d USING (date_key) JOIN dim_product p USING (product_key)
    WHERE s.booked_ex_gst > 0 GROUP BY ALL),
w AS (
    SELECT e.sku, e.category, e.change_date, e.price_change,
           sum(x.units) FILTER (WHERE x.sku = e.sku AND x.date <  e.change_date) AS sku_before,
           sum(x.units) FILTER (WHERE x.sku = e.sku AND x.date >= e.change_date) AS sku_after,
           sum(x.units) FILTER (WHERE x.sku <> e.sku AND x.date <  e.change_date) AS cat_before,
           sum(x.units) FILTER (WHERE x.sku <> e.sku AND x.date >= e.change_date) AS cat_after
    FROM events e JOIN daily x ON x.category = e.category
                              AND x.date BETWEEN e.change_date - 30 AND e.change_date + 29
    GROUP BY ALL),
r AS (
    SELECT *, coalesce(sku_before, 0) AS before_units, coalesce(sku_after, 0) AS after_units,
           coalesce(sku_before, 0) * cat_after / cat_before AS expected_after,
           CASE WHEN price_change < 0.065 THEN '1 under 7%' WHEN price_change < 0.095 THEN '2 7-9%' ELSE '3 10% and over' END AS band
    FROM w)
SELECT sku, category, change_date, price_change, band, before_units, after_units, cat_before, cat_after, expected_after
FROM r
ORDER BY change_date, sku;
