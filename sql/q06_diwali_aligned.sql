-- Q06 · Diwali 2024 vs Diwali 2025, aligned by days to Diwali rather than by calendar date.
-- Grain: one row per day from 60 days before to 30 days after Diwali, per FY (Diwali: 31 Oct 2024, 20 Oct 2025).
-- Measure: booked sales ex-GST (the demand signal; refunds land weeks later and would blur the shape).
-- Baseline: average daily booked sales 63 to 43 days before Diwali, a stretch with no sale campaign (same as notebook 02).
-- Techniques: centred 7-day moving average (AVG() OVER ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING), index to a baseline
--             computed in its own CTE, and the festival window total with a running sum.
WITH daily AS (
    SELECT d.fy, d.days_to_diwali, d.date, coalesce(sum(s.booked_ex_gst), 0) AS booked
    FROM dim_date d LEFT JOIN fact_sales s USING (date_key)
    WHERE d.days_to_diwali BETWEEN -63 AND 33
    GROUP BY ALL),
base AS (SELECT fy, avg(booked) AS baseline FROM daily WHERE days_to_diwali BETWEEN -63 AND -43 GROUP BY 1),
smooth AS (
    SELECT d.*, avg(booked) OVER (PARTITION BY fy ORDER BY days_to_diwali ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING) AS ma7
    FROM daily d)
SELECT s.fy, s.days_to_diwali, s.date, round(s.booked) AS booked,
       round(s.booked / b.baseline, 2) AS index_day,
       round(s.ma7 / b.baseline, 2) AS index_7d,
       round(sum(s.booked) FILTER (WHERE s.days_to_diwali BETWEEN -21 AND 7)
             OVER (PARTITION BY s.fy ORDER BY s.days_to_diwali ROWS UNBOUNDED PRECEDING)) AS festival_window_to_date
FROM smooth s JOIN base b USING (fy)
WHERE s.days_to_diwali BETWEEN -60 AND 30
ORDER BY s.fy, s.days_to_diwali;
