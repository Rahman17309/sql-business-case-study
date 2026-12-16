-- Q08 · Repeat rate within 90 / 180 / 365 days, by first-order quarter and first channel.
-- Grain: one row per first-order quarter x first channel.
-- An N-day rate is shown only for cohorts whose whole quarter ends at least N days before the end of the data (31 Mar 2026);
-- otherwise it is NULL. Without this right-censoring rule the latest cohorts would be measured on a few early customers
-- (or look worse, if the window were simply cut short). Customers who never ordered again count as "no", not as missing.
-- Techniques: LEAD over each customer's orders to get the next order date, CASE for censoring, coalesce for one-timers.
WITH seq AS (
    SELECT customer_id, order_date, channel, customer_order_seq,
           lead(order_date) OVER (PARTITION BY customer_id ORDER BY customer_order_seq) AS next_order_date
    FROM fact_orders WHERE customer_sk > 0 AND customer_order_seq IS NOT NULL),
firsts AS (
    SELECT s.customer_id, s.channel AS first_channel, d.fiscal_quarter AS first_quarter, s.order_date,
           date_diff('day', s.order_date, s.next_order_date) AS days_to_second,
           date_diff('day', max(s.order_date) OVER (PARTITION BY d.fiscal_quarter), DATE '2026-03-31') AS days_observed
    FROM seq s JOIN dim_date d ON d.date = s.order_date
    WHERE s.customer_order_seq = 1)
SELECT first_quarter, first_channel, count(*) AS customers,
       round(100 * avg(CASE WHEN days_observed >= 90  THEN coalesce(days_to_second <= 90, false)::INT  END), 1) AS repeat_90d_pct,
       round(100 * avg(CASE WHEN days_observed >= 180 THEN coalesce(days_to_second <= 180, false)::INT END), 1) AS repeat_180d_pct,
       round(100 * avg(CASE WHEN days_observed >= 365 THEN coalesce(days_to_second <= 365, false)::INT END), 1) AS repeat_365d_pct
FROM firsts
GROUP BY ALL
ORDER BY first_quarter, first_channel;
