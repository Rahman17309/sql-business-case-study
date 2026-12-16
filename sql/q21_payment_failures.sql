-- Q21 · Payment failure rate by method and channel; how many orders succeed after a failed attempt?
-- Grain: one row per method x channel for web and app prepaid methods (store tenders, COD and marketplace settlements
-- have no failed attempts in the gateway feed).
-- Failure rate = FAILED attempts / (FAILED + SUCCESS) payment events. Recovery = orders with a failure that later have a
-- SUCCESS capture (event_seq after the failure); the rest were cancelled or never paid.
-- Techniques: per-order flags with BOOL_OR and MIN(...) FILTER on event order, then aggregation by method and channel.
WITH ev AS (
    SELECT order_id, channel, method, status, event_seq, paid_at
    FROM fact_payments WHERE status IN ('SUCCESS', 'FAILED') AND method IN ('Card', 'UPI', 'Wallet', 'NetBanking') AND channel IN ('Web', 'App')),
per_order AS (
    SELECT order_id, channel, arg_min(method, event_seq) AS method,
           count(*) FILTER (WHERE status = 'FAILED') AS failures,
           min(event_seq) FILTER (WHERE status = 'FAILED') AS first_fail,
           max(event_seq) FILTER (WHERE status = 'SUCCESS') AS last_success,
           date_diff('second', min(paid_at) FILTER (WHERE status = 'FAILED'), max(paid_at) FILTER (WHERE status = 'SUCCESS')) AS secs_to_recover
    FROM ev GROUP BY 1, 2),
by_method AS (
    SELECT channel, method,
           count(*) FILTER (WHERE status = 'FAILED') AS failed_attempts,
           count(*) AS attempts
    FROM ev GROUP BY 1, 2)
SELECT m.channel, m.method, m.attempts, m.failed_attempts,
       round(100 * m.failed_attempts / m.attempts, 2) AS failure_rate_pct,
       count(*) FILTER (WHERE p.failures > 0) AS orders_with_failure,
       count(*) FILTER (WHERE p.failures > 0 AND p.last_success > p.first_fail) AS recovered_orders,
       round(100 * count(*) FILTER (WHERE p.failures > 0 AND p.last_success > p.first_fail)
             / nullif(count(*) FILTER (WHERE p.failures > 0), 0), 1) AS recovery_pct,
       quantile_cont(p.secs_to_recover, 0.5) FILTER (WHERE p.failures > 0 AND p.last_success > p.first_fail) AS median_secs_to_recover
FROM by_method m JOIN per_order p ON p.channel = m.channel AND p.method = m.method
GROUP BY ALL
ORDER BY m.channel, failure_rate_pct DESC;
