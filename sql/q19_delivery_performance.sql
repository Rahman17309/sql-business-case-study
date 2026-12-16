-- Q19 · On-time delivery and delivery days (median, 90th percentile) by courier and region.
-- Grain: one row per courier x customer region (region of the customer's city at order time; "Other cities" = cities
-- without a HomeCo store), plus one row per courier.
-- Delivered shipments only; shipments with no valid delivery time are excluded and counted.
-- Techniques: SCD2 join for the region at order time, quantile_cont, GROUPING SETS, RANK within region.
WITH sh AS (
    SELECT sh.courier, coalesce(dc.region, 'Other cities') AS region, sh.delivery_days, sh.on_time, sh.delivered_at
    FROM fact_shipments sh
    JOIN fact_orders o USING (order_id)
    LEFT JOIN dim_customer dc ON dc.customer_sk = o.customer_sk AND o.customer_sk > 0
    WHERE sh.shipment_status = 'DELIVERED')
SELECT courier, coalesce(region, 'All regions') AS region,
       count(*) FILTER (WHERE delivered_at IS NOT NULL) AS shipments,
       count(*) FILTER (WHERE delivered_at IS NULL) AS no_valid_delivery_time,
       round(100 * avg(on_time::INT) FILTER (WHERE delivered_at IS NOT NULL), 1) AS on_time_pct,
       round(quantile_cont(delivery_days, 0.5) FILTER (WHERE delivered_at IS NOT NULL), 1) AS median_days,
       round(quantile_cont(delivery_days, 0.9) FILTER (WHERE delivered_at IS NOT NULL), 1) AS p90_days,
       CASE WHEN region IS NOT NULL THEN rank() OVER (PARTITION BY region
            ORDER BY avg(on_time::INT) FILTER (WHERE delivered_at IS NOT NULL) DESC) END AS on_time_rank_in_region
FROM sh
GROUP BY GROUPING SETS ((courier, region), (courier))
ORDER BY courier, region NULLS LAST;
