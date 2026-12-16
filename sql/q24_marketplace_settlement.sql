-- Q24 · Marketplace settlement lag: days from delivery to cash.
-- Grain: one row per fiscal quarter of delivery, plus a total row.
-- Lag = settlement date (marketplace SUCCESS payment) - delivery date. Also order-to-cash (order date to settlement), and the
-- average cash in transit: settled value x average lag / days in the quarter (Little's law).
-- Techniques: join of the shipment and payment facts at order grain, quantile_cont, histogram by weekday, GROUPING SETS.
WITH m AS (
    SELECT o.order_id, o.order_date, CAST(sh.delivered_at AS DATE) AS delivered, CAST(p.paid_at AS DATE) AS settled, p.amount
    FROM fact_orders o
    JOIN fact_shipments sh USING (order_id)
    JOIN fact_payments p ON p.order_id = o.order_id AND p.method = 'Marketplace' AND p.status = 'SUCCESS'
    WHERE o.channel = 'Marketplace' AND sh.delivered_at IS NOT NULL),
l AS (
    SELECT m.*, d.fiscal_quarter, date_diff('day', delivered, settled) AS lag_days, date_diff('day', order_date, settled) AS o2c_days,
           dayname(settled) AS settle_day
    FROM m JOIN dim_date d ON d.date = m.delivered),
usual AS (SELECT mode(settle_day) AS usual_day FROM l)
SELECT coalesce(fiscal_quarter, 'All') AS delivery_quarter, count(*) AS orders, round(sum(amount)) AS settled_rs,
       round(avg(lag_days), 1) AS avg_lag_days, quantile_cont(lag_days, 0.5) AS median_lag_days,
       quantile_cont(lag_days, 0.9) AS p90_lag_days, max(lag_days) AS max_lag_days,
       round(avg(o2c_days), 1) AS avg_order_to_cash_days,
       any_value(u.usual_day) AS usual_settlement_day,
       round(100 * avg((settle_day = u.usual_day)::INT), 1) AS pct_on_usual_day,
       round(sum(amount) * avg(lag_days) / (max(delivered) - min(delivered) + 1)) AS avg_cash_in_transit_rs
FROM l CROSS JOIN usual u
GROUP BY GROUPING SETS ((fiscal_quarter), ())
ORDER BY delivery_quarter;
