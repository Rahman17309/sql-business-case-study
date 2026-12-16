-- Q02 · How has the channel mix shifted quarter by quarter?
-- Grain: one row per fiscal quarter x channel (8 x 4).
-- Techniques: share of a total with SUM() OVER (PARTITION BY quarter); change vs the same quarter a year earlier with LAG
--             partitioned by channel and quarter number.
-- Tie-out: shares add to 100% in every quarter; realised sales add to Q01.
WITH q AS (
    SELECT d.fiscal_quarter, d.fy, right(d.fiscal_quarter, 2) AS qtr, s.channel,
           sum(s.realised_ex_gst) AS realised_ex_gst,
           count(DISTINCT s.order_id) FILTER (WHERE s.booked_ex_gst > 0) AS orders
    FROM fact_sales s JOIN dim_date d USING (date_key)
    GROUP BY ALL),
shares AS (                           -- window functions cannot be nested, so the share is computed one step earlier
    SELECT *, 100 * realised_ex_gst / sum(realised_ex_gst) OVER (PARTITION BY fiscal_quarter) AS share
    FROM q)
SELECT fiscal_quarter, channel, orders,
       round(realised_ex_gst) AS realised_ex_gst,
       round(share, 2) AS share_pct,
       round(share - lag(share) OVER same_quarter_last_year, 2) AS share_change_pp_yoy,
       round(100 * (realised_ex_gst / lag(realised_ex_gst) OVER same_quarter_last_year - 1), 1) AS sales_yoy_pct
FROM shares
WINDOW same_quarter_last_year AS (PARTITION BY channel, qtr ORDER BY fy)
ORDER BY fiscal_quarter, channel;
