-- Q23 · Sales booked vs cash captured vs refunds by month, and what is still outstanding at each month-end.
-- Grain: one row per month.
-- All in rupees including GST and shipping, because cash includes them.
-- Booked = order_total of orders that became sales. Cash = SUCCESS payments by capture date; refunds = REFUNDED by refund date.
-- Outstanding at month-end = orders delivered or completed by then (not cancelled, not RTO) whose cash had not yet been
-- captured: COD collected later and marketplace settlements in transit. Gift-card tenders are captured at the till.
-- Techniques: a month-end date spine, a range join of orders to every later month-end (an "as-of" balance), running sums.
-- Cash captured can exceed booked in a month (cancelled prepaid orders are captured, then refunded); the running ratio smooths it.
-- Tie-out: cash and refunds add to fact_payments.
WITH months AS (
    SELECT DISTINCT month_start, last_day(month_start) AS month_end FROM dim_date),
booked AS (
    SELECT d.month_start, sum(o.order_total) AS booked
    FROM fact_orders o JOIN dim_date d USING (date_key) WHERE NOT o.is_cancelled GROUP BY 1),
cash AS (
    SELECT d.month_start,
           sum(p.amount) FILTER (WHERE p.status = 'SUCCESS') AS cash_captured,
           sum(p.amount) FILTER (WHERE p.status = 'REFUNDED') AS refunds_paid
    FROM fact_payments p JOIN dim_date d ON d.date = CAST(p.paid_at AS DATE) GROUP BY 1),
first_cash AS (
    SELECT order_id, min(paid_at) AS first_capture FROM fact_payments WHERE status = 'SUCCESS' GROUP BY 1),
open_items AS (
    SELECT m.month_start, o.payment_method, o.order_total
    FROM months m
    JOIN fact_orders o ON o.order_date <= m.month_end AND NOT o.is_cancelled AND NOT o.is_rto
    LEFT JOIN first_cash f USING (order_id)
    WHERE f.first_capture IS NULL OR CAST(f.first_capture AS DATE) > m.month_end),
outstanding AS (
    SELECT month_start,
           sum(order_total) FILTER (WHERE payment_method = 'COD') AS outstanding_cod,
           sum(order_total) FILTER (WHERE payment_method = 'Marketplace') AS outstanding_marketplace,
           sum(order_total) FILTER (WHERE payment_method NOT IN ('COD', 'Marketplace')) AS outstanding_other,
           count(*) AS open_orders
    FROM open_items GROUP BY 1)
SELECT strftime(m.month_start, '%b %Y') AS month,
       round(b.booked) AS booked, round(c.cash_captured) AS cash_captured, round(c.refunds_paid) AS refunds_paid,
       round(c.cash_captured + c.refunds_paid) AS net_cash,
       round(coalesce(o.outstanding_cod, 0)) AS outstanding_cod,
       round(coalesce(o.outstanding_marketplace, 0)) AS outstanding_marketplace,
       round(coalesce(o.outstanding_other, 0)) AS outstanding_other,
       coalesce(o.open_orders, 0) AS open_orders,
       round(100 * (coalesce(o.outstanding_cod, 0) + coalesce(o.outstanding_marketplace, 0) + coalesce(o.outstanding_other, 0))
             / b.booked, 1) AS outstanding_pct_of_month_sales,
       round(sum(c.cash_captured) OVER (ORDER BY m.month_start) / sum(b.booked) OVER (ORDER BY m.month_start) * 100, 2) AS cumulative_cash_pct_of_booked
FROM months m JOIN booked b USING (month_start) JOIN cash c USING (month_start) LEFT JOIN outstanding o USING (month_start)
ORDER BY m.month_start;
