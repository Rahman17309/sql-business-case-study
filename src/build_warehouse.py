"""Build HomeCo's analytics warehouse (star schema) from the clean tables, in DuckDB SQL, and test it.

Run:  python src/build_warehouse.py        (after src/clean.py; exits with an error if a warehouse test fails)

Writes data/warehouse/*.parquet and data/warehouse/tests.json.

Dimensions
  dim_date       one row per calendar day, FY24-25 and FY25-26, with Indian FY, fiscal quarter and days to Diwali
  dim_store      one row per store (23 physical, WEB, APP, MKT), with a like-for-like flag
  dim_product    one row per SKU (current attributes; cost history is not available)
  dim_customer   SCD Type 2: one row per customer per period in which city and loyalty tier were constant,
                 plus two members: 0 = guest (no loyalty number), -1 = ID not in the CRM extract
  dim_price      effective-dated GST-inclusive shelf price per SKU, with the GST rate in force and the ex-GST price
Facts
  fact_sales     one row per order line: booked, RTO-reversed, refunded and realised sales ex-GST, cost and margin
  fact_orders    one row per order: totals, coupon, the customer's order sequence number and days since previous order
  fact_payments  one row per payment event (attempt, capture or refund)
  fact_shipments one row per online shipment: delivery days and on-time flag
  fact_returns   one row per returned line, with the refund ex-GST

Assumptions (stated, tested where possible)
  * The CRM change log stores only the NEW value of a field. Loyalty tiers are earned from spend, so a customer's tier
    before their first upgrade is Silver. The tier rule (Gold at Rs 20,000 of completed spend, Platinum at Rs 60,000,
    applied two hours after the qualifying order) reproduces every logged upgrade to within a minute, and it dates the
    upgrades the CRM master shows but the change log never recorded (the master was refreshed after the log was cut).
  * A mover's city before the move is not in the CRM. It is inferred from the store city they shopped in most before the
    move; with no store orders before the move it is 'Unknown'. data/truth/city_moves.csv scores the inference.
  * Returned goods are restocked, so a returned unit's cost is recovered; RTO parcels come back unopened.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
CLEAN, WH = ROOT / "data/clean", ROOT / "data/warehouse"
DIWALI = {"FY25": "2024-10-31", "FY26": "2025-10-20"}
START, END = "2024-04-01", "2026-03-31"


def main() -> None:
    WH.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("SET threads = 1")                                   # deterministic row order in the written files
    for f in sorted(CLEAN.glob("*.parquet")):
        con.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_parquet('{f.as_posix()}')")

    # ------------------------------------------------------------------ dim_date
    con.execute(f"""
    CREATE TABLE dim_date AS
    WITH d AS (SELECT CAST(range AS DATE) AS date FROM range(DATE '{START}', DATE '{END}' + 1, INTERVAL 1 DAY)),
    f AS (SELECT *, 'FY' || (year(date + INTERVAL 9 MONTH) % 100) AS fy FROM d)
    SELECT CAST(strftime(date, '%Y%m%d') AS INTEGER) AS date_key, date,
           dayname(date) AS day_name, isodow(date) AS iso_dow, isodow(date) >= 6 AS is_weekend,
           CAST(date_trunc('month', date) AS DATE) AS month_start, strftime(date, '%b %Y') AS month_label,
           fy,
           ((month(date) + 8) % 12) + 1 AS fiscal_month,             -- April = 1
           fy || ' Q' || (((month(date) + 8) % 12) // 3 + 1) AS fiscal_quarter,
           date - CASE fy WHEN 'FY25' THEN DATE '{DIWALI["FY25"]}' ELSE DATE '{DIWALI["FY26"]}' END AS days_to_diwali
    FROM f ORDER BY date""")

    # ------------------------------------------------------------------ dim_store
    con.execute(f"""
    CREATE TABLE dim_store AS
    SELECT row_number() OVER (ORDER BY channel = 'Store' DESC, store_id) AS store_key, *,
           channel = 'Store' AND open_date <= DATE '{START}' AND close_date IS NULL AS is_lfl
    FROM stores""")

    # ------------------------------------------------------------------ dim_product
    con.execute("""
    CREATE TABLE dim_product AS
    SELECT row_number() OVER (ORDER BY sku) AS product_key, sku, product_name, category, subcategory, brand, brand_type,
           unit_cost, launch_date, discontinued_date
    FROM products""")

    # ------------------------------------------------------------------ dim_price: shelf price with the GST rate in force
    # A price period can straddle the GST cut (22 Sep 2025), so split it at the tax-rate boundaries: the overlap of two ranges.
    con.execute("""
    CREATE TABLE dim_price AS
    SELECT ph.sku, greatest(ph.valid_from, t.effective_from) AS valid_from, least(ph.valid_to, t.effective_to) AS valid_to,
           ph.list_price, t.gst_rate, round(ph.list_price / (1 + t.gst_rate), 2) AS list_price_ex_gst, ph.reason
    FROM price_history ph
    JOIN products p USING (sku)
    JOIN tax_rates t ON t.category = p.category
                    AND ph.valid_from <= t.effective_to AND t.effective_from <= ph.valid_to
    ORDER BY sku, valid_from""")

    # ------------------------------------------------------------------ dim_customer (SCD Type 2)
    con.execute("""
    CREATE TABLE chg_logged AS                         -- two merged CRM records can log the same change: keep the first
    SELECT customer_id, field, new_value, min(changed_at) AS changed_at FROM customer_changes GROUP BY ALL""")
    # The tier rule (Gold at Rs 20,000 of completed spend, Platinum at Rs 60,000) applied to the orders. Logged upgrades land
    # two hours after the qualifying order (tested below). The CRM master was refreshed after the change log was cut, so a few
    # customers show a tier the log never recorded; their upgrade time is reconstructed from the same rule.
    con.execute("""
    CREATE TABLE tier_rule AS
    WITH spend AS (
        SELECT customer_id, order_ts,
               sum(order_total) OVER (PARTITION BY customer_id ORDER BY order_ts, order_id) AS cum_spend
        FROM orders WHERE customer_id IS NOT NULL AND status IN ('DELIVERED', 'COMPLETED'))
    SELECT s.customer_id, t.tier, min(s.order_ts) + INTERVAL 2 HOUR AS rule_upgrade_at
    FROM spend s JOIN (VALUES ('Gold', 20000), ('Platinum', 60000)) t(tier, threshold) ON s.cum_spend >= t.threshold
    GROUP BY ALL""")
    con.execute("""
    CREATE TABLE chg AS
    SELECT *, 'CRM change log' AS change_source FROM chg_logged
    UNION ALL
    SELECT r.customer_id, 'loyalty_tier', r.tier, r.rule_upgrade_at, 'reconstructed from the tier rule'
    FROM tier_rule r
    JOIN customers c ON c.customer_id = r.customer_id
    JOIN (VALUES ('Silver', 0), ('Gold', 1), ('Platinum', 2)) cur(tier, rnk) ON cur.tier = c.loyalty_tier
    JOIN (VALUES ('Gold', 1), ('Platinum', 2)) need(tier, rnk) ON need.tier = r.tier AND need.rnk <= cur.rnk
    WHERE NOT EXISTS (SELECT 1 FROM chg_logged l WHERE l.customer_id = r.customer_id
                      AND l.field = 'loyalty_tier' AND l.new_value = r.tier)""")
    con.execute("""
    CREATE TABLE pre_move_city AS
    WITH first_move AS (SELECT customer_id, min(changed_at) AS moved_at FROM chg WHERE field = 'city' GROUP BY 1),
    visits AS (
        SELECT m.customer_id, s.city, count(*) AS n
        FROM first_move m
        JOIN orders o ON o.customer_id = m.customer_id AND o.order_ts < m.moved_at
        JOIN stores s ON s.store_id = o.store_id AND s.channel = 'Store'
        GROUP BY ALL)
    SELECT m.customer_id, m.moved_at, v.city AS inferred_city, coalesce(v.n, 0) AS store_orders_before_move
    FROM first_move m
    LEFT JOIN (SELECT * FROM visits QUALIFY row_number() OVER (PARTITION BY customer_id ORDER BY n DESC, city) = 1) v
           USING (customer_id)""")
    con.execute("""
    CREATE TABLE dim_customer AS
    WITH bounds AS (                                    -- a new version starts at every logged change
        SELECT customer_id, TIMESTAMP '1900-01-01' AS valid_from FROM customers
        UNION SELECT customer_id, changed_at FROM chg),
    v AS (
        SELECT customer_id, valid_from,
               coalesce(lead(valid_from) OVER (PARTITION BY customer_id ORDER BY valid_from), TIMESTAMP '9999-12-31') AS valid_to
        FROM bounds),
    tier AS (SELECT customer_id, changed_at, new_value AS tier FROM chg WHERE field = 'loyalty_tier'),
    city AS (SELECT customer_id, changed_at, new_value AS city FROM chg WHERE field = 'city'),
    x AS (
        SELECT v.customer_id, v.valid_from, v.valid_to,
               coalesce(t.tier, 'Silver') AS loyalty_tier,
               CASE WHEN ci.city IS NOT NULL THEN ci.city
                    WHEN pm.customer_id IS NOT NULL THEN coalesce(pm.inferred_city, 'Unknown')
                    ELSE c.city END AS city,
               CASE WHEN ci.city IS NOT NULL THEN 'CRM change log'
                    WHEN pm.customer_id IS NOT NULL AND pm.inferred_city IS NOT NULL THEN 'inferred from store orders'
                    WHEN pm.customer_id IS NOT NULL THEN 'unknown (moved, no store orders before the move)'
                    ELSE 'CRM current (never moved)' END AS city_source,
               c.signup_channel, c.created_at
        FROM v
        JOIN customers c USING (customer_id)
        ASOF LEFT JOIN tier t ON t.customer_id = v.customer_id AND v.valid_from >= t.changed_at
        ASOF LEFT JOIN city ci ON ci.customer_id = v.customer_id AND v.valid_from >= ci.changed_at
        LEFT JOIN pre_move_city pm ON pm.customer_id = v.customer_id)
    SELECT row_number() OVER (ORDER BY x.customer_id, x.valid_from) AS customer_sk,
           x.customer_id, x.city, cs.state, cs.region, x.loyalty_tier, x.city_source, x.signup_channel, x.created_at,
           x.valid_from, x.valid_to, x.valid_to = TIMESTAMP '9999-12-31' AS is_current,
           row_number() OVER (PARTITION BY x.customer_id ORDER BY x.valid_from) AS version
    FROM x
    LEFT JOIN (SELECT DISTINCT city, state, region FROM (
                   SELECT city, state, region FROM stores WHERE channel = 'Store'
                   UNION ALL SELECT city, any_value(state), NULL FROM customers GROUP BY city)
               QUALIFY row_number() OVER (PARTITION BY city ORDER BY region NULLS LAST) = 1) cs ON cs.city = x.city
    UNION ALL SELECT 0, 'GUEST', 'Guest', NULL, NULL, 'Guest', 'guest order (no loyalty number)', NULL, NULL,
                     TIMESTAMP '1900-01-01', TIMESTAMP '9999-12-31', TRUE, 1
    UNION ALL SELECT -1, 'NOT_IN_CRM', 'Unknown', NULL, NULL, 'Unknown', 'ID not in the CRM extract', NULL, NULL,
                     TIMESTAMP '1900-01-01', TIMESTAMP '9999-12-31', TRUE, 1
    ORDER BY customer_sk""")

    # ------------------------------------------------------------------ fact_orders
    con.execute("""
    CREATE TABLE fact_orders AS
    WITH o AS (
        SELECT o.*, c.customer_sk AS sk_asof
        FROM orders o
        ASOF LEFT JOIN (SELECT customer_id, customer_sk, valid_from FROM dim_customer WHERE customer_sk > 0) c
             ON c.customer_id = o.customer_id AND o.order_ts >= c.valid_from),
    l AS (SELECT order_id, sum(qty) AS units, sum(gross_amount) AS gross_amount, sum(discount) AS discount,
                 sum(net_amount) AS net_amount, sum(net_ex_gst) AS net_ex_gst FROM order_lines GROUP BY 1),
    seq AS (                                            -- customer order sequence over orders that became sales
        SELECT order_id,
               row_number() OVER w AS customer_order_seq,
               date_diff('day', lag(order_date) OVER w, order_date) AS days_since_prev_order
        FROM orders WHERE customer_id IS NOT NULL AND status NOT IN ('CANCELLED', 'VOIDED')
        WINDOW w AS (PARTITION BY customer_id ORDER BY order_ts, order_id))
    SELECT o.order_id, CAST(strftime(o.order_date, '%Y%m%d') AS INTEGER) AS date_key, o.order_ts, o.order_date,
           coalesce(o.sk_asof, CASE WHEN o.customer_missing_in_crm THEN -1 ELSE 0 END) AS customer_sk, o.customer_id,
           st.store_key, o.store_id, o.channel, o.status, o.payment_method, o.coupon_code,
           o.status IN ('CANCELLED', 'VOIDED') AS is_cancelled, o.status = 'RTO' AS is_rto,
           o.n_lines, l.units, l.gross_amount, l.discount, l.net_amount, l.net_ex_gst, o.shipping_fee, o.order_total,
           s.customer_order_seq, s.days_since_prev_order
    FROM o
    JOIN l USING (order_id)
    JOIN dim_store st USING (store_id)
    LEFT JOIN seq s USING (order_id)
    ORDER BY o.order_ts, o.order_id""")

    # ------------------------------------------------------------------ fact_sales (order-line grain)
    con.execute("""
    CREATE TABLE fact_sales AS
    WITH r AS (SELECT order_id, line_no, sum(return_qty) AS returned_qty, sum(refund_amount) AS refund_amount
               FROM returns GROUP BY ALL)
    SELECT l.order_id, l.line_no, fo.date_key, fo.order_ts, fo.customer_sk, fo.store_key, p.product_key, l.sku,
           fo.channel, fo.status, fo.coupon_code,
           l.qty, l.unit_price, dp.list_price AS list_price_at_order, l.discount, l.gross_amount, l.net_amount,
           l.gst_rate, l.net_ex_gst, l.gst_amount,
           round(l.qty * p.unit_cost, 2) AS cost_ex_gst,
           coalesce(r.returned_qty, 0) AS returned_qty, coalesce(r.refund_amount, 0) AS refund_amount,
           round(coalesce(r.refund_amount, 0) / (1 + l.gst_rate), 2) AS refund_ex_gst,
           -- measures: booked -> minus RTO -> minus refunds = realised (what the business kept)
           CASE WHEN fo.is_cancelled THEN 0 ELSE l.net_ex_gst END AS booked_ex_gst,
           CASE WHEN fo.is_rto THEN l.net_ex_gst ELSE 0 END AS rto_ex_gst,
           CASE WHEN fo.is_cancelled OR fo.is_rto THEN 0
                ELSE l.net_ex_gst - round(coalesce(r.refund_amount, 0) / (1 + l.gst_rate), 2) END AS realised_ex_gst,
           CASE WHEN fo.is_cancelled OR fo.is_rto THEN 0
                ELSE round((l.qty - coalesce(r.returned_qty, 0)) * p.unit_cost, 2) END AS realised_cost_ex_gst
    FROM order_lines l
    JOIN fact_orders fo USING (order_id)
    JOIN dim_product p USING (sku)
    LEFT JOIN dim_price dp ON dp.sku = l.sku AND CAST(fo.order_ts AS DATE) BETWEEN dp.valid_from AND dp.valid_to
    LEFT JOIN r USING (order_id, line_no)
    ORDER BY fo.order_ts, l.order_id, l.line_no""")
    con.execute("ALTER TABLE fact_sales ADD COLUMN realised_margin_ex_gst DOUBLE")
    con.execute("UPDATE fact_sales SET realised_margin_ex_gst = round(realised_ex_gst - realised_cost_ex_gst, 2)")

    # ------------------------------------------------------------------ the other facts
    con.execute("""
    CREATE TABLE fact_payments AS
    SELECT p.payment_id, p.order_id, CAST(strftime(p.paid_at, '%Y%m%d') AS INTEGER) AS date_key, p.paid_at,
           fo.channel, p.method, p.status, p.amount, p.gateway_ref,
           row_number() OVER (PARTITION BY p.order_id ORDER BY p.paid_at, p.payment_id) AS event_seq
    FROM payments p JOIN fact_orders fo USING (order_id) ORDER BY p.paid_at, p.payment_id""")
    con.execute("""
    CREATE TABLE fact_shipments AS
    SELECT s.awb, s.order_id, fo.date_key, fo.channel, fo.payment_method, s.courier, s.shipped_at, s.delivered_at, s.rto_at,
           s.promised_date, s.shipment_status, s.delivered_time_invalid,
           round(date_diff('minute', fo.order_ts, s.delivered_at) / 1440, 2) AS delivery_days,
           CASE WHEN s.delivered_at IS NULL THEN NULL ELSE CAST(s.delivered_at AS DATE) <= s.promised_date END AS on_time
    FROM shipments s JOIN fact_orders fo USING (order_id) ORDER BY s.shipped_at, s.awb""")
    con.execute("""
    CREATE TABLE fact_returns AS
    SELECT r.return_id, r.order_id, r.line_no, fs.product_key, r.sku, fs.channel,
           CAST(strftime(r.return_ts, '%Y%m%d') AS INTEGER) AS return_date_key, r.return_ts, fs.date_key AS order_date_key,
           r.return_qty, r.refund_amount, round(r.refund_amount / (1 + fs.gst_rate), 2) AS refund_ex_gst, r.reason,
           r.refund_qty_mismatch
    FROM returns r JOIN fact_sales fs USING (order_id, line_no) ORDER BY r.return_ts, r.return_id""")

    tables = ["dim_date", "dim_store", "dim_product", "dim_price", "dim_customer",
              "fact_sales", "fact_orders", "fact_payments", "fact_shipments", "fact_returns"]
    tests = run_tests(con)
    for t in tables:
        con.execute(f"COPY (SELECT * FROM {t}) TO '{(WH / t).as_posix()}.parquet' (FORMAT parquet, COMPRESSION zstd)")
    (WH / "tests.json").write_text(json.dumps(tests, indent=1))

    for t in tables:
        print(f"  {t:<15}{con.execute(f'SELECT count(*) FROM {t}').fetchall()[0][0]:>10,} rows")
    failed = [t for t in tests if not t["passed"]]
    print(f"\n{len(tests) - len(failed)} of {len(tests)} warehouse tests passed")
    for t in failed:
        print("  FAILED:", t["test"], t["detail"])
    if failed:
        sys.exit(1)


def run_tests(con: duckdb.DuckDBPyConnection) -> list[dict]:
    """Each test is one SQL query returning (passed BOOLEAN, detail VARCHAR)."""
    pk = {"dim_date": "date_key", "dim_store": "store_key", "dim_product": "product_key", "dim_customer": "customer_sk",
          "dim_price": "sku, valid_from", "fact_sales": "order_id, line_no", "fact_orders": "order_id",
          "fact_payments": "payment_id", "fact_shipments": "awb", "fact_returns": "return_id"}
    tests: list[tuple[str, str]] = [
        (f"{t}: primary key ({k}) unique and not null",
         f"SELECT count(*) = count(DISTINCT ({k})) AND count(*) = count(({k})), count(*) || ' rows' FROM {t}")
        for t, k in pk.items()]
    fk = [("fact_sales", "date_key", "dim_date"), ("fact_sales", "customer_sk", "dim_customer"),
          ("fact_sales", "store_key", "dim_store"), ("fact_sales", "product_key", "dim_product"),
          ("fact_orders", "date_key", "dim_date"), ("fact_orders", "customer_sk", "dim_customer"),
          ("fact_returns", "product_key", "dim_product")]
    tests += [(f"{f}.{k} -> {d}: every key found",
               f"SELECT count(*) = 0, count(*) || ' orphan rows' FROM {f} WHERE {k} NOT IN (SELECT {k} FROM {d})")
              for f, k, d in fk]
    tests += [
        ("row conservation: fact_sales = clean order_lines",
         "SELECT (SELECT count(*) FROM fact_sales) = (SELECT count(*) FROM order_lines), "
         "(SELECT count(*) FROM fact_sales) || ' vs ' || (SELECT count(*) FROM order_lines)"),
        ("row conservation: fact_orders = clean orders",
         "SELECT (SELECT count(*) FROM fact_orders) = (SELECT count(*) FROM orders), (SELECT count(*) FROM fact_orders) || ' orders'"),
        ("tie-out: fact_sales net amount = clean order_lines (to the paisa)",
         "SELECT abs((SELECT sum(net_amount) FROM fact_sales) - (SELECT sum(net_amount) FROM order_lines)) < 0.005, "
         "'Rs ' || round((SELECT sum(net_amount) FROM fact_sales), 2)"),
        ("tie-out: fact_orders lines + shipping = order total",
         "SELECT max(abs(net_amount + shipping_fee - order_total)) < 0.01, 'max diff ' || round(max(abs(net_amount + shipping_fee - order_total)), 4) FROM fact_orders"),
        ("tie-out: refunds in fact_sales = clean returns",
         "SELECT abs((SELECT sum(refund_amount) FROM fact_sales) - (SELECT sum(refund_amount) FROM returns)) < 0.005, "
         "'Rs ' || round((SELECT sum(refund_amount) FROM returns), 2)"),
        ("measures: booked - RTO - refunds = realised",
         "SELECT abs(sum(booked_ex_gst) - sum(rto_ex_gst) - sum(CASE WHEN status IN ('DELIVERED','COMPLETED') THEN refund_ex_gst ELSE 0 END)"
         " - sum(realised_ex_gst)) < 0.01, 'realised Rs ' || round(sum(realised_ex_gst), 2) FROM fact_sales"),
        ("refunds only on lines that were delivered or completed",
         "SELECT count(*) = 0, count(*) || ' lines' FROM fact_sales WHERE refund_amount > 0 AND status NOT IN ('DELIVERED','COMPLETED')"),
        ("SCD2: one current version per customer",
         "SELECT count(*) = 0, count(*) || ' customers without exactly one' FROM "
         "(SELECT customer_id FROM dim_customer GROUP BY 1 HAVING count(*) FILTER (WHERE is_current) <> 1)"),
        ("SCD2: versions contiguous (no gaps, no overlaps)",
         "SELECT count(*) = 0, count(*) || ' breaks' FROM (SELECT valid_to, lead(valid_from) OVER (PARTITION BY customer_id ORDER BY valid_from) nxt "
         "FROM dim_customer) WHERE nxt IS NOT NULL AND nxt <> valid_to"),
        ("SCD2: current version = CRM current city and tier",
         "SELECT count(*) = 0, count(*) || ' mismatches' FROM dim_customer d JOIN customers c USING (customer_id) "
         "WHERE d.is_current AND (d.city <> c.city OR d.loyalty_tier <> c.loyalty_tier)"),
        ("SCD2: every Gold/Platinum customer has an upgrade event (so 'Silver before first upgrade' holds)",
         "SELECT count(*) = 0, count(*) || ' customers' FROM customers WHERE loyalty_tier <> 'Silver' "
         "AND customer_id NOT IN (SELECT customer_id FROM chg WHERE field = 'loyalty_tier')"),
        ("tier rule reproduces every logged upgrade to within a minute",
         "SELECT count(*) FILTER (WHERE r.customer_id IS NULL OR abs(date_diff('second', r.rule_upgrade_at, l.changed_at)) >= 60) = 0, "
         "count(*) FILTER (WHERE abs(date_diff('second', r.rule_upgrade_at, l.changed_at)) < 60) || ' of ' || count(*) || ' logged upgrades' "
         "FROM chg_logged l LEFT JOIN tier_rule r ON r.customer_id = l.customer_id AND r.tier = l.new_value WHERE l.field = 'loyalty_tier'"),
        ("tier rule finds no upgrade the CRM does not show",
         "SELECT count(*) = 0, count(*) || ' upgrades' FROM tier_rule r JOIN customers c USING (customer_id) "
         "WHERE (r.tier = 'Gold' AND c.loyalty_tier = 'Silver') OR (r.tier = 'Platinum' AND c.loyalty_tier <> 'Platinum')"),
        ("SCD2: every customer order maps to exactly one version (ASOF = BETWEEN join)",
         "SELECT count(*) = 0, count(*) || ' orders differ' FROM fact_orders fo JOIN dim_customer d "
         "ON d.customer_id = fo.customer_id AND fo.order_ts >= d.valid_from AND fo.order_ts < d.valid_to "
         "WHERE fo.customer_sk > 0 AND d.customer_sk <> fo.customer_sk"),
        ("SCD2: no customer order falls to the guest or unknown member",
         "SELECT count(*) = 0, count(*) || ' orders' FROM fact_orders WHERE customer_id IS NOT NULL AND customer_sk <= 0"),
        ("price: every line has a shelf price in force on the order date",
         "SELECT count(*) = 0, count(*) || ' lines without' FROM fact_sales WHERE list_price_at_order IS NULL"),
        ("price: dim_price periods do not overlap per SKU",
         "SELECT count(*) = 0, count(*) || ' overlaps' FROM (SELECT valid_from, lag(valid_to) OVER (PARTITION BY sku ORDER BY valid_from) prev "
         "FROM dim_price) WHERE prev >= valid_from"),
        ("tax: GST rate on each line = rate in force for its category on the order date",
         "SELECT count(*) = 0, count(*) || ' lines differ' FROM fact_sales fs JOIN dim_product p USING (product_key) "
         "JOIN tax_rates t ON t.category = p.category AND CAST(fs.order_ts AS DATE) BETWEEN t.effective_from AND t.effective_to "
         "WHERE abs(fs.gst_rate - t.gst_rate) > 1e-9"),
        ("dim_date covers every order date",
         "SELECT count(*) = 0, count(*) || ' orders outside' FROM fact_orders WHERE date_key NOT IN (SELECT date_key FROM dim_date)"),
        ("order sequence: exactly one first order per customer with sales",
         "SELECT count(*) = 0, count(*) || ' customers' FROM (SELECT customer_id FROM fact_orders WHERE customer_order_seq IS NOT NULL "
         "GROUP BY 1 HAVING count(*) FILTER (WHERE customer_order_seq = 1) <> 1)"),
    ]
    out = []
    for name, q in tests:
        passed, detail = con.execute(q).fetchall()[0]
        out.append({"test": name, "passed": bool(passed), "detail": str(detail)})
    return out


if __name__ == "__main__":
    main()
