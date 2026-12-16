-- Q14 · Do customers acquired with a welcome coupon come back as often as those who paid full price?
-- Grain: one row per first-online-order type.
-- Population: customers whose first sale in the data was online (web or app) and placed by 30 Sep 2025, so everyone has
-- 180 days to return. Groups: welcome coupon (WELCOME10 / APPFIRST), a sale coupon (Diwali, Independence Day, Republic Day),
-- or full price. Repeat = any second sale in any channel within 90 / 180 days.
-- Techniques: LEAD for the next order, CASE classification, comparison of rates and of second-order value.
WITH seq AS (
    SELECT customer_id, order_id, order_date, channel, coupon_code, customer_order_seq, net_ex_gst,
           lead(order_date) OVER w AS next_date, lead(net_ex_gst) OVER w AS next_value
    FROM fact_orders WHERE customer_sk > 0 AND customer_order_seq IS NOT NULL
    WINDOW w AS (PARTITION BY customer_id ORDER BY customer_order_seq)),
f AS (
    SELECT *, CASE WHEN coupon_code IN ('WELCOME10', 'APPFIRST') THEN 'Welcome coupon'
                   WHEN coupon_code IS NOT NULL THEN 'Sale coupon'
                   ELSE 'Full price' END AS first_order_type,
              date_diff('day', order_date, next_date) AS gap
    FROM seq WHERE customer_order_seq = 1 AND channel IN ('Web', 'App') AND order_date <= DATE '2025-09-30')
SELECT first_order_type, count(*) AS customers,
       round(avg(net_ex_gst)) AS first_order_value_ex_gst,
       round(100 * avg(coalesce(gap <= 90, false)::INT), 1) AS repeat_90d_pct,
       round(100 * avg(coalesce(gap <= 180, false)::INT), 1) AS repeat_180d_pct,
       round(avg(next_value) FILTER (WHERE gap <= 180)) AS second_order_value_ex_gst
FROM f GROUP BY 1 ORDER BY customers DESC;
