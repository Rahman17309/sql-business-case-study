"""Staging and cleaning: raw source extracts -> typed, de-duplicated, validated clean tables.

Every rule runs as DuckDB SQL, is logged with the rows (and rupees) it touches, and either fixes,
flags or quarantines. Nothing is deleted silently: dropped rows are counted in the DQ log and
removed records go to data/clean/quarantine.parquet with the rule that removed them.

Outputs (data/clean/):
  customers, customer_xref, customer_changes, products, price_history, tax_rates, stores, campaigns,
  orders, order_lines, payments, shipments, returns   (Parquet)
  quarantine.parquet, dq_log.csv, validation.json

This script never reads data/truth/ (the generator's answer key); notebook 01 uses it to score
the pipeline afterwards.

Run:  python src/clean.py          (exits 1 if any validation check fails)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("DATA_DIR", ROOT / "data"))
RAW, CLEAN = DATA / "raw", DATA / "clean"
WINDOW = ("2024-04-01", "2026-03-31")
TOL_INR = 1.00                      # header vs line totals and payment vs order: differences up to Rs 1 are rounding

# Business decisions, not data: spellings and old names mapped to one city.
# Secunderabad is Hyderabad's twin city and shares its stores, so it is reported as Hyderabad.
CITY_ALIASES = {"bangalore": "Bengaluru", "gurgaon": "Gurugram", "bombay": "Mumbai", "calcutta": "Kolkata",
                "secunderabad": "Hyderabad", "hyd": "Hyderabad", "madras": "Chennai", "new delhi": "Delhi",
                "vizag": "Visakhapatnam", "mysore": "Mysuru", "cochin": "Kochi"}
CHANNEL_ALIASES = {"store": "Store", "pos": "Store", "retail store": "Store", "web": "Web", "website": "Web",
                   "app": "App", "mobile app": "App", "android": "App", "ios": "App",
                   "marketplace": "Marketplace", "mkt": "Marketplace"}
TIER_RANK = {"Silver": 1, "Gold": 2, "Platinum": 3}

LOG: list[dict] = []
CHECKS: list[dict] = []


def q(con: duckdb.DuckDBPyConnection, sql: str):
    return con.execute(sql).fetchall()[0][0]


def log(rule_id: str, table: str, rule: str, rows: int, action: str, inr: float | None = None) -> None:
    LOG.append({"rule_id": rule_id, "table": table, "rule": rule, "rows": int(rows), "action": action,
                "inr": None if inr is None else round(float(inr), 2)})
    money = "" if inr is None else f"  Rs {inr:,.2f}"
    print(f"  {rule_id:<5} {table:<16} {rows:>7,}  {action:<11} {rule}{money}")


def check(name: str, ok: bool, detail: str) -> None:
    CHECKS.append({"check": name, "passed": bool(ok), "detail": detail})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def quarantine(con, table: str, key_sql: str, from_sql: str, rule_id: str, detail_sql: str = "NULL") -> int:
    n = q(con, f"SELECT count(*) FROM {from_sql}")
    con.execute(f"INSERT INTO quarantine SELECT '{table}', {key_sql}, '{rule_id}', CAST({detail_sql} AS VARCHAR) FROM {from_sql}")
    return n


def main() -> int:
    CLEAN.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("SET threads = 1")                       # deterministic row order and float sums
    for name in ["customers", "customer_changes", "products", "price_history", "tax_rates", "stores", "campaigns",
                 "orders", "order_items", "payments", "shipments", "returns"]:
        con.execute(f"""CREATE TABLE raw_{name} AS
            SELECT row_number() OVER () AS _row, * FROM read_csv('{(RAW / name).as_posix()}.csv', header = true, all_varchar = true)""")
    con.execute("CREATE TABLE quarantine (source_table VARCHAR, source_key VARCHAR, rule_id VARCHAR, detail VARCHAR)")
    raw_rows = {t: q(con, f"SELECT count(*) FROM raw_{t}") for t in
                ["customers", "products", "price_history", "orders", "order_items", "payments", "shipments", "returns"]}
    con.register("city_alias", pd.DataFrame({"alias": list(CITY_ALIASES), "city": list(CITY_ALIASES.values())}))
    con.register("channel_alias", pd.DataFrame({"alias": list(CHANNEL_ALIASES), "channel": list(CHANNEL_ALIASES.values())}))
    con.register("tier_rank", pd.DataFrame({"tier": list(TIER_RANK), "rnk": list(TIER_RANK.values())}))

    # ------------------------------------------------------------------ reference tables
    print("reference tables")
    con.execute("""CREATE TABLE stores AS SELECT store_id, store_name, city, state, region, format, CAST(sqft AS INTEGER) AS sqft,
                   CAST(open_date AS DATE) AS open_date, CAST(close_date AS DATE) AS close_date, channel FROM raw_stores""")
    con.execute("""CREATE TABLE campaigns AS SELECT coupon_code, campaign_name, CAST(start_date AS DATE) AS start_date,
                   CAST(end_date AS DATE) AS end_date, CAST(discount_pct AS DOUBLE) AS discount_pct, CAST(max_discount AS DOUBLE) AS max_discount,
                   string_split(channels, '|') AS channels, first_order_only = '1' AS first_order_only FROM raw_campaigns""")
    con.execute("""CREATE TABLE tax_rates AS SELECT category, CAST(gst_rate AS DOUBLE) AS gst_rate, CAST(effective_from AS DATE) AS effective_from,
                   coalesce(CAST(effective_to AS DATE), DATE '9999-12-31') AS effective_to FROM raw_tax_rates""")

    # products: one canonical spelling per category (the most common raw spelling of each normalised key)
    con.execute("""CREATE TABLE stg_products AS
        SELECT *, rtrim(regexp_replace(lower(strip_accents(trim(category))), '(and|[^a-z])', '', 'g'), 's') AS cat_key
        FROM raw_products""")
    con.execute("""CREATE TABLE cat_map AS
        SELECT cat_key, mode(trim(category)) AS category FROM stg_products GROUP BY cat_key""")
    n = q(con, "SELECT count(*) FROM stg_products s JOIN cat_map m USING (cat_key) WHERE s.category <> m.category")
    log("P1", "products", "category spelling standardised (case, spaces, '&'/'and', accents)", n, "fixed")
    n = quarantine(con, "products", "sku", """(SELECT * FROM stg_products QUALIFY row_number() OVER
                   (PARTITION BY upper(trim(sku)) ORDER BY updated_at DESC) > 1)""", "P2", "'stale row, updated_at ' || updated_at")
    log("P2", "products", "duplicate SKU rows: kept the latest updated_at", n, "quarantined")
    con.execute("""CREATE TABLE products AS
        SELECT upper(trim(sku)) AS sku, trim(product_name) AS product_name, m.category, trim(subcategory) AS subcategory,
               brand, brand_type, CAST(unit_cost AS DOUBLE) AS unit_cost, CAST(launch_date AS DATE) AS launch_date,
               CAST(discontinued_date AS DATE) AS discontinued_date
        FROM stg_products s JOIN cat_map m USING (cat_key)
        QUALIFY row_number() OVER (PARTITION BY upper(trim(sku)) ORDER BY updated_at DESC) = 1""")

    # price history: same-day reloads keep the latest load; derive validity ranges
    n = quarantine(con, "price_history", "sku || '@' || effective_from", """(SELECT * FROM raw_price_history QUALIFY row_number() OVER
                   (PARTITION BY sku, effective_from ORDER BY loaded_at DESC) > 1)""", "PH1", "'superseded price ' || list_price")
    log("PH1", "price_history", "same SKU and date loaded twice: kept the latest load", n, "quarantined")
    con.execute("""CREATE TABLE price_history AS
        WITH d AS (SELECT upper(trim(sku)) AS sku, CAST(effective_from AS DATE) AS valid_from, CAST(list_price AS DOUBLE) AS list_price, reason
                   FROM raw_price_history QUALIFY row_number() OVER (PARTITION BY sku, effective_from ORDER BY loaded_at DESC) = 1)
        SELECT *, coalesce(lead(valid_from) OVER (PARTITION BY sku ORDER BY valid_from) - 1, DATE '9999-12-31') AS valid_to,
               lag(list_price) OVER (PARTITION BY sku ORDER BY valid_from) AS prev_price
        FROM d""")

    # ------------------------------------------------------------------ customers
    print("customers")
    con.execute("""CREATE TABLE stg_customers AS
        WITH c AS (
            SELECT _row, customer_id, phone AS phone_raw, email AS email_raw, city AS city_raw, state AS state_raw,
                   CAST(created_at AS TIMESTAMP) AS created_at, signup_channel, loyalty_tier,
                   nullif(lower(trim(email)), '') AS email,
                   regexp_replace(phone, '[^0-9]', '', 'g') AS digits,
                   lower(trim(city)) AS city_key
            FROM raw_customers)
        SELECT c.*,
               CASE WHEN length(digits) = 12 AND digits LIKE '91%' THEN substr(digits, 3)
                    WHEN length(digits) = 11 AND digits LIKE '0%' THEN substr(digits, 2) ELSE digits END AS phone,
               coalesce(a.city, upper(left(city_key, 1)) || substr(city_key, 2)) AS city
        FROM c LEFT JOIN city_alias a ON a.alias = c.city_key""")
    n = q(con, "SELECT count(*) FROM stg_customers WHERE email_raw IS NOT NULL AND email_raw <> email")
    log("C1", "customers", "email trimmed and lower-cased", n, "fixed")
    n = q(con, "SELECT count(*) FROM stg_customers WHERE phone_raw <> phone")
    log("C2", "customers", "phone reduced to 10 digits (+91 / 91 / leading 0 / dashes removed)", n, "fixed")
    bad_phone = q(con, "SELECT count(*) FROM stg_customers WHERE NOT regexp_full_match(phone, '[6-9][0-9]{9}')")
    n = q(con, "SELECT count(*) FROM stg_customers WHERE city_raw <> city")
    log("C3", "customers", "city spelling / old name mapped to one city (e.g. Bangalore -> Bengaluru)", n, "fixed")
    con.execute("""CREATE TABLE city_state AS
        SELECT city, state, region FROM stores WHERE channel = 'Store' GROUP BY ALL
        UNION SELECT city, mode(state_raw), NULL FROM stg_customers
              WHERE state_raw IS NOT NULL AND city NOT IN (SELECT city FROM stores WHERE city IS NOT NULL) GROUP BY city""")
    n = q(con, "SELECT count(*) FROM stg_customers WHERE state_raw IS NULL")
    log("C4", "customers", "missing state filled from the city", n, "fixed")
    n = quarantine(con, "customers", "customer_id", "(SELECT * FROM stg_customers WHERE email LIKE '%@homeco-test.in')", "C5", "email")
    log("C5", "customers", "QA test accounts (@homeco-test.in)", n, "quarantined")
    # identity resolution: same phone, and same email or one email missing -> one person
    con.execute("""CREATE TABLE cust_cluster AS
        WITH c AS (SELECT * FROM stg_customers WHERE email IS NULL OR email NOT LIKE '%@homeco-test.in'),
        ph AS (SELECT phone, count(DISTINCT email) AS n_email, count(*) AS n_rec FROM c GROUP BY phone),
        k AS (SELECT c.*, ph.n_email, ph.n_rec,
                     CASE WHEN NOT regexp_full_match(c.phone, '[6-9][0-9]{9}') THEN c.customer_id
                          WHEN ph.n_email <= 1 THEN 'P' || c.phone                -- one email (or none) on this phone
                          WHEN c.email IS NOT NULL THEN 'P' || c.phone || '|' || c.email  -- shared phone, different people
                          ELSE c.customer_id END AS cluster_key                      -- ambiguous: leave alone
              FROM c JOIN ph USING (phone))
        SELECT *, first_value(customer_id) OVER (PARTITION BY cluster_key ORDER BY created_at, customer_id) AS master_customer_id
        FROM k""")
    n_merge = q(con, "SELECT count(*) FROM cust_cluster WHERE customer_id <> master_customer_id")
    n_shared = q(con, "SELECT count(DISTINCT phone) FROM cust_cluster WHERE n_email > 1")
    n_amb = q(con, "SELECT count(*) FROM cust_cluster WHERE n_email > 1 AND email IS NULL")
    log("C6", "customers", "duplicate person records merged into the earliest record (same phone; same or missing email)", n_merge, "merged")
    log("C7", "customers", "phones shared by people with different emails (family phones): kept separate", n_shared, "kept")
    log("C8", "customers", "no email on a shared phone: too ambiguous to merge", n_amb, "kept")
    con.execute("CREATE TABLE customer_xref AS SELECT customer_id AS source_customer_id, master_customer_id AS customer_id FROM cust_cluster")
    con.execute("""CREATE TABLE customers AS
        SELECT c.master_customer_id AS customer_id,
               any_value(c.phone ORDER BY c.created_at) AS phone,
               any_value(c.email ORDER BY c.email IS NULL, c.created_at) AS email,
               any_value(c.city ORDER BY c.created_at DESC) AS city,
               any_value(cs.state ORDER BY c.created_at DESC) AS state,
               min(c.created_at) AS created_at,
               any_value(c.signup_channel ORDER BY c.created_at) AS signup_channel,
               any_value(c.loyalty_tier ORDER BY t.rnk DESC) AS loyalty_tier,
               count(*) AS source_records
        FROM cust_cluster c LEFT JOIN city_state cs ON cs.city = c.city LEFT JOIN tier_rank t ON t.tier = c.loyalty_tier
        GROUP BY c.master_customer_id""")
    con.execute("""CREATE TABLE customer_changes AS
        SELECT x.customer_id, r.customer_id AS source_customer_id, CAST(r.changed_at AS TIMESTAMP) AS changed_at, r.field,
               CASE WHEN r.field = 'city' THEN coalesce(a.city, r.new_value) ELSE r.new_value END AS new_value
        FROM raw_customer_changes r JOIN customer_xref x ON x.source_customer_id = r.customer_id
        LEFT JOIN city_alias a ON a.alias = lower(trim(r.new_value))""")

    # ------------------------------------------------------------------ orders
    print("orders")
    n_raw = raw_rows["orders"]
    con.execute("CREATE TABLE o1 AS SELECT DISTINCT * EXCLUDE (_row) FROM raw_orders")
    n_exact = n_raw - q(con, "SELECT count(*) FROM o1")
    log("O1", "orders", "exact duplicate rows from the CDC export", n_exact, "dropped")
    con.execute("""CREATE TABLE o2 AS SELECT * FROM o1 QUALIFY row_number() OVER (PARTITION BY order_id
                   ORDER BY CAST(updated_at AS TIMESTAMP) DESC,
                   CASE status WHEN 'PLACED' THEN 3 WHEN 'SHIPPED' THEN 2 ELSE 1 END) = 1""")
    n_ver = q(con, "SELECT count(*) FROM o1") - q(con, "SELECT count(*) FROM o2")
    log("O2", "orders", "earlier versions of an order (PLACED / SHIPPED rows superseded by a later status)", n_ver, "dropped")
    con.execute(r"""CREATE TABLE o3 AS
        SELECT o.*,
            CASE WHEN regexp_full_match(order_ts, '\d{13}') THEN 'epoch ms (UTC)'
                 WHEN regexp_full_match(order_ts, '\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+05:30') THEN 'ISO 8601 +05:30'
                 WHEN regexp_full_match(order_ts, '\d{2}-\d{2}-\d{4} \d{2}:\d{2}') THEN 'DD-MM-YYYY HH:MM (IST)'
                 WHEN regexp_full_match(order_ts, '\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}') AND store_id = 'MKT' THEN 'YYYY-MM-DD (UTC)'
                 WHEN regexp_full_match(order_ts, '\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}') THEN 'YYYY-MM-DD (IST)'
            END AS ts_format,
            CASE WHEN regexp_full_match(order_ts, '\d{13}') THEN epoch_ms(CAST(order_ts AS BIGINT)) + INTERVAL 330 MINUTE
                 WHEN regexp_full_match(order_ts, '\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+05:30') THEN strptime(left(order_ts, 19), '%Y-%m-%dT%H:%M:%S')
                 WHEN regexp_full_match(order_ts, '\d{2}-\d{2}-\d{4} \d{2}:\d{2}') THEN strptime(order_ts, '%d-%m-%Y %H:%M')
                 WHEN regexp_full_match(order_ts, '\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}') AND store_id = 'MKT'
                      THEN strptime(order_ts, '%Y-%m-%d %H:%M:%S') + INTERVAL 330 MINUTE
                 WHEN regexp_full_match(order_ts, '\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}') THEN strptime(order_ts, '%Y-%m-%d %H:%M:%S')
            END AS order_ts_ist,
            CASE WHEN o.store_id IN ('WEB', 'APP', 'MKT') OR s.store_id IS NOT NULL THEN coalesce(s.channel, 'Store') END AS channel_from_store,
            ca.channel AS channel_from_text
        FROM o2 o LEFT JOIN stores s USING (store_id) LEFT JOIN channel_alias ca ON ca.alias = lower(trim(o.channel))""")
    for fmt, cnt in con.execute("SELECT ts_format, count(*) FROM o3 GROUP BY 1 ORDER BY 2 DESC").fetchall():
        conv = "converted UTC -> IST" if "UTC" in str(fmt) else "parsed as IST"
        log("O3", "orders", f"order_ts format '{fmt}': {conv}", cnt, "fixed" if "UTC" in str(fmt) or "DD-MM" in str(fmt) else "parsed")
    n = q(con, "SELECT count(*) FROM o3 WHERE channel_from_text IS NULL OR channel_from_text <> channel")
    log("O4", "orders", "channel text standardised (app/android/ios/Mobile App -> App, POS -> Store ...)", n, "fixed")
    n = q(con, "SELECT count(*) FROM o3 WHERE channel_from_store IS NOT NULL AND channel_from_text <> channel_from_store")
    check("channel text agrees with store_id", n == 0, f"{n} orders disagree")
    con.execute("CREATE TABLE test_customers AS SELECT customer_id FROM quarantine q JOIN raw_customers r ON r.customer_id = q.source_key WHERE q.rule_id = 'C5'")
    n = quarantine(con, "orders", "order_id", """(SELECT * FROM o3 WHERE store_id NOT IN (SELECT store_id FROM stores)
                   OR customer_id IN (SELECT customer_id FROM test_customers))""", "O5", "'store ' || store_id || ', customer ' || coalesce(customer_id, '-')")
    log("O5", "orders", "test orders (training till TST01 or QA accounts)", n, "quarantined",
        q(con, "SELECT sum(CAST(order_total AS DOUBLE)) FROM quarantine q JOIN o3 ON o3.order_id = q.source_key WHERE rule_id = 'O5'"))
    con.execute("""CREATE TABLE orders AS
        SELECT o.order_id, o.customer_id AS source_customer_id, x.customer_id, o.customer_id IS NOT NULL AND x.customer_id IS NULL AS customer_missing_in_crm,
               o.store_id, o.channel_from_store AS channel, o.order_ts_ist AS order_ts, CAST(o.order_ts_ist AS DATE) AS order_date,
               o.ts_format, o.status, o.payment_method, o.coupon_code,
               CAST(o.shipping_fee AS DOUBLE) AS shipping_fee, CAST(o.order_total AS DOUBLE) AS order_total_header,
               CAST(o.updated_at AS TIMESTAMP) AS updated_at
        FROM o3 o LEFT JOIN customer_xref x ON x.source_customer_id = o.customer_id
        WHERE o.order_id NOT IN (SELECT source_key FROM quarantine WHERE rule_id = 'O5')""")
    n = q(con, "SELECT count(*) FROM orders WHERE customer_missing_in_crm")
    log("O6", "orders", "customer_id not in the CRM extract (signed up after the 30 Mar extract): kept, customer unknown", n, "flagged")
    n = q(con, "SELECT count(*) FROM orders WHERE source_customer_id <> customer_id")
    log("O7", "orders", "orders re-pointed from a duplicate customer record to the merged customer", n, "fixed")

    # ------------------------------------------------------------------ order lines
    print("order lines")
    con.execute("CREATE TABLE i0 AS SELECT * EXCLUDE (sku), upper(trim(sku)) AS sku, sku AS sku_raw FROM raw_order_items")
    n = q(con, "SELECT count(*) FROM i0 WHERE sku <> sku_raw")
    log("I1", "order_items", "SKU case / surrounding spaces fixed", n, "fixed")
    con.execute("CREATE TABLE i1 AS SELECT DISTINCT * EXCLUDE (_row, sku_raw) FROM i0")
    n_dup = raw_rows["order_items"] - q(con, "SELECT count(*) FROM i1")
    log("I2", "order_items", "exact duplicate lines", n_dup, "dropped")
    n = quarantine(con, "order_items", "order_id || '#' || line_no", """(SELECT * FROM i1 WHERE order_id IN
                   (SELECT source_key FROM quarantine WHERE rule_id = 'O5'))""", "I3", "'line of a test order'")
    log("I3", "order_items", "lines of test orders", n, "quarantined")
    n = quarantine(con, "order_items", "order_id || '#' || line_no", """(SELECT * FROM i1 WHERE order_id NOT IN (SELECT order_id FROM o3))""",
                   "I4", "'order not in orders extract; value ' || (CAST(qty AS DOUBLE) * CAST(unit_price AS DOUBLE))")
    log("I4", "order_items", "orphan lines: order_id not in the orders extract", n, "quarantined",
        q(con, "SELECT coalesce(sum(CAST(qty AS DOUBLE) * CAST(unit_price AS DOUBLE)), 0) FROM i1 WHERE order_id NOT IN (SELECT order_id FROM o3)"))
    con.execute("""CREATE TABLE i2 AS
        SELECT i.order_id, CAST(i.line_no AS INTEGER) AS line_no, i.sku, CAST(i.qty AS INTEGER) AS qty_raw,
               CAST(i.unit_price AS DOUBLE) AS unit_price_raw, CAST(i.discount AS DOUBLE) AS discount,
               o.order_date, o.channel, o.order_total_header, o.shipping_fee, p.category, ph.list_price, t.gst_rate
        FROM i1 i JOIN orders o USING (order_id) JOIN products p USING (sku)
        LEFT JOIN price_history ph ON ph.sku = i.sku AND o.order_date BETWEEN ph.valid_from AND ph.valid_to
        LEFT JOIN tax_rates t ON t.category = p.category AND o.order_date BETWEEN t.effective_from AND t.effective_to""")
    check("every clean order line has a known SKU", q(con, "SELECT count(*) FROM i1 WHERE order_id IN (SELECT order_id FROM orders)") ==
          q(con, "SELECT count(*) FROM i2"), "lines lost in the product join")
    check("every line has a shelf price and a GST rate on its date",
          q(con, "SELECT count(*) FROM i2 WHERE list_price IS NULL OR gst_rate IS NULL") == 0, "missing price or rate")
    # marketplace feed bug: unit price sent without GST
    con.execute("""CREATE TABLE i3 AS SELECT *,
            channel = 'Marketplace' AND abs(unit_price_raw * (1 + gst_rate) - list_price) <= 0.01 * list_price
                AND abs(unit_price_raw - list_price) > 0.01 * list_price AS price_fixed
        FROM i2""")
    con.execute("CREATE OR REPLACE TABLE i3 AS SELECT *, CASE WHEN price_fixed THEN list_price ELSE unit_price_raw END AS unit_price FROM i3")
    n_other = q(con, "SELECT count(*) FROM i3 WHERE NOT price_fixed AND abs(unit_price_raw - list_price) > 0.005")
    check("all other unit prices equal the shelf price on the order date", n_other == 0, f"{n_other} lines differ")
    # zero / negative quantities: the order header total is a control total, so when an order has exactly one bad
    # line, the quantity that makes lines + shipping equal the header is recovered if it is a whole number >= 1
    con.execute("""CREATE TABLE i4 AS
        WITH g AS (SELECT order_id, sum(CASE WHEN qty_raw > 0 THEN qty_raw * unit_price - discount ELSE 0 END) AS good_net,
                          count(*) FILTER (WHERE qty_raw <= 0) AS n_bad FROM i3 GROUP BY order_id),
        imp AS (SELECT i3.*, g.n_bad, (order_total_header - shipping_fee - g.good_net + discount) / unit_price AS implied_qty
                FROM i3 JOIN g USING (order_id))
        SELECT * EXCLUDE (implied_qty), implied_qty,
               CASE WHEN qty_raw > 0 THEN qty_raw
                    WHEN n_bad = 1 AND round(implied_qty) >= 1 AND abs(implied_qty - round(implied_qty)) < 0.001
                    THEN CAST(round(implied_qty) AS INTEGER) END AS qty
        FROM imp""")
    n, inr = con.execute("SELECT count(*), sum((list_price - unit_price_raw) * coalesce(qty, 0)) FROM i4 WHERE price_fixed").fetchall()[0]
    log("I5", "order_items", "marketplace unit price sent without GST: restored to the GST-inclusive shelf price", n, "fixed", inr)
    n_bad = q(con, "SELECT count(*) FROM i4 WHERE qty_raw <= 0")
    n_fix = q(con, "SELECT count(*) FROM i4 WHERE qty_raw <= 0 AND qty IS NOT NULL")
    log("I6", "order_items", f"quantity zero or negative ({n_bad:,} lines): quantity recovered from the order's control total", n_fix, "fixed")
    n = quarantine(con, "order_items", "order_id || '#' || line_no", "(SELECT * FROM i4 WHERE qty IS NULL)", "I7",
                   "'qty ' || qty_raw || ', implied ' || round(implied_qty, 3)")
    log("I7", "order_items", "quantity zero or negative and not recoverable", n, "quarantined")
    con.execute("""CREATE TABLE order_lines AS
        SELECT order_id, line_no, sku, qty, qty_raw, unit_price, unit_price_raw, price_fixed, discount, gst_rate,
               round(qty * unit_price, 2) AS gross_amount,
               round(qty * unit_price - discount, 2) AS net_amount,
               round((qty * unit_price - discount) / (1 + gst_rate), 2) AS net_ex_gst,
               round(qty * unit_price - discount, 2) - round((qty * unit_price - discount) / (1 + gst_rate), 2) AS gst_amount
        FROM i4 WHERE qty IS NOT NULL ORDER BY order_id, line_no""")

    # header vs lines
    con.execute("""CREATE TABLE tie AS
        SELECT o.order_id, o.order_total_header, o.shipping_fee, coalesce(l.items, 0) AS items, coalesce(l.items_raw, 0) AS items_raw, l.n_lines
        FROM orders o LEFT JOIN (SELECT order_id, sum(net_amount) AS items, sum(qty_raw * unit_price_raw - discount) AS items_raw, count(*) AS n_lines
                                 FROM order_lines GROUP BY 1) l USING (order_id)""")
    before = q(con, f"SELECT count(*) FROM tie WHERE abs(items_raw + shipping_fee - order_total_header) > {TOL_INR}")
    after = q(con, f"SELECT count(*) FROM tie WHERE abs(items + shipping_fee - order_total_header) > {TOL_INR}")
    no_lines = q(con, "SELECT count(*) FROM tie WHERE n_lines IS NULL")
    log("I8", "orders", f"header total vs lines + shipping differ by more than Rs {TOL_INR:.0f}: before line fixes {before:,}", after, "checked")
    con.execute("""CREATE OR REPLACE TABLE orders AS
        SELECT o.*, round(t.items + o.shipping_fee, 2) AS order_total, coalesce(t.n_lines, 0) AS n_lines,
               abs(t.items + o.shipping_fee - o.order_total_header) > 1 AS header_mismatch
        FROM orders o JOIN tie t USING (order_id) ORDER BY order_ts, order_id""")

    # ------------------------------------------------------------------ payments
    print("payments")
    n = quarantine(con, "payments", "payment_id", """(SELECT * FROM raw_payments WHERE status = 'SUCCESS'
                   QUALIFY row_number() OVER (PARTITION BY gateway_ref ORDER BY paid_at, payment_id) > 1)""", "PY1", "'duplicate callback ' || gateway_ref")
    log("PY1", "payments", "duplicate gateway callbacks (same gateway_ref captured twice)", n, "quarantined",
        q(con, "SELECT sum(CAST(r.amount AS DOUBLE)) FROM raw_payments r JOIN quarantine q ON q.source_key = r.payment_id AND q.rule_id = 'PY1'"))
    n = quarantine(con, "payments", "payment_id", """(SELECT * FROM raw_payments WHERE order_id NOT IN (SELECT order_id FROM orders)
                   AND payment_id NOT IN (SELECT source_key FROM quarantine WHERE rule_id = 'PY1'))""", "PY2", "order_id")
    log("PY2", "payments", "payments for orders not in the clean orders", n, "quarantined")
    con.execute("""CREATE TABLE payments AS
        SELECT payment_id, order_id, method, CAST(amount AS DOUBLE) AS amount, status, CAST(paid_at AS TIMESTAMP) AS paid_at, gateway_ref
        FROM raw_payments WHERE payment_id NOT IN (SELECT source_key FROM quarantine WHERE source_table = 'payments')""")
    n = q(con, "SELECT count(*) FROM payments WHERE status = 'FAILED'")
    log("PY3", "payments", "failed payment attempts: kept (they measure checkout friction), never counted as money", n, "kept")
    con.execute("""CREATE TABLE pay_tie AS
        SELECT o.order_id, o.order_total, sum(p.amount) AS captured
        FROM orders o JOIN payments p USING (order_id) WHERE p.status = 'SUCCESS' GROUP BY ALL""")
    n_r = q(con, f"SELECT count(*) FROM pay_tie WHERE abs(captured - order_total) BETWEEN 0.005 AND {TOL_INR}")
    n_big = q(con, f"SELECT count(*) FROM pay_tie WHERE abs(captured - order_total) > {TOL_INR}")
    log("PY4", "payments", f"captured differs from order total by up to Rs {TOL_INR:.0f} (rounding): tolerated", n_r, "flagged")
    check(f"captured amount within Rs {TOL_INR:.0f} of the order total", n_big == 0, f"{n_big} orders outside tolerance")

    # ------------------------------------------------------------------ shipments
    print("shipments")
    con.execute("CREATE TABLE s1 AS SELECT DISTINCT * EXCLUDE (_row) FROM raw_shipments")
    log("S1", "shipments", "exact duplicate shipment rows", raw_rows["shipments"] - q(con, "SELECT count(*) FROM s1"), "dropped")
    con.execute("""CREATE TABLE s2 AS SELECT awb, order_id, courier, CAST(shipped_at AS TIMESTAMP) AS shipped_at,
                   CAST(delivered_at AS TIMESTAMP) AS delivered_at_raw, CAST(rto_at AS TIMESTAMP) AS rto_at,
                   CAST(promised_date AS DATE) AS promised_date, shipment_status FROM s1""")
    n = q(con, "SELECT count(*) FROM s2 WHERE delivered_at_raw < shipped_at")
    log("S2", "shipments", "delivered before shipped (courier clock error): delivery time set to unknown", n, "fixed")
    n = q(con, "SELECT count(*) FROM s2 WHERE shipment_status = 'DELIVERED' AND delivered_at_raw IS NULL")
    log("S3", "shipments", "delivered with no delivery time: delivery time unknown", n, "flagged")
    con.execute("""CREATE TABLE shipments AS
        SELECT * EXCLUDE (delivered_at_raw), CASE WHEN delivered_at_raw >= shipped_at THEN delivered_at_raw END AS delivered_at,
               delivered_at_raw < shipped_at AS delivered_time_invalid
        FROM s2 WHERE order_id IN (SELECT order_id FROM orders)""")

    # ------------------------------------------------------------------ returns
    print("returns")
    con.execute("CREATE TABLE r1 AS SELECT DISTINCT * EXCLUDE (_row) FROM raw_returns")
    log("R1", "returns", "exact duplicate return rows", raw_rows["returns"] - q(con, "SELECT count(*) FROM r1"), "dropped")
    con.execute("""CREATE TABLE r2 AS
        SELECT r.return_id, r.order_id, CAST(r.line_no AS INTEGER) AS line_no, upper(trim(r.sku)) AS sku, CAST(r.return_qty AS INTEGER) AS return_qty,
               CAST(r.refund_amount AS DOUBLE) AS refund_amount, r.reason, CAST(r.return_ts AS TIMESTAMP) AS return_ts,
               o.order_ts, l.qty AS purchased_qty, l.net_amount
        FROM r1 r LEFT JOIN orders o USING (order_id) LEFT JOIN order_lines l ON l.order_id = r.order_id AND l.line_no = CAST(r.line_no AS INTEGER)""")
    n = quarantine(con, "returns", "return_id", "(SELECT * FROM r2 WHERE order_ts IS NOT NULL AND purchased_qty IS NULL)", "R2", "'line ' || line_no")
    log("R2", "returns", "return points to a line that is not on the order", n, "quarantined")
    n = quarantine(con, "returns", "return_id", "(SELECT * FROM r2 WHERE return_ts < order_ts)", "R3", "'returned ' || return_ts || ', ordered ' || order_ts")
    log("R3", "returns", "return dated before the order", n, "quarantined")
    n = quarantine(con, "returns", "return_id", "(SELECT * FROM r2 WHERE return_qty > purchased_qty)", "R4", "'returned ' || return_qty || ' of ' || purchased_qty")
    log("R4", "returns", "more units returned than bought", n, "quarantined")
    n = quarantine(con, "returns", "return_id", "(SELECT * FROM r2 WHERE order_ts IS NULL)", "R5", "'order not in clean orders'")
    log("R5", "returns", "return for an order not in the clean orders (test orders)", n, "quarantined")
    con.execute("""CREATE TABLE returns AS
        SELECT return_id, order_id, line_no, sku, return_qty, refund_amount, reason, return_ts,
               abs(refund_amount - net_amount * return_qty / purchased_qty) > 1 AS refund_qty_mismatch
        FROM r2 WHERE return_id NOT IN (SELECT source_key FROM quarantine WHERE source_table = 'returns')""")
    n = q(con, "SELECT count(*) FROM returns WHERE refund_qty_mismatch")
    log("R6", "returns", "refund does not match the returned quantity (refund kept as the money truth, quantity suspect)", n, "flagged")
    n = q(con, "SELECT count(*) FROM returns r JOIN order_lines l USING (order_id, line_no) WHERE r.refund_amount > l.net_amount + 0.01")
    check("no refund exceeds the line's net amount", n == 0, f"{n} refunds exceed the line value")

    # ------------------------------------------------------------------ validation
    print("validation")
    for t, key in [("customers", "customer_id"), ("products", "sku"), ("orders", "order_id"), ("payments", "payment_id"),
                   ("shipments", "awb"), ("returns", "return_id")]:
        d = q(con, f"SELECT count(*) - count(DISTINCT {key}) FROM {t}")
        check(f"{t}.{key} is unique", d == 0, f"{d} duplicates")
    d = q(con, "SELECT count(*) FROM (SELECT order_id, line_no FROM order_lines GROUP BY ALL HAVING count(*) > 1)")
    check("order_lines (order_id, line_no) is unique", d == 0, f"{d} duplicates")
    d = q(con, "SELECT count(*) FROM (SELECT sku, valid_from FROM price_history GROUP BY ALL HAVING count(*) > 1)")
    check("one shelf price per SKU per day", d == 0, f"{d} overlaps")
    n = q(con, f"SELECT count(*) FROM orders WHERE order_ts IS NULL OR order_date NOT BETWEEN '{WINDOW[0]}' AND '{WINDOW[1]}'")
    check("every order timestamp parsed and inside FY25-FY26", n == 0, f"{n} unparsed or outside the window")
    n = q(con, "SELECT count(*) FROM orders WHERE n_lines = 0")
    check("every order has at least one line", n == 0, f"{n} orders without lines")
    n = q(con, "SELECT count(*) FROM orders WHERE header_mismatch")
    check(f"order header total = lines + shipping (within Rs {TOL_INR:.0f})", n == 0, f"{n} orders differ (before line fixes: {before})")
    n = q(con, "SELECT count(*) FROM orders WHERE customer_id IS NOT NULL AND customer_id NOT IN (SELECT customer_id FROM customers)")
    check("every known customer on an order exists in customers", n == 0, f"{n} missing")
    n = q(con, "SELECT count(*) FROM shipments s JOIN orders o USING (order_id) WHERE o.channel = 'Store'")
    check("no shipments for store orders", n == 0, f"{n} store orders with a shipment")
    n = q(con, "SELECT count(*) FROM orders WHERE channel <> 'Store' AND status IN ('DELIVERED', 'RTO') AND order_id NOT IN (SELECT order_id FROM shipments)")
    check("every delivered / RTO online order has a shipment", n == 0, f"{n} without a shipment")
    # row conservation: raw = clean + quarantined + dropped as duplicates / superseded versions
    dropped = {r["table"]: 0 for r in LOG}
    for r in LOG:
        if r["action"] == "dropped":
            dropped[r["table"]] += r["rows"]
    quar = dict(con.execute("SELECT source_table, count(*) FROM quarantine GROUP BY 1").fetchall())
    clean_n = {"orders": q(con, "SELECT count(*) FROM orders"), "order_items": q(con, "SELECT count(*) FROM order_lines"),
               "payments": q(con, "SELECT count(*) FROM payments"), "returns": q(con, "SELECT count(*) FROM returns"),
               "products": q(con, "SELECT count(*) FROM products"), "price_history": q(con, "SELECT count(*) FROM price_history"),
               "customers": q(con, "SELECT count(*) FROM customer_xref")}
    for t, c in clean_n.items():
        total = c + quar.get(t, 0) + dropped.get(t, 0)
        check(f"row conservation: {t}", total == raw_rows[t],
              f"raw {raw_rows[t]:,} = clean {c:,} + quarantined {quar.get(t, 0):,} + dropped {dropped.get(t, 0):,}")
    sh_n = q(con, "SELECT count(*) FROM shipments")
    check("row conservation: shipments", sh_n + dropped.get("shipments", 0) == raw_rows["shipments"],
          f"raw {raw_rows['shipments']:,} = clean {sh_n:,} + dropped {dropped.get('shipments', 0):,}")

    # ------------------------------------------------------------------ write
    out = ["customers", "customer_xref", "customer_changes", "products", "price_history", "tax_rates", "stores", "campaigns",
           "orders", "order_lines", "payments", "shipments", "returns", "quarantine"]
    for t in out:
        con.execute(f"COPY (SELECT * FROM {t}) TO '{(CLEAN / t).as_posix()}.parquet' (FORMAT parquet, COMPRESSION zstd)")
    pd.DataFrame(LOG).to_csv(CLEAN / "dq_log.csv", index=False)
    (CLEAN / "validation.json").write_text(json.dumps(CHECKS, indent=2))
    print("\nclean tables:")
    for t in out:
        print(f"  {t:<17} {q(con, f'SELECT count(*) FROM {t}'):>9,} rows")
    failed = [c for c in CHECKS if not c["passed"]]
    print(f"\n{len(CHECKS) - len(failed)} of {len(CHECKS)} validation checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
