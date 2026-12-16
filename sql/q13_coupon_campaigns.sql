-- Q13 · Coupon campaigns: discount cost, share of orders, and basket size with and without a coupon.
-- Grain: one row per coupon campaign.
-- Comparison set: orders in the same channels and dates the campaign was live, without that coupon. Basket = gross value
-- before discount, ex-GST. Discount cost is shown ex-GST (the GST on a discount is not HomeCo's cost).
-- Techniques: range join of orders to campaign windows, list_contains on the eligible-channel list, FILTER aggregates.
WITH eligible AS (
    SELECT c.coupon_code AS campaign, c.campaign_name, c.first_order_only, o.order_id, o.coupon_code, o.customer_order_seq
    FROM campaigns c
    JOIN fact_orders o ON o.order_date BETWEEN c.start_date AND c.end_date
                      AND list_contains(c.channels, o.channel)
    WHERE NOT o.is_cancelled),
lines AS (
    SELECT order_id, sum(gross_amount / (1 + gst_rate)) AS gross_ex_gst, sum(discount / (1 + gst_rate)) AS discount_ex_gst,
           sum(realised_ex_gst) AS realised_ex_gst
    FROM fact_sales GROUP BY 1)
SELECT campaign, campaign_name,
       count(*) FILTER (WHERE coupon_code = campaign) AS coupon_orders,
       count(*) AS eligible_orders,
       round(100 * count(*) FILTER (WHERE coupon_code = campaign) / count(*), 1) AS coupon_share_pct,
       round(sum(discount_ex_gst) FILTER (WHERE coupon_code = campaign)) AS discount_cost_ex_gst,
       round(100 * sum(discount_ex_gst) FILTER (WHERE coupon_code = campaign)
             / sum(gross_ex_gst) FILTER (WHERE coupon_code = campaign), 1) AS effective_discount_pct,
       round(avg(gross_ex_gst) FILTER (WHERE coupon_code = campaign)) AS basket_with_coupon,
       round(avg(gross_ex_gst) FILTER (WHERE coupon_code IS DISTINCT FROM campaign)) AS basket_without_coupon,
       round(100 * (avg(gross_ex_gst) FILTER (WHERE coupon_code = campaign)
                    / avg(gross_ex_gst) FILTER (WHERE coupon_code IS DISTINCT FROM campaign) - 1), 1) AS basket_diff_pct
FROM eligible JOIN lines USING (order_id)
GROUP BY ALL
ORDER BY min(campaign_name LIKE 'First%'), discount_cost_ex_gst DESC;
