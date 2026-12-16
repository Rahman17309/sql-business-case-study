-- Q03 · Like-for-like growth: stores open for all 24 months vs stores opened or closed, vs online.
-- Grain: one row per store group (LFL stores, new stores, closed store, online channels) plus a total.
-- LFL definition (dim_store.is_lfl): a physical store open before 1 Apr 2024 and never closed. A store opened in FY25 has a
-- partial base year, so its "growth" is mostly calendar effect and is shown apart.
-- Techniques: CASE grouping, conditional aggregation with FILTER, GROUPING SETS for the total row.
-- Tie-out: the total row equals the FY totals of Q01.
WITH s AS (
    SELECT CASE WHEN st.channel <> 'Store' THEN '4 Online (web, app, marketplace)'
                WHEN st.is_lfl THEN '1 Like-for-like stores'
                WHEN st.close_date IS NOT NULL THEN '3 Closed in the period'
                ELSE '2 Opened in the period' END AS store_group,
           st.store_id, d.fy, s.realised_ex_gst
    FROM fact_sales s JOIN dim_store st USING (store_key) JOIN dim_date d USING (date_key))
SELECT coalesce(store_group, '5 Total') AS store_group,
       count(DISTINCT store_id) AS stores,
       round(sum(realised_ex_gst) FILTER (WHERE fy = 'FY25')) AS fy25_realised,
       round(sum(realised_ex_gst) FILTER (WHERE fy = 'FY26')) AS fy26_realised,
       round(100 * (sum(realised_ex_gst) FILTER (WHERE fy = 'FY26') / sum(realised_ex_gst) FILTER (WHERE fy = 'FY25') - 1), 1) AS growth_pct,
       round(sum(realised_ex_gst) FILTER (WHERE fy = 'FY26') - sum(realised_ex_gst) FILTER (WHERE fy = 'FY25')) AS growth_rs
FROM s
GROUP BY GROUPING SETS ((store_group), ())
ORDER BY store_group;
