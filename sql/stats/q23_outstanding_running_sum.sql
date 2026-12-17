-- Q23 rewrite · Outstanding at each month-end as a running sum of events, instead of a range join to a month-end spine.
-- Grain: one row per month (outstanding columns only).
-- Q23 joins every order to every month-end on or after it (order_date <= month_end) and then filters to the orders still
-- unpaid: 24 month-ends x up to 124k orders, about 1.3 million intermediate rows. The same balance is a running total of
-- events: +order_total in the month the order is placed, -order_total in the month its first capture arrives. Summing the
-- events up to each month-end gives what is still open. src/profile_queries.py requires identical output to Q23.
-- Techniques: UNION ALL of signed events, SUM() OVER (ORDER BY month) for a running balance, FILTER by payment method.
WITH months AS (
    SELECT DISTINCT month_start, last_day(month_start) AS month_end FROM dim_date),
first_cash AS (
    SELECT order_id, min(paid_at) AS first_capture FROM fact_payments WHERE status = 'SUCCESS' GROUP BY 1),
ev AS (
    SELECT date_trunc('month', o.order_date) AS month_start, o.payment_method, o.order_total AS amount, 1 AS n
    FROM fact_orders o WHERE NOT o.is_cancelled AND NOT o.is_rto
    UNION ALL
    SELECT date_trunc('month', CAST(f.first_capture AS DATE)), o.payment_method, -o.order_total, -1
    FROM fact_orders o JOIN first_cash f USING (order_id)
    WHERE NOT o.is_cancelled AND NOT o.is_rto),
monthly AS (
    SELECT m.month_start,
           coalesce(sum(e.amount) FILTER (WHERE e.payment_method = 'COD'), 0) AS cod,
           coalesce(sum(e.amount) FILTER (WHERE e.payment_method = 'Marketplace'), 0) AS mkt,
           coalesce(sum(e.amount) FILTER (WHERE e.payment_method NOT IN ('COD', 'Marketplace')), 0) AS other,
           coalesce(sum(e.n), 0) AS n
    FROM months m LEFT JOIN ev e USING (month_start) GROUP BY 1)
SELECT strftime(month_start, '%b %Y') AS month,
       round(sum(cod) OVER w) AS outstanding_cod,
       round(sum(mkt) OVER w) AS outstanding_marketplace,
       round(sum(other) OVER w) AS outstanding_other,
       sum(n) OVER w AS open_orders
FROM monthly
WINDOW w AS (ORDER BY month_start ROWS UNBOUNDED PRECEDING)
ORDER BY month_start;
