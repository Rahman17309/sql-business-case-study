-- Q17 · Units sold in the 30 days before and after a list-price increase.
-- Grain: one row per size band of increase (under 7%, 7-9%, 10% and over), plus all increases.
-- Events: list-price increases (reason 'list price change', higher price) with 30 clean days on each side: no other price
-- change for the SKU within 30 days, and both windows inside the data. Each SKU's change is compared with the change in
-- units of the other SKUs in its category over the same 60 days (a control for season, Diwali and the GST cut).
-- Expected units after = SKU units before x (category units after / category units before). Net change = actual / expected - 1,
-- pooled over events (no per-event ratios: filtering or averaging ratios of small counts selects on the "before" window
-- and manufactures a drop through regression to the mean). Elasticity = net change / average price change.
-- Techniques: LAG/LEAD on the price history, a range join of events to daily sales, a ratio-of-sums control, GROUPING SETS.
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
    SELECT e.sku, e.change_date, e.price_change,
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
SELECT coalesce(band, '4 All increases') AS price_increase, count(*) AS events,
       round(100 * avg(price_change), 1) AS avg_increase_pct,
       sum(before_units) AS units_before, sum(after_units) AS units_after,
       round(100 * (sum(after_units) / sum(before_units) - 1), 1) AS raw_change_pct,
       round(100 * (sum(cat_after) / sum(cat_before) - 1), 1) AS category_change_pct,
       round(sum(expected_after)) AS expected_after,
       round(100 * (sum(after_units) / sum(expected_after) - 1), 1) AS net_change_pct,
       round((sum(after_units) / sum(expected_after) - 1) / avg(price_change), 2) AS implied_elasticity
FROM r
GROUP BY GROUPING SETS ((band), ())
ORDER BY price_increase;
