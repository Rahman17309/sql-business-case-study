-- I6 · What did the list-price increases add, and what would they have cost if shoppers had reacted?
-- Grain: one row per list-price increase that took effect inside the data (Apr 2024 - Mar 2026).
-- For each increase: the ex-GST price before and after, the unit cost, and the realised units sold at the new price, from the
-- change date until the SKU's next price change or 31 Mar 2026. Extra margin = units x (new ex-GST price - old ex-GST price),
-- because cost does not change with the shelf price. src/impact.py adds what would have been lost at the Day 4 elasticity
-- interval (Q17: -0.42 to +0.70) so the gain is shown with its downside, not as a single number.
-- Old price = the SKU's previous price row (LAG over the effective-dated dimension), so a GST change in between is respected.
-- Techniques: LAG and LEAD over each SKU's price history, a range join of daily sales to each price's validity, QUALIFY-free filter on the window.
-- Tie-out: the 343 events Q17 studies are a subset of these rows (checked in src/impact.py).
WITH h AS (
    SELECT sku, valid_from, valid_to, reason, list_price, list_price_ex_gst,
           lag(list_price_ex_gst) OVER (PARTITION BY sku ORDER BY valid_from) AS prev_ex_gst,
           lag(list_price) OVER (PARTITION BY sku ORDER BY valid_from) AS prev_price
    FROM dim_price),
ev AS (
    SELECT h.*, p.product_key, p.category, p.brand_type, p.unit_cost
    FROM h JOIN dim_product p USING (sku)
    WHERE h.reason = 'list price change' AND h.list_price > h.prev_price
      AND h.valid_from BETWEEN DATE '2024-04-01' AND DATE '2026-03-31'),
u AS (
    SELECT e.sku, e.valid_from,
           sum(s.qty - coalesce(s.returned_qty, 0)) FILTER (WHERE s.rto_ex_gst = 0) AS realised_units,
           count(DISTINCT d.date) AS selling_days
    FROM ev e
    JOIN fact_sales s ON s.product_key = e.product_key AND s.booked_ex_gst > 0
    JOIN dim_date d ON d.date_key = s.date_key AND d.date BETWEEN e.valid_from AND least(e.valid_to, DATE '2026-03-31')
    GROUP BY ALL)
SELECT e.sku, e.category, e.brand_type, e.valid_from AS change_date, least(e.valid_to, DATE '2026-03-31') AS price_valid_to,
       date_diff('day', e.valid_from, least(e.valid_to, DATE '2026-03-31')) + 1 AS days_at_new_price,
       round(e.prev_price, 2) AS old_shelf_price, round(e.list_price, 2) AS new_shelf_price,
       round(e.list_price / e.prev_price - 1, 4) AS price_change,
       round(e.prev_ex_gst, 2) AS old_ex_gst, round(e.list_price_ex_gst, 2) AS new_ex_gst, e.unit_cost,
       coalesce(u.realised_units, 0) AS realised_units_at_new_price,
       round(coalesce(u.realised_units, 0) * (e.list_price_ex_gst - e.prev_ex_gst), 2) AS extra_margin_rs
FROM ev e LEFT JOIN u USING (sku, valid_from)
ORDER BY change_date, sku;
