"""Write the analysis notebooks from source cells, so they are diff-able and rebuildable.

Run:  python src/build_notebooks.py [name-filter]   (then python src/run_notebooks.py to execute them)
"""
from __future__ import annotations

import sys
from pathlib import Path

import nbformat as nbf

ROOT = Path(__file__).resolve().parents[1]
NB = ROOT / "notebooks"

SETUP = '''\
from pathlib import Path
import json
import duckdb
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import pandas as pd

ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
RAW, CLEAN, TRUTH, IMG = ROOT / "data/raw", ROOT / "data/clean", ROOT / "data/truth", ROOT / "images"
IMG.mkdir(exist_ok=True)
pd.set_option("display.width", 170, "display.max_colwidth", 95, "display.max_columns", 20)
plt.rcParams.update({"figure.dpi": 110, "savefig.dpi": 150, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": .25, "font.size": 10, "svg.hashsalt": "sqlcase"})
INK, ACCENT, GOOD, BAD, MUTED = "#111827", "#7c3aed", "#059669", "#dc2626", "#9ca3af"
con = duckdb.connect()
con.execute("SET threads = 1")
RAW_TABLES = ["customers", "customer_changes", "products", "price_history", "tax_rates", "stores", "campaigns",
              "orders", "order_items", "payments", "shipments", "returns"]
for t in RAW_TABLES:
    con.execute(f"CREATE VIEW raw_{t} AS SELECT * FROM read_csv('{(RAW / t).as_posix()}.csv', header = true, all_varchar = true)")
for f in sorted(CLEAN.glob("*.parquet")):
    con.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_parquet('{f.as_posix()}')")
sql = lambda s: con.sql(s).df()
inr = lambda x: f"Rs {x:,.0f}"
'''

NB01 = [
    ("md", """\
# 01 · Data quality: six source systems → one set of tables you can run SQL on

**Question for this notebook:** can HomeCo's raw extracts (POS, website, app, marketplace feed, payment gateway,
courier feed, CRM) be trusted for a warehouse and 24 business questions, and what exactly had to change?

The extracts come from `src/generate_data.py` (seeded, documented assumptions) and are cleaned by `src/clean.py`, where every
rule is DuckDB SQL and is logged with the rows and rupees it touches. The generator also writes an answer key to `data/truth/`;
`clean.py` never reads it, and section 9 uses it to score the pipeline."""),
    ("code", SETUP),
    ("md", "## 1. What arrived\nRow counts, columns and empty cells per extract, next to the clean table each one becomes."),
    ("code", """\
clean_of = {"order_items": "order_lines"}
rows = []
for t in RAW_TABLES:
    n, cols = con.sql(f"SELECT count(*) FROM raw_{t}").fetchall()[0][0], con.sql(f"SELECT * FROM raw_{t} LIMIT 0").columns
    nulls = con.sql("SELECT " + " + ".join(f'count(*) - count("{c}")' for c in cols) + f" FROM raw_{t}").fetchall()[0][0]
    ct = clean_of.get(t, t)
    rows.append({"extract": f"{t}.csv", "rows": n, "columns": len(cols), "empty cells %": round(100 * nulls / (n * len(cols)), 2),
                 "clean table": ct, "clean rows": con.sql(f"SELECT count(*) FROM {ct}").fetchall()[0][0]})
profile = pd.DataFrame(rows)
print(profile.to_string(index=False))
print(f"\\nraw rows {profile.rows.sum():,} -> clean rows {profile['clean rows'].sum():,}")"""),
    ("md", """\
## 2. The data-quality log
Each rule says what it found and what it did: **fixed** (value corrected in place), **dropped** (an exact copy or a superseded
version, so nothing is lost), **quarantined** (kept aside in `quarantine.parquet` with the reason), **merged**, **flagged**
(kept, marked for the analyst) or **kept** (looked suspicious, is real)."""),
    ("code", """\
log = pd.read_csv(CLEAN / "dq_log.csv")
print(log.to_string(index=False))
print()
print(log.groupby("action").rows.agg(["count", "sum"]).rename(columns={"count": "rules", "sum": "rows"}).to_string())"""),
    ("md", """\
## 3. Timestamps: five formats in one column
`orders.order_ts` mixes the conventions of four systems. The source notes say the app sends epoch milliseconds in UTC, the
marketplace feed sends UTC text, the website sends ISO 8601 with the +05:30 offset, and the POS sends IST, except that the
West-region POS wrote `DD-MM-YYYY HH:MM` until its upgrade on 1 Jun 2025.

What would each shortcut have cost? The queries below re-read the raw text the naive way and count orders that would land on
the wrong calendar day or the wrong month."""),
    ("code", """\
print(sql(\"\"\"SELECT ts_format, channel, count(*) AS orders, min(order_date) AS first_day, max(order_date) AS last_day
            FROM orders GROUP BY ALL ORDER BY orders DESC\"\"\").to_string(index=False))

naive = sql(\"\"\"
WITH o AS (SELECT order_id, ts_format, order_ts, order_total FROM orders),
r AS (SELECT order_id, order_ts AS raw_ts FROM raw_orders QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY updated_at DESC) = 1),
x AS (
    SELECT o.*, CASE
        WHEN ts_format = 'epoch ms (UTC)'   THEN order_ts - INTERVAL 330 MINUTE   -- epoch read without converting to IST
        WHEN ts_format = 'YYYY-MM-DD (UTC)' THEN order_ts - INTERVAL 330 MINUTE   -- marketplace text assumed to be IST
        WHEN ts_format LIKE 'DD-MM%'        THEN try_strptime(r.raw_ts, '%m-%d-%Y %H:%M')  -- read as month-first
        END AS naive_ts
    FROM o JOIN r USING (order_id) WHERE ts_format IN ('epoch ms (UTC)', 'YYYY-MM-DD (UTC)', 'DD-MM-YYYY HH:MM (IST)'))
SELECT ts_format,
       count(*) AS orders,
       count(*) FILTER (WHERE naive_ts IS NULL) AS unparseable,
       count(*) FILTER (WHERE CAST(naive_ts AS DATE) <> CAST(order_ts AS DATE)) AS wrong_day,
       count(*) FILTER (WHERE date_trunc('month', naive_ts) <> date_trunc('month', order_ts)) AS wrong_month,
       round(sum(order_total) FILTER (WHERE date_trunc('month', naive_ts) <> date_trunc('month', order_ts))) AS rs_in_wrong_month
FROM x GROUP BY ts_format ORDER BY orders DESC\"\"\")
print()
print(naive.to_string(index=False))
print(f"\\nnaive parsing: {naive.unparseable.sum():,} unparseable, {naive.wrong_day.sum():,} on the wrong day, "
      f"{naive.wrong_month.sum():,} in the wrong month (Rs {naive.rs_in_wrong_month.sum():,.0f})")"""),
    ("code", """\
hours = sql(\"\"\"SELECT hour(order_ts) AS h_ist, hour(order_ts - INTERVAL 330 MINUTE) AS h_utc, channel FROM orders WHERE channel = 'App'\"\"\")
fig, ax = plt.subplots(figsize=(8.5, 3.4))
ist = hours.h_ist.value_counts().sort_index()
utc = hours.h_utc.value_counts().sort_index()
ax.plot(utc.index, utc.values, color=MUTED, lw=2, label=f"epoch left in UTC (wrong): peak {utc.idxmax()}:00")
ax.plot(ist.index, ist.values, color=ACCENT, lw=2.4, label="converted to IST")
ax.set_xticks(range(0, 24, 2)); ax.set_xlabel("hour of day"); ax.set_ylabel("app orders")
ax.annotate(f"peak {ist.idxmax()}:00 IST", (ist.idxmax(), ist.max()), xytext=(-95, -8), textcoords="offset points", color=ACCENT)
ax.set_title("App orders by hour: the evening peak only appears after the UTC → IST conversion", loc="left", fontsize=11)
ax.legend(frameon=False, loc="upper left")
fig.tight_layout(); fig.savefig(IMG / "01_app_orders_by_hour.png"); plt.show()
print("peak hour IST:", ist.idxmax(), "| peak hour if left in UTC:", utc.idxmax())"""),
    ("md", """\
## 4. Change-data-capture versions
The orders extract is a CDC export: an order that moved from PLACED to SHIPPED to DELIVERED appears once per version, and the
loader replayed some batches twice. Counting rows would overstate orders and sales."""),
    ("code", """\
v = sql(\"\"\"
WITH d AS (SELECT DISTINCT * FROM raw_orders),
per AS (SELECT order_id, count(*) AS versions, string_agg(status, ' → ' ORDER BY CAST(updated_at AS TIMESTAMP)) AS path
        FROM d GROUP BY order_id)
SELECT versions, path, count(*) AS orders FROM per GROUP BY ALL ORDER BY orders DESC\"\"\")
print(v.to_string(index=False))
raw_rows, raw_sum = con.sql("SELECT count(*), sum(CAST(order_total AS DOUBLE)) FROM raw_orders").fetchall()[0]
clean_rows, clean_sum = con.sql("SELECT count(*), sum(order_total) FROM orders").fetchall()[0]
print(f"\\nraw rows {raw_rows:,} (Rs {raw_sum:,.0f}) vs orders {clean_rows:,} (Rs {clean_sum:,.0f}): "
      f"counting rows overstates orders by {raw_rows / clean_rows - 1:.1%} and sales by {raw_sum / clean_sum - 1:.1%}")"""),
    ("md", """\
## 5. One customer, one ID
The CRM creates a new customer ID when someone registers again on another channel. Records are merged when the phone matches
**and** the emails match or one is missing. Phones shared by people with different emails (a family phone) are kept apart."""),
    ("code", """\
m = sql(\"\"\"
SELECT count(*) AS source_records, count(DISTINCT customer_id) AS customers,
       count(*) FILTER (WHERE source_customer_id <> customer_id) AS merged_records
FROM customer_xref\"\"\")
print(m.to_string(index=False))
rep = sql(\"\"\"
WITH before AS (SELECT source_customer_id AS c, count(*) AS n FROM orders WHERE source_customer_id IS NOT NULL
                AND NOT customer_missing_in_crm GROUP BY 1),
after AS (SELECT customer_id AS c, count(*) AS n FROM orders WHERE customer_id IS NOT NULL GROUP BY 1)
SELECT 'before merge' AS ids, count(*) AS buying_customers, round(100 * avg((n >= 2)::INT), 2) AS pct_with_2plus_orders,
       round(avg(n), 3) AS orders_per_customer FROM before
UNION ALL
SELECT 'after merge', count(*), round(100 * avg((n >= 2)::INT), 2), round(avg(n), 3) FROM after\"\"\")
print()
print(rep.to_string(index=False))
print(f"\\nrepeat-customer share moves by {rep.pct_with_2plus_orders[1] - rep.pct_with_2plus_orders[0]:+.2f} points once duplicate IDs are merged")"""),
    ("md", """\
## 6. The marketplace feed sent prices without GST for three months
Every line price should equal the GST-inclusive shelf price on the order date (the price history is effective-dated). Marketplace
lines from January to March 2025 came in at the shelf price divided by (1 + GST rate): the feed was sending ex-tax prices.
The rule restores the shelf price only when the ratio matches the line's own GST rate within 1%."""),
    ("code", """\
ratio = sql(\"\"\"
SELECT date_trunc('month', o.order_date) AS month, o.channel,
       avg(l.unit_price_raw / ph.list_price) AS raw_to_shelf, count(*) FILTER (WHERE l.price_fixed) AS fixed_lines
FROM order_lines l JOIN orders o USING (order_id)
JOIN price_history ph ON ph.sku = l.sku AND o.order_date BETWEEN ph.valid_from AND ph.valid_to
GROUP BY ALL ORDER BY month\"\"\")
piv = ratio.pivot(index="month", columns="channel", values="raw_to_shelf")
fig, ax = plt.subplots(figsize=(8.5, 3.4))
for ch in piv.columns:
    ax.plot(piv.index, piv[ch], lw=2.4 if ch == "Marketplace" else 1.2, color=ACCENT if ch == "Marketplace" else MUTED,
            label=ch if ch == "Marketplace" else None)
ax.yaxis.set_major_formatter(mtick.PercentFormatter(1.0))
ax.set_ylabel("raw unit price ÷ shelf price")
bug = piv.Marketplace[piv.Marketplace < 0.99]
ax.annotate(f"Marketplace, {bug.index.min():%b %Y} – {bug.index.max():%b %Y}: {bug.mean():.1%} of shelf price", (bug.index[1], bug.iloc[1]),
            xytext=(30, -5), textcoords="offset points", color=ACCENT)
ax.text(piv.index[-1], 1.004, "Store, Web, App", color="#6b7280", ha="right", va="bottom")
ax.set_title("Raw line prices vs the shelf price: one feed, one quarter, missing GST", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(IMG / "01_marketplace_price_gap.png"); plt.show()
fx = sql("SELECT count(*) AS lines, sum((unit_price - unit_price_raw) * qty) AS rs_restored FROM order_lines WHERE price_fixed")
print(fx.to_string(index=False))
print(f"months affected: {', '.join(f'{d:%b %Y}' for d in bug.index)}")"""),
    ("md", """\
## 7. Quantities recovered from a control total
214 lines arrived with a quantity of 0 or −1. The order header carries the total the customer paid, so for an order with exactly one
bad line the missing quantity is `(header − shipping − other lines + line discount) ÷ unit price`. It is accepted only if it comes
out as a whole number of at least 1."""),
    ("code", """\
qfix = sql(\"\"\"SELECT qty_raw, qty AS recovered_qty, count(*) AS lines FROM order_lines WHERE qty_raw <= 0 GROUP BY ALL ORDER BY lines DESC\"\"\")
print(qfix.to_string(index=False))
print(f"recovered {qfix.lines.sum():,} lines; quarantined as unrecoverable:",
      con.sql("SELECT count(*) FROM quarantine WHERE rule_id = 'I7'").fetchall()[0][0])"""),
    ("md", """\
## 8. Revenue bridge: raw line value → clean net sales
Each step is one named rule. The end point must equal `sum(orders.order_total)`."""),
    ("code", """\
b = con.sql(\"\"\"
WITH raw AS (SELECT order_id, CAST(line_no AS INT) AS line_no, upper(trim(sku)) AS sku, CAST(qty AS INT) AS qty,
                    CAST(unit_price AS DOUBLE) AS price, CAST(discount AS DOUBLE) AS disc FROM raw_order_items),
dedup AS (SELECT DISTINCT * FROM raw),
q AS (SELECT source_key, rule_id FROM quarantine WHERE source_table = 'order_items')
SELECT
  (SELECT sum(qty * price - disc) FROM raw) AS raw_value,
  (SELECT sum(qty * price - disc) FROM dedup) - (SELECT sum(qty * price - disc) FROM raw) AS dup_lines,
  -- semi-joins (IN), not joins: several orphan lines share an order_id and line_no, and a join would count them twice
  -(SELECT sum(qty * price - disc) FROM dedup WHERE order_id || '#' || line_no IN (SELECT source_key FROM q WHERE rule_id = 'I4')) AS orphan_lines,
  -(SELECT sum(qty * price - disc) FROM dedup WHERE order_id || '#' || line_no IN (SELECT source_key FROM q WHERE rule_id = 'I3')) AS test_lines,
  (SELECT sum((unit_price - unit_price_raw) * qty) FROM order_lines WHERE price_fixed) AS marketplace_gst_restored,
  (SELECT sum((qty - qty_raw) * unit_price_raw) FROM order_lines WHERE qty_raw <= 0) AS qty_recovered,
  (SELECT sum(shipping_fee) FROM orders) AS shipping_fees,
  (SELECT sum(order_total) FROM orders) AS clean_net_sales
\"\"\").df().T[0]
steps = b.drop(["raw_value", "clean_net_sales"])
walk = b.raw_value + steps.sum()
print(b.map(lambda x: f"{x:,.2f}").to_string())
print(f"\\nraw + steps = {walk:,.2f}; clean net sales = {b.clean_net_sales:,.2f}; difference {walk - b.clean_net_sales:,.2f}")
labels = ["exact duplicate lines", "orphan lines (no order)", "test orders", "marketplace GST restored", "quantities recovered",
          "shipping fees added"]
fig, ax = plt.subplots(figsize=(8.5, 3.6))
y = range(len(steps))[::-1]
ax.barh(list(y), steps.values / 1e5, color=[GOOD if v >= 0 else BAD for v in steps.values], height=.6)
for yy, v_ in zip(y, steps.values):
    ax.text(v_ / 1e5 + (0.3 if v_ >= 0 else -0.3), yy, (f"{'+' if v_ >= 0 else '−'}Rs {abs(v_) / 1e5:,.2f} L" if abs(v_) >= 1e4 else f"{'+' if v_ >= 0 else '−'}Rs {abs(v_):,.0f}"), va="center",
            ha="left" if v_ >= 0 else "right", fontsize=9)
ax.set_yticks(list(y), labels)
ax.axvline(0, color=INK, lw=.8)
ax.set_xlim(steps.min() / 1e5 - 6, steps.max() / 1e5 + 6)
ax.set_xlabel("Rs lakh")
ax.set_title(f"From Rs {b.raw_value / 1e7:,.2f} cr of raw line value to Rs {b.clean_net_sales / 1e7:,.2f} cr of clean net sales:"
             f"\\nsix adjustments, difference after the walk Rs {walk - b.clean_net_sales:,.2f}", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(IMG / "01_revenue_bridge.png"); plt.show()"""),
    ("md", """\
## 9. Scoring the pipeline against the answer key
The generator recorded every problem it injected. Where a count differs, the reason is computed, not asserted."""),
    ("code", """\
truth = json.loads((TRUTH / "injected.json").read_text())
L = log.set_index("rule_id").rows
late_dups = con.sql(f\"\"\"SELECT count(*) FROM read_csv('{(TRUTH / 'customer_duplicates.csv').as_posix()}') t
                         WHERE t.customer_id NOT IN (SELECT source_customer_id FROM customer_xref)\"\"\").fetchall()[0][0]
wrong_merge = con.sql(f\"\"\"SELECT count(*) FROM customer_xref x WHERE x.source_customer_id <> x.customer_id AND x.source_customer_id NOT IN
                         (SELECT customer_id FROM read_csv('{(TRUTH / 'customer_duplicates.csv').as_posix()}'))\"\"\").fetchall()[0][0]
missed_merge = con.sql(f\"\"\"SELECT count(*) FROM read_csv('{(TRUTH / 'customer_duplicates.csv').as_posix()}') t
                          JOIN customer_xref x ON x.source_customer_id = t.customer_id WHERE x.customer_id <> t.true_customer_id\"\"\").fetchall()[0][0]
pairs = con.sql(f\"\"\"SELECT count(*) FILTER (WHERE xa.customer_id IS NOT NULL AND xb.customer_id IS NOT NULL) AS both_in_crm,
                          count(*) FILTER (WHERE xa.customer_id = xb.customer_id) AS wrongly_merged
                   FROM read_csv('{(TRUTH / 'shared_phone_pairs.csv').as_posix()}') p
                   LEFT JOIN customer_xref xa ON xa.source_customer_id = p.customer_a
                   LEFT JOIN customer_xref xb ON xb.source_customer_id = p.customer_b\"\"\").fetchall()[0]
sku_copies = con.sql(\"\"\"WITH r AS (SELECT * FROM raw_order_items), d AS (SELECT DISTINCT * FROM r)
                        SELECT (SELECT count(*) FROM r WHERE sku <> upper(trim(sku))) - (SELECT count(*) FROM d WHERE sku <> upper(trim(sku)))\"\"\").fetchall()[0][0]
orders_true = len(pd.read_csv(TRUTH / "orders_true.csv", usecols=["order_id"]))
score = pd.DataFrame([
    ("customer duplicate records", truth["customer_duplicate_records"], L["C6"], f"{late_dups} duplicate records were created after the CRM extract, so they are not in customers.csv; wrong merges {wrong_merge}, missed {missed_merge}"),
    ("family phones (must NOT merge)", truth["shared_phone_pairs_not_duplicates"], L["C7"], f"{pairs[0]} pairs have both people in the extract; pairs wrongly merged: {pairs[1]}"),
    ("city spelling variants", truth["customer_city_variants"], L["C3"], ""),
    ("customers missing from CRM (orders)", truth["orders_from_customers_missing_in_crm"], L["O6"], ""),
    ("test orders", truth["test_orders"], L["O5"], ""),
    ("exact duplicate order rows", truth["order_exact_duplicate_rows"], L["O1"], ""),
    ("superseded CDC versions", truth["order_superseded_versions"], L["O2"], ""),
    ("orders after cleaning", truth["orders_true"], con.sql("SELECT count(*) FROM orders").fetchall()[0][0], f"answer key lists {orders_true:,}"),
    ("West POS DD-MM-YYYY timestamps", truth["orders_ddmmyyyy_west_pos"], int(log.query("rule_id == 'O3' and rule.str.contains('DD-MM')").rows.sum()), ""),
    ("SKU case / space variants", truth["item_sku_format_variants"], L["I1"], f"{sku_copies} extra rows are copies made by the duplicate-line defect"),
    ("duplicate order lines", truth["item_duplicate_lines"], L["I2"], ""),
    ("orphan order lines", truth["item_orphan_lines"], L["I4"], ""),
    ("bad quantities", truth["item_bad_qty"], L["I6"], "all recovered from the control total"),
    ("marketplace ex-GST prices", truth["mkt_lines_ex_gst"], L["I5"], ""),
    ("duplicate gateway callbacks", truth["payment_duplicate_callbacks"], L["PY1"], ""),
    ("payment rounding differences", truth["payment_rounding_differences"], L["PY4"], ""),
    ("delivered before shipped", truth["shipment_delivered_before_shipped"], L["S2"], ""),
    ("missing delivery time", truth["shipment_missing_delivered_at"], L["S3"], ""),
    ("duplicate shipment rows", truth["shipment_duplicate_rows"], L["S1"], ""),
    ("duplicate return rows", truth["return_duplicate_rows"], L["R1"], ""),
    ("return on an unknown line", truth["return_unknown_line"], L["R2"], ""),
    ("return before order", truth["return_before_order"], L["R3"], ""),
    ("return qty > bought", truth["return_qty_exceeds_purchase"], L["R4"] + L["R6"],
     f"{L['R4']} caught by quantity, {L['R6']} by refund-vs-quantity (it claims all units of a multi-unit line)"),
    ("product category variants", truth["product_category_variants"], L["P1"], ""),
    ("stale product rows", truth["product_stale_duplicate_rows"], L["P2"], ""),
    ("price same-day reloads", truth["price_same_day_reloads"], L["PH1"], ""),
], columns=["injected problem", "injected", "detected", "note"])
score["match"] = (score.injected == score.detected).map({True: "yes", False: "explained"})
print(score.to_string(index=False))
ok_sales = abs(con.sql("SELECT sum(order_total) FROM orders").fetchall()[0][0] - truth["true_net_sales_inr"]) < 0.01
print(f"\\nclean net sales equal the answer key to the paisa: {ok_sales} (Rs {truth['true_net_sales_inr']:,.2f})")
ts_ok = con.sql(f\"\"\"SELECT count(*) FILTER (WHERE date_trunc('minute', o.order_ts) = date_trunc('minute', t.order_ts)), count(*)
                     FROM orders o JOIN read_csv('{(TRUTH / 'orders_true.csv').as_posix()}', types = {{'order_ts': 'TIMESTAMP'}}) t USING (order_id)\"\"\").fetchall()[0]
print(f"order timestamps equal to the minute: {ts_ok[0]:,} of {ts_ok[1]:,}")"""),
    ("md", """\
## 10. First SQL pass on the clean tables: CTEs and window functions
Monthly net sales **ex-GST** (the revenue finance reports) by financial year, with a running FY total (`SUM() OVER`), month-on-month
change (`LAG`) and the channel ranking each month (`RANK`). The monthly figures must add back to the order-line total."""),
    ("code", """\
monthly = sql(\"\"\"
WITH lines AS (
    SELECT o.order_date, o.channel, l.net_ex_gst
    FROM order_lines l JOIN orders o USING (order_id)
    WHERE o.status NOT IN ('CANCELLED', 'VOIDED')                 -- cancelled before dispatch: never a sale
),
m AS (
    SELECT date_trunc('month', order_date) AS month,
           'FY' || (year(order_date + INTERVAL 9 MONTH) % 100) AS fy,
           sum(net_ex_gst) AS net_ex_gst
    FROM lines GROUP BY ALL
)
SELECT month, fy, round(net_ex_gst / 1e5, 2) AS net_lakh,
       round(sum(net_ex_gst) OVER (PARTITION BY fy ORDER BY month) / 1e7, 2) AS fy_running_crore,
       round(100 * (net_ex_gst / lag(net_ex_gst) OVER (ORDER BY month) - 1), 1) AS mom_pct,
       round(100 * (net_ex_gst / lag(net_ex_gst, 12) OVER (ORDER BY month) - 1), 1) AS yoy_pct
FROM m ORDER BY month\"\"\")
print(monthly.to_string(index=False))
fy = sql(\"\"\"
SELECT 'FY' || (year(o.order_date + INTERVAL 9 MONTH) % 100) AS fy, count(DISTINCT o.order_id) AS orders,
       round(sum(l.net_ex_gst) / 1e7, 2) AS net_ex_gst_crore, round(sum(l.gst_amount) / 1e7, 2) AS gst_crore
FROM order_lines l JOIN orders o USING (order_id) WHERE o.status NOT IN ('CANCELLED', 'VOIDED') GROUP BY 1 ORDER BY 1\"\"\")
print()
print(fy.to_string(index=False))
print(f"\\nFY26 vs FY25 net sales ex-GST: {fy.net_ex_gst_crore[1] / fy.net_ex_gst_crore[0] - 1:+.1%}")
tie = con.sql(\"\"\"
WITH l AS (SELECT o.order_date, l.net_ex_gst FROM order_lines l JOIN orders o USING (order_id) WHERE o.status NOT IN ('CANCELLED', 'VOIDED')),
m AS (SELECT date_trunc('month', order_date) AS month, sum(net_ex_gst) AS s FROM l GROUP BY 1)
SELECT (SELECT sum(s) FROM m) AS months_added, (SELECT sum(net_ex_gst) FROM l) AS line_total\"\"\").fetchall()[0]
print(f"24 months added up: Rs {tie[0]:,.2f}; line total: Rs {tie[1]:,.2f}; tie: {abs(tie[0] - tie[1]) < 0.01}")
rank = sql(\"\"\"
WITH c AS (SELECT date_trunc('quarter', o.order_date) AS qtr, o.channel, sum(l.net_ex_gst) AS s
           FROM order_lines l JOIN orders o USING (order_id) WHERE o.status NOT IN ('CANCELLED', 'VOIDED') GROUP BY ALL)
SELECT strftime(qtr, '%Y-%m') AS quarter_start, channel, round(100 * s / sum(s) OVER (PARTITION BY qtr), 1) AS share_pct,
       rank() OVER (PARTITION BY qtr ORDER BY s DESC) AS rnk
FROM c QUALIFY qtr IN (SELECT min(qtr) FROM c UNION SELECT max(qtr) FROM c) ORDER BY qtr, rnk\"\"\")
print()
print(rank.to_string(index=False))"""),
    ("md", "## 11. Validation checks (from `clean.py`, which exits with an error if any fails)"),
    ("code", """\
checks = pd.DataFrame(json.loads((CLEAN / "validation.json").read_text()))
print(checks.to_string(index=False))
print(f"\\n{checks.passed.sum()} of {len(checks)} checks passed")"""),
    ("md", """\
## What this notebook establishes
- The six systems disagree on time zones, identities, versions and even whether a price includes tax. Each problem is fixed by a
  named SQL rule, and the DQ log, the quarantine and the revenue bridge show what every rule did.
- Scored against the generator's answer key, the clean orders, timestamps, statuses, totals and net sales match exactly; the counts
  that differ are explained by data that was never in the extracts (customers created after the CRM cut-off) or by copies.
- Tomorrow: the warehouse. A star schema with a slowly changing customer dimension (city moves, tier upgrades), an effective-dated
  product price, and facts at order-line grain, then the first EDA on it."""),
]


SETUP02 = SETUP + """\
WH = ROOT / "data/warehouse"
for f in sorted(WH.glob("*.parquet")):
    con.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_parquet('{f.as_posix()}')")
crore = lambda x: f"Rs {x / 1e7:,.2f} cr"
"""

NB02 = [
    ("md", """\
# 02 · The warehouse, and a first look at the business

**Question for this notebook:** does the star schema hold together (grain, keys, history, tie-out to the clean tables), and what does
HomeCo's business look like once every number comes from one place?

`src/build_warehouse.py` builds the schema in DuckDB SQL from the clean tables and stops if any of its tests fails. This notebook
reads only the warehouse (and, in section 3, the answer key to score one inference)."""),
    ("code", SETUP02),
    ("md", """\
## 1. The schema
Five dimensions and five facts. The grain is the first thing to agree on: `fact_sales` is one row per order **line**, `fact_orders` one
row per order, so order-level measures (shipping, order counts) come from `fact_orders` and product measures from `fact_sales`.

```
                 dim_date ──┐            ┌── dim_product ──< dim_price (sku, valid_from → valid_to, GST rate in force)
                            │            │
 dim_customer (SCD2) ──< fact_sales >────┤        fact_orders ──< fact_payments
   customer_sk = version    │            └── dim_store        fact_orders ──< fact_shipments
   0 = guest, -1 = not in CRM                                  fact_sales  ──< fact_returns
```"""),
    ("code", """\
grain = {"dim_date": "calendar day", "dim_store": "store", "dim_product": "SKU", "dim_price": "SKU price period (split at GST changes)",
         "dim_customer": "customer version (SCD2)", "fact_sales": "order line", "fact_orders": "order",
         "fact_payments": "payment event", "fact_shipments": "shipment", "fact_returns": "returned line"}
schema = pd.DataFrame([{"table": t, "grain": g, "rows": con.sql(f"SELECT count(*) FROM {t}").fetchall()[0][0],
                        "columns": len(con.sql(f"SELECT * FROM {t} LIMIT 0").columns)} for t, g in grain.items()])
print(schema.to_string(index=False))"""),
    ("md", "## 2. Warehouse tests\nKeys, foreign keys, row conservation, tie-outs to the paisa, SCD2 integrity, price and tax as-of joins."),
    ("code", """\
tests = pd.DataFrame(json.loads((WH / "tests.json").read_text()))
print(tests.to_string(index=False))
print(f"\\n{tests.passed.sum()} of {len(tests)} tests passed")"""),
    ("md", """\
## 3. The customer dimension remembers history (SCD Type 2)
The CRM keeps only a customer's **current** city and tier, and its change log stores only the **new** value. A Type 1 dimension
(overwrite) would file a customer's 2024 orders under the city they moved to in 2025, and under the Gold tier they earned months later.
The Type 2 dimension opens a new version at every change, and each order joins to the version in force when it was placed
(`ASOF JOIN ... ON order_ts >= valid_from`).

Two gaps had to be filled. A mover's city **before** the move is not recorded anywhere, so it is inferred from the store city they
shopped in most before the move. And 20 upgrades shown in the CRM master are missing from the log (the master was refreshed after
the log was cut); the tier rule, which reproduces every logged upgrade to within a minute, dates them."""),
    ("code", """\
print(sql(\"\"\"
SELECT city_source, count(*) AS versions, count(DISTINCT customer_id) AS customers
FROM dim_customer WHERE customer_sk > 0 GROUP BY 1 ORDER BY 2 DESC\"\"\").to_string(index=False))
print()
print(sql(\"\"\"
SELECT version AS versions_per_customer, count(*) AS customers
FROM (SELECT customer_id, max(version) AS version FROM dim_customer WHERE customer_sk > 0 GROUP BY 1) GROUP BY 1 ORDER BY 1\"\"\").to_string(index=False))

# score the pre-move city inference against the generator's answer key
con.execute(f"CREATE VIEW truth_moves AS SELECT * FROM read_csv('{(TRUTH / 'city_moves.csv').as_posix()}')")
score = sql(\"\"\"
WITH t AS (SELECT x.customer_id, any_value(m.home_city) AS home_city
           FROM truth_moves m JOIN customer_xref x ON x.source_customer_id = m.true_customer_id GROUP BY 1),
first_version AS (SELECT customer_id, city, city_source FROM dim_customer WHERE version = 1 AND customer_sk > 0)
SELECT CASE WHEN f.city_source LIKE 'unknown%' THEN 'left as Unknown (no store orders before the move)'
            WHEN f.city = t.home_city THEN 'inferred correctly' ELSE 'inferred wrongly' END AS outcome,
       count(*) AS movers
FROM t JOIN first_version f USING (customer_id) GROUP BY 1 ORDER BY 2 DESC\"\"\")
print()
print(score.to_string(index=False))
inferred = score[score.outcome.str.startswith("inferred")].movers.sum()
print(f"\\nprecision of the inference where it was made: {score.set_index('outcome').movers.get('inferred correctly', 0) / inferred:.1%}")
# 'Unknown' only matters where an order points at that version
unk = sql(\"\"\"
SELECT count(DISTINCT d.customer_id) AS movers_with_unknown_city_orders, count(DISTINCT fs.order_id) AS orders,
       round(sum(fs.realised_ex_gst) / 1e5, 2) AS realised_lakh,
       round(100 * sum(fs.realised_ex_gst) / (SELECT sum(realised_ex_gst) FROM fact_sales WHERE customer_sk > 0), 2) AS pct_of_customer_sales
FROM fact_sales fs JOIN dim_customer d USING (customer_sk) WHERE d.city = 'Unknown' AND d.customer_sk > 0\"\"\")
print()
print(unk.to_string(index=False))"""),
    ("md", "One customer's history: the rows a Type 1 dimension would have overwritten."),
    ("code", """\
example = con.sql(\"\"\"
SELECT customer_id FROM dim_customer WHERE customer_sk > 0 AND city_source = 'inferred from store orders'
  AND customer_id IN (SELECT customer_id FROM dim_customer WHERE loyalty_tier = 'Gold')
ORDER BY customer_id LIMIT 1\"\"\").fetchall()[0][0]
print(sql(f\"\"\"
SELECT customer_sk, version, city, loyalty_tier, city_source, valid_from, valid_to, is_current
FROM dim_customer WHERE customer_id = '{example}' ORDER BY version\"\"\").to_string(index=False))
print()
print(sql(f\"\"\"
SELECT fo.order_ts, fo.channel, fo.store_id, round(fo.net_ex_gst) AS net_ex_gst, d.city AS city_then, d.loyalty_tier AS tier_then
FROM fact_orders fo JOIN dim_customer d USING (customer_sk) WHERE fo.customer_id = '{example}' ORDER BY fo.order_ts\"\"\").to_string(index=False))"""),
    ("md", "How much would a Type 1 dimension misreport? Realised sales by the attribute **at order time** vs the **current** value."),
    ("code", """\
drift = sql(\"\"\"
WITH s AS (
    SELECT fs.realised_ex_gst, d.city AS city_then, d.loyalty_tier AS tier_then, cur.city AS city_now, cur.loyalty_tier AS tier_now
    FROM fact_sales fs
    JOIN dim_customer d ON d.customer_sk = fs.customer_sk
    JOIN dim_customer cur ON cur.customer_id = d.customer_id AND cur.is_current
    WHERE fs.customer_sk > 0)
SELECT round(100 * sum(realised_ex_gst) FILTER (WHERE city_then <> city_now) / sum(realised_ex_gst), 2) AS pct_sales_city_differs,
       round(100 * sum(realised_ex_gst) FILTER (WHERE city_then <> city_now AND city_then <> 'Unknown') / sum(realised_ex_gst), 2) AS pct_known_other_city,
       round(100 * sum(realised_ex_gst) FILTER (WHERE tier_then <> tier_now) / sum(realised_ex_gst), 2) AS pct_sales_tier_differs,
       round(sum(realised_ex_gst) FILTER (WHERE tier_now = 'Gold') / 1e7, 2) AS gold_now_crore,
       round(sum(realised_ex_gst) FILTER (WHERE tier_then = 'Gold') / 1e7, 2) AS gold_at_order_time_crore
FROM s\"\"\")
print(drift.to_string(index=False))
d = drift.iloc[0]
print(f"\\nA Type 1 dimension would credit Gold members with {d.gold_now_crore / d.gold_at_order_time_crore:.1f}x the sales they made while Gold.")"""),
    ("md", """\
## 4. From booked to realised sales
`fact_sales` carries four measures so that every team's number has a place: **booked** (every order not cancelled, the
e-commerce team's view), minus **RTO** (parcels refused at the door), minus **refunds** on returns, equals **realised** sales,
the revenue the business kept. All ex-GST."""),
    ("code", """\
fy_bridge = sql(\"\"\"
SELECT d.fy,
       count(DISTINCT fs.order_id) FILTER (WHERE fs.booked_ex_gst > 0) AS orders,
       round(sum(fs.booked_ex_gst) / 1e7, 2) AS booked_cr,
       round(sum(fs.rto_ex_gst) / 1e7, 2) AS rto_cr,
       round(sum(fs.refund_ex_gst) FILTER (WHERE fs.status IN ('DELIVERED', 'COMPLETED')) / 1e7, 2) AS refunds_cr,
       round(sum(fs.realised_ex_gst) / 1e7, 2) AS realised_cr,
       round(100 * sum(fs.realised_margin_ex_gst) / sum(fs.realised_ex_gst), 1) AS margin_pct
FROM fact_sales fs JOIN dim_date d USING (date_key) GROUP BY 1 ORDER BY 1\"\"\")
print(fy_bridge.to_string(index=False))
g = fy_bridge.set_index("fy")
print(f"\\nrealised growth FY26 vs FY25: {g.realised_cr['FY26'] / g.realised_cr['FY25'] - 1:+.1%};"
      f" booked growth: {g.booked_cr['FY26'] / g.booked_cr['FY25'] - 1:+.1%}")
print(f"RTO + refunds take {100 * (1 - g.realised_cr.sum() / g.booked_cr.sum()):.1f}% of booked sales over the two years")"""),
    ("md", "## 5. Monthly trend: FY26 against FY25, month by month"),
    ("code", """\
m = sql(\"\"\"
WITH m AS (
    SELECT d.fy, d.fiscal_month, any_value(strftime(d.month_start, '%b')) AS mon, sum(fs.realised_ex_gst) AS realised
    FROM fact_sales fs JOIN dim_date d USING (date_key) GROUP BY 1, 2)
SELECT fy, fiscal_month, mon, round(realised / 1e5, 1) AS realised_lakh,
       round(100 * (realised / lag(realised) OVER (PARTITION BY fiscal_month ORDER BY fy) - 1), 1) AS yoy_pct
FROM m ORDER BY fy, fiscal_month\"\"\")
wide = m.pivot(index=["fiscal_month", "mon"], columns="fy", values="realised_lakh").reset_index()
wide["yoy_pct"] = m[m.fy == "FY26"].yoy_pct.values
print(wide.to_string(index=False))
peak = m.loc[m.groupby("fy").realised_lakh.idxmax()][["fy", "mon", "realised_lakh"]]
print("\\npeak month per FY:"); print(peak.to_string(index=False))
fig, ax = plt.subplots(figsize=(8.5, 3.6))
for fy_, col, lw in [("FY25", MUTED, 1.8), ("FY26", ACCENT, 2.4)]:
    sub = m[m.fy == fy_]
    ax.plot(sub.fiscal_month, sub.realised_lakh, color=col, lw=lw, marker="o", ms=3.5)
    ax.text(12.15, sub.realised_lakh.iloc[-1], fy_, color=col, va="center", fontsize=9, fontweight="bold")
ax.set_xticks(range(1, 13), wide.mon); ax.set_xlim(0.7, 12.8)
ax.set_ylabel("realised sales ex-GST (Rs lakh)")
ax.set_title(f"FY26 realised sales {g.realised_cr['FY26'] / g.realised_cr['FY25'] - 1:+.0%} on FY25; both years peak in {peak.mon.iloc[1]}",
             loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(IMG / "02_monthly_realised_sales.png"); plt.show()"""),
    ("md", """\
## 6. Diwali, aligned by days to Diwali
Diwali fell on 31 Oct 2024 and 20 Oct 2025, eleven days apart, so comparing October with October mixes the festive build-up with the
post-Diwali lull. `dim_date.days_to_diwali` aligns the two seasons. Booked sales (the demand signal) as a 7-day centred average."""),
    ("code", """\
dw = sql(\"\"\"
WITH daily AS (
    SELECT d.fy, d.days_to_diwali, d.date, coalesce(sum(fs.booked_ex_gst), 0) AS booked
    FROM dim_date d LEFT JOIN fact_sales fs USING (date_key)
    WHERE d.days_to_diwali BETWEEN -63 AND 33 GROUP BY ALL),
base AS (SELECT fy, avg(booked) AS base FROM daily WHERE days_to_diwali BETWEEN -63 AND -43 GROUP BY 1)
SELECT fy, days_to_diwali, date, booked,
       avg(booked) OVER (PARTITION BY fy ORDER BY days_to_diwali ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING) / base AS idx_7d
FROM daily JOIN base USING (fy) ORDER BY fy, days_to_diwali\"\"\")
dw = dw[dw.days_to_diwali.between(-60, 30)]
pk = dw.loc[dw.groupby("fy").idx_7d.idxmax()][["fy", "days_to_diwali", "date", "idx_7d"]]
lull = dw[dw.days_to_diwali.between(5, 25)].groupby("fy").idx_7d.min().round(2)
print("peak of the 7-day average, indexed to the baseline (60 to 43 days before Diwali = 1.0):")
print(pk.assign(idx_7d=pk.idx_7d.round(2)).to_string(index=False))
print("\\nlowest point 5-25 days after Diwali:"); print(lull.to_string())
fig, ax = plt.subplots(figsize=(8.5, 3.6))
for fy_, col in [("FY25", MUTED), ("FY26", ACCENT)]:
    sub = dw[dw.fy == fy_]
    ax.plot(sub.days_to_diwali, sub.idx_7d, color=col, lw=2.2)
    r = pk[pk.fy == fy_].iloc[0]
    ax.annotate(f"{fy_}: {r.idx_7d:.2f}x, {abs(r.days_to_diwali)} days before", (r.days_to_diwali, r.idx_7d),
                xytext=(-10, 6 if fy_ == "FY25" else -16), textcoords="offset points", color=col, fontsize=9, ha="right")
ax.set_ylim(top=dw.idx_7d.max() + .35)
ax.axvline(0, color=INK, lw=.8); ax.text(0.8, ax.get_ylim()[0] + .05, "Diwali", fontsize=9)
ax.axhline(1, color=INK, lw=.5, ls=":")
ax.set_xlabel("days to Diwali"); ax.set_ylabel("booked sales, 7-day avg ÷ baseline")
ax.set_title("Aligned on the festival, the two seasons have the same shape: build-up, peak, then a lull", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(IMG / "02_diwali_aligned.png"); plt.show()"""),
    ("md", "## 7. Weekday pattern and order value by channel"),
    ("code", """\
wk = sql(\"\"\"
WITH daily AS (SELECT d.date, d.day_name, d.iso_dow, sum(fo.net_ex_gst) FILTER (WHERE NOT fo.is_cancelled) AS booked
               FROM dim_date d JOIN fact_orders fo USING (date_key) GROUP BY ALL)
SELECT day_name, round(avg(booked) / 1e5, 2) AS avg_booked_lakh,
       round(avg(booked) / avg(avg(booked)) OVER (), 2) AS index_vs_avg_day
FROM daily GROUP BY day_name, iso_dow ORDER BY iso_dow\"\"\")
print(wk.to_string(index=False))
weekend_lift = wk.avg_booked_lakh[5:].mean() / wk.avg_booked_lakh[:5].mean() - 1
print(f"\\nan average weekend day books {weekend_lift:+.0%} on an average weekday")
print()
aov = sql(\"\"\"
SELECT channel, count(*) AS orders,
       round(avg(net_ex_gst)) AS mean_aov, round(quantile_cont(net_ex_gst, 0.5)) AS median_aov,
       round(quantile_cont(net_ex_gst, 0.9)) AS p90_aov, round(avg(units), 2) AS units_per_order,
       round(100 * avg((coupon_code IS NOT NULL)::INT), 1) AS coupon_pct
FROM fact_orders WHERE NOT is_cancelled GROUP BY 1 ORDER BY mean_aov DESC\"\"\")
print(aov.to_string(index=False))"""),
    ("md", "## 8. Categories: where the margin is made and where it leaks back"),
    ("code", """\
cat = sql(\"\"\"
SELECT p.category,
       round(sum(fs.realised_ex_gst) / 1e7, 2) AS realised_cr,
       round(100 * sum(fs.realised_ex_gst) / sum(sum(fs.realised_ex_gst)) OVER (), 1) AS share_pct,
       round(100 * sum(fs.realised_margin_ex_gst) / sum(fs.realised_ex_gst), 1) AS margin_pct,
       round(100 * sum(fs.returned_qty) FILTER (WHERE fs.channel <> 'Store') / sum(fs.qty) FILTER (WHERE fs.channel <> 'Store' AND fs.status = 'DELIVERED'), 1) AS online_return_pct,
       round(100 * sum(fs.returned_qty) FILTER (WHERE fs.channel = 'Store') / sum(fs.qty) FILTER (WHERE fs.status = 'COMPLETED'), 1) AS store_return_pct
FROM fact_sales fs JOIN dim_product p USING (product_key) GROUP BY 1 ORDER BY realised_cr DESC\"\"\")
print(cat.to_string(index=False))
fig, ax = plt.subplots(figsize=(8.5, 3.8))
ax.scatter(cat.online_return_pct, cat.margin_pct, s=cat.realised_cr * 90, color=ACCENT, alpha=.55, edgecolor=INK, lw=.6)
for r in cat.itertuples():
    ax.annotate(f"{r.category} (Rs {r.realised_cr:.1f} cr)", (r.online_return_pct, r.margin_pct),
                xytext=(((r.realised_cr * 90) ** .5 / 2 + 4) * (-1 if r.category == "Tableware" else 1), -3),
                textcoords="offset points", fontsize=8.5, ha="right" if r.category == "Tableware" else "left")
ax.set_xlabel("online units returned (% of delivered units)"); ax.set_ylabel("realised gross margin (%)")
ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0)); ax.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
hi = cat.loc[cat.online_return_pct.idxmax()]
ax.set_title(f"{hi.category} has the highest online return rate ({hi.online_return_pct:.1f}%); bubble size = realised sales",
             loc="left", fontsize=11)
ax.set_xlim(cat.online_return_pct.min() - 1, cat.online_return_pct.max() + 2.6)
fig.tight_layout(); fig.savefig(IMG / "02_category_margin_returns.png"); plt.show()"""),
    ("md", "## 9. Customers: how often they come back, and how concentrated sales are"),
    ("code", """\
freq = sql(\"\"\"
WITH c AS (SELECT customer_id, count(*) AS orders, sum(net_ex_gst) AS spend
           FROM fact_orders WHERE customer_sk > 0 AND NOT is_cancelled GROUP BY 1)
SELECT CASE WHEN orders >= 5 THEN '5+' ELSE orders::VARCHAR END AS orders_in_two_years, count(*) AS customers,
       round(100 * count(*) / sum(count(*)) OVER (), 1) AS pct_customers,
       round(100 * sum(spend) / sum(sum(spend)) OVER (), 1) AS pct_spend
FROM c GROUP BY 1 ORDER BY 1\"\"\")
print(freq.to_string(index=False))
conc = sql(\"\"\"
WITH c AS (SELECT d.customer_id, sum(fs.realised_ex_gst) AS spend
           FROM fact_sales fs JOIN dim_customer d USING (customer_sk) WHERE fs.customer_sk > 0 GROUP BY 1),
r AS (SELECT spend, ntile(10) OVER (ORDER BY spend DESC) AS decile FROM c)
SELECT decile, count(*) AS customers, round(100 * sum(spend) / sum(sum(spend)) OVER (), 1) AS pct_of_customer_sales
FROM r GROUP BY 1 ORDER BY 1\"\"\")
print()
print(conc.to_string(index=False))
gaps = sql(\"\"\"
SELECT round(quantile_cont(days_since_prev_order, 0.5)) AS median_days_between_orders,
       round(quantile_cont(days_since_prev_order, 0.25)) AS p25, round(quantile_cont(days_since_prev_order, 0.75)) AS p75
FROM fact_orders WHERE days_since_prev_order IS NOT NULL\"\"\")
print(); print(gaps.to_string(index=False))
guest = sql(\"\"\"
SELECT round(100 * sum(realised_ex_gst) FILTER (WHERE customer_sk = 0) / sum(realised_ex_gst), 1) AS guest_pct_of_sales,
       round(100 * sum(realised_ex_gst) FILTER (WHERE customer_sk = 0 AND channel = 'Store') / sum(realised_ex_gst) FILTER (WHERE channel = 'Store'), 1) AS guest_pct_of_store_sales
FROM fact_sales\"\"\")
print(); print(guest.to_string(index=False))"""),
    ("md", "## 10. First findings, computed"),
    ("code", """\
top = conc.iloc[0]
one = freq.set_index("orders_in_two_years").loc["1"]
ch = aov.set_index("channel")
findings = [
    f"Realised sales ex-GST: {crore(g.realised_cr['FY25'] * 1e7)} in FY25 and {crore(g.realised_cr['FY26'] * 1e7)} in FY26 "
    f"({g.realised_cr['FY26'] / g.realised_cr['FY25'] - 1:+.1%}); RTO and refunds take {100 * (1 - g.realised_cr.sum() / g.booked_cr.sum()):.1f}% of booked sales.",
    f"Gross margin on realised sales: {g.margin_pct['FY25']}% in FY25, {g.margin_pct['FY26']}% in FY26 (current cost, a stated limitation).",
    f"Diwali: the 7-day average peaks at {pk.idx_7d.iloc[0]:.2f}x baseline in FY25 and {pk.idx_7d.iloc[1]:.2f}x in FY26, "
    f"{abs(pk.days_to_diwali.iloc[0])} and {abs(pk.days_to_diwali.iloc[1])} days before the festival.",
    f"{hi.category}: highest online return rate ({hi.online_return_pct:.1f}%); the store rate is "
    f"{(cat.store_return_pct / cat.online_return_pct).min():.0%}-{(cat.store_return_pct / cat.online_return_pct).max():.0%} of the online rate in every category.",
    f"Weekends: an average Saturday or Sunday books {weekend_lift:+.0%} on an average weekday.",
    f"Guests (no loyalty number) make {guest.guest_pct_of_store_sales[0]}% of store sales, so store-customer analyses see only part of the store.",
    f"{one.pct_customers}% of customers ordered once in two years; the top 10% of customers make {top.pct_of_customer_sales}% of customer sales.",
    f"A Type 1 customer dimension would credit Gold members with {d.gold_now_crore / d.gold_at_order_time_crore:.1f}x the sales they made while Gold "
    f"and misfile {d.pct_sales_tier_differs}% of customer sales by tier and {d.pct_sales_city_differs}% by city.",
    f"Marketplace orders have the highest median value (Rs {ch.median_aov['Marketplace']:,.0f}) vs Store Rs {ch.median_aov['Store']:,.0f}."
    if ch.median_aov.idxmax() == "Marketplace" else
    f"Highest median order value: {ch.median_aov.idxmax()} (Rs {ch.median_aov.max():,.0f}); lowest: {ch.median_aov.idxmin()} (Rs {ch.median_aov.min():,.0f}).",
]
for f_ in findings:
    print("-", f_)"""),
    ("md", """\
## What this notebook establishes
- The warehouse passes every test: keys, foreign keys, row conservation, tie-outs to the paisa, SCD2 integrity, and as-of joins for
  price and GST. Any query tomorrow starts from numbers that already reconcile.
- History matters: the SCD2 dimension changes which city and tier a meaningful share of sales belongs to, and the two gaps in the CRM
  history (pre-move city, missing upgrades) are filled by rules that were scored or tested, not guessed.
- Questions this raises for tomorrow's SQL deep-dive: why margin rose between the years (mix, price changes or the GST cut), whether the
  Gold uplift survives once tier is taken at order time (Q11), and how much of the FY26 growth comes from new stores vs like-for-like (Q3)."""),
]

SETUP03 = """\
from pathlib import Path
import json, sys
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import numpy as np
import pandas as pd

ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
sys.path.insert(0, str(ROOT / "src"))
import run_queries as rq                       # the same code that writes data/answers and runs the tie-outs

IMG = ROOT / "images"
pd.set_option("display.width", 180, "display.max_colwidth", 60, "display.max_columns", 16)
plt.rcParams.update({"figure.dpi": 110, "savefig.dpi": 150, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": .25, "font.size": 10, "svg.hashsalt": "sqlcase"})
INK, ACCENT, GOOD, BAD, MUTED = "#111827", "#7c3aed", "#059669", "#dc2626", "#9ca3af"
con = rq.connect()
sql = lambda s: con.sql(s).df()
crore = lambda x: f"Rs {x / 1e7:,.2f} cr"
lakh = lambda x: f"Rs {x / 1e5:,.1f} lakh"
Q = {p.stem[:3]: p for p in sorted((ROOT / "sql").glob("q*.sql"))}
def ask(q, show=True):
    df = sql(Q[q].read_text())
    if show:
        print(rq.header(Q[q])["title"]); print(df.to_string(index=False))
    return df
"""

NB03 = [
    ("md", """\
# 03 · SQL deep-dive: the 24 leadership questions

Every answer below comes from a standalone DuckDB SQL file in `sql/` (one per question, with its grain, techniques and tie-out
written in the header). `src/run_queries.py` runs the same files, saves the answers to `data/answers/` and stops if any of the
17 tie-out checks fails, so the numbers in this notebook are the numbers the dashboard will show on Friday.

Measures are ex-GST unless a question is about cash. **Realised** sales = booked − return-to-origin − refunds (what finance reports)."""),
    ("code", SETUP03),
    ("md", "## 0. Run all 24 queries and tie them out"),
    ("code", """\
answers = rq.run_all(con)
checks = pd.DataFrame(rq.checks(con, answers))
print(); print(checks.to_string(index=False))
assert checks["pass"].all(), "a tie-out failed"
print(f"\\n{checks['pass'].sum()}/{len(checks)} tie-out checks passed")"""),
    ("md", "## A. Sales performance\n### Q1 · Monthly sales and FY growth"),
    ("code", """\
q1 = ask("q01")
fy = q1.groupby("fy").agg(orders=("orders", "sum"), booked=("booked_ex_gst", "sum"), realised=("realised_ex_gst", "sum"))
fy["aov"] = fy.booked / fy.orders
print(); print(fy.round(0).to_string())
g_sales, g_orders, g_aov = (fy.loc["FY26"] / fy.loc["FY25"] - 1)[["realised", "orders", "aov"]]
print(f"\\nFY26 vs FY25: realised {g_sales:+.1%}, orders {g_orders:+.1%}, AOV {g_aov:+.1%}  -> growth is volume, not basket size")"""),
    ("md", "### Q2 · Channel mix by quarter"),
    ("code", """\
q2 = ask("q02")
mix = q2.pivot(index="fiscal_quarter", columns="channel", values="share_pct")
print(); print(mix.to_string())
store_shift = mix["Store"].iloc[-1] - mix["Store"].iloc[0]"""),
    ("md", """\
### Q3 · Like-for-like growth
A store that opened in January 2025 "grows" by over 1,000% simply because it traded 2.5 months in FY25. Growth has to be split
into like-for-like stores (open all 24 months), store openings and closings, and online."""),
    ("code", """\
q3 = ask("q03")
t = q3.set_index("store_group")
lfl = t.loc["1 Like-for-like stores"]
total_growth = t.loc["5 Total", "growth_rs"]
contrib = (t.drop("5 Total").growth_rs / total_growth * 100).round(1)
print("\\nshare of the FY26 increase:"); print(contrib.to_string())
fig, ax = plt.subplots(figsize=(8.2, 3.8))
labels = ["FY25", "Like-for-like\\nstores", "New stores", "Closed store", "Online", "FY26"]
vals = [t.loc["5 Total", "fy25_realised"], *t.drop("5 Total").growth_rs.values, t.loc["5 Total", "fy26_realised"]]
bottom = 0
for i, (lab, v) in enumerate(zip(labels, vals)):
    if i in (0, len(vals) - 1):
        ax.bar(i, v / 1e7, color=INK); bottom = v; txt = f"{v / 1e7:.1f}"
    else:
        start = (bottom if i == 1 else start_next)
        ax.bar(i, v / 1e7, bottom=start / 1e7, color=GOOD if v >= 0 else BAD); start_next = start + v; txt = f"+{v / 1e7:.2f}"
    ax.text(i, (vals[0] if i == 0 else (start_next if 0 < i < len(vals) - 1 else v)) / 1e7 + 0.4, txt, ha="center", fontsize=9)
ax.set_xticks(range(len(labels)), labels); ax.set_ylabel("Rs crore, realised ex-GST")
ax.set_title(f"FY26 growth {t.loc['5 Total', 'growth_pct']:+.1f}%: online adds the most, like-for-like stores grow {lfl.growth_pct:+.1f}%", loc="left")
ax.set_ylim(0, vals[-1] / 1e7 * 1.12)
fig.tight_layout(); fig.savefig(IMG / "03_growth_bridge.png"); plt.show()"""),
    ("md", "### Q4 · Store productivity (FY26, annualised sales per sq ft)"),
    ("code", """\
q4 = ask("q04")
fmt = q4.groupby("format").agg(stores=("store_id", "count"), per_sqft=("format_avg_per_sqft", "first"))
print(); print(fmt.to_string())
top = q4.sort_values("annual_sales_per_sqft", ascending=False).iloc[0]
print(f"\\nHighest sales per sq ft: {top.store_id} {top.store_name} ({top.format}), Rs {top.annual_sales_per_sqft:,.0f}, "
      f"{top.vs_format_avg_pct:+.0f}% vs its format; months traded in FY26: {top.months_traded}")"""),
    ("md", "### Q5 · SKU margin concentration"),
    ("code", "q5 = ask('q05')"),
    ("md", "### Q6 · Diwali, aligned by days to the festival\nSame definition as notebook 02, so the SQL answer must reproduce its peaks (2.89x and 2.83x)."),
    ("code", """\
q6 = ask("q06", show=False)
pk = q6.loc[q6.groupby("fy").index_7d.idxmax(), ["fy", "days_to_diwali", "date", "index_7d"]]
print(pk.to_string(index=False))
fw = q6.groupby("fy").festival_window_to_date.max()
print(f"\\nBooked sales in the festival window (21 days before to 7 after): FY25 {crore(fw['FY25'])}, FY26 {crore(fw['FY26'])} ({fw['FY26'] / fw['FY25'] - 1:+.1%})")"""),
    ("md", """\
## B. Customers
### Q7 · New vs returning
The data starts on 1 Apr 2024, so every customer's first order in the data counts as "new", even a customer who has shopped since
2021. The returning share therefore climbs through FY25 partly because the data is warming up (left-censoring); FY26 is the fair read."""),
    ("code", """\
q7 = ask("q07")
ret = q7.groupby("fy").apply(lambda d: 100 * d.returning_sales.sum() / (d.new_sales.sum() + d.returning_sales.sum()), include_groups=False).round(1)
print("\\nreturning customers' share of customer sales:", ret.to_dict())"""),
    ("md", """\
### Q8 · Repeat rates, censored correctly
Two traps. (1) Customers who never come back have no second order, so `days_to_second <= 90` is NULL for them and `avg()`
silently drops them. (2) Recent cohorts have not had 365 days to come back. The query counts one-timers as "no" and shows a rate only
when the whole cohort quarter has been observed for the full window."""),
    ("code", """\
q8 = ask("q08")
naive = sql(\"\"\"
WITH f AS (
    SELECT customer_id, customer_order_seq,
           date_diff('day', order_date, lead(order_date) OVER (PARTITION BY customer_id ORDER BY customer_order_seq)) AS gap
    FROM fact_orders WHERE customer_sk > 0 AND customer_order_seq IS NOT NULL)
SELECT round(100 * avg((gap <= 365)::INT), 1) AS naive_365d_pct,                       -- NULL for one-timers: dropped
       round(100 * avg(coalesce(gap <= 365, false)::INT) FILTER (WHERE customer_id IN (
             SELECT customer_id FROM fact_orders WHERE customer_order_seq = 1 AND order_date <= DATE '2025-03-31')), 1) AS correct_365d_pct
FROM f WHERE customer_order_seq = 1\"\"\")
print(); print(naive.to_string(index=False))
r365 = q8.dropna(subset=["repeat_365d_pct"])
print(f"\\n365-day repeat (FY25 cohorts): {r365.repeat_365d_pct.min()}% to {r365.repeat_365d_pct.max()}% by quarter and first channel")"""),
    ("md", "### Q9 · Customer concentration (ties to notebook 02: top 10% = 39.2%)"),
    ("code", "q9 = ask('q09')"),
    ("md", "### Q10 · Omnichannel vs single-channel\nAn omnichannel customer has two or more orders by definition, so the fair comparison is the second block."),
    ("code", """\
q10 = ask("q10")
two = q10[q10.population.str.startswith("Customers with 2+")].set_index("segment")
print(f"\\n2+ order customers: omnichannel spend Rs {two.annual_spend['Omnichannel']:,.0f}/yr vs online-only Rs {two.annual_spend['Online only']:,.0f} "
      f"and store-only Rs {two.annual_spend['Store only']:,.0f}; orders/yr {two.orders_per_year['Omnichannel']} vs "
      f"{two.orders_per_year['Online only']} and {two.orders_per_year['Store only']}")"""),
    ("md", """\
### Q11 · Do customers spend more after a Gold upgrade?
The tier is taken at order time from the SCD2 dimension. A simple before/after is misleading: Gold is earned by spending Rs 20,000,
so the 180 days before the upgrade contain the burst of spend that earned it. Removing the qualifying order shrinks the gap, and the
rest needs a comparison group of customers who did not upgrade (Thursday)."""),
    ("code", """\
q11 = ask("q11")
b, a, bx = q11.avg_spend
print(f"\\nafter vs before: {a / b - 1:+.1%}; after vs before without the qualifying order: {a / bx - 1:+.1%}")"""),
    ("md", "### Q12 · City at order time vs current city"),
    ("code", """\
q12 = ask("q12")
print(f"\\n{q12.pct_customer_sales_in_another_city.iloc[0]}% of customer sales belong to a different city at order time than the customer's current city.")"""),
    ("md", "## C. Pricing, promotions and tax\n### Q13 · Coupon campaigns"),
    ("code", """\
q13 = ask("q13")
print(f"\\nTotal coupon discount cost, ex-GST: {crore(q13.discount_cost_ex_gst.sum())}")"""),
    ("md", "### Q14 · Welcome-coupon customers vs full-price customers"),
    ("code", "q14 = ask('q14')"),
    ("md", """\
### Q15 · GST cut pass-through
Full pass-through of a 12% → 5% cut lowers the GST-inclusive shelf price by 1 − 1.05/1.12 = 6.25%."""),
    ("code", """\
q15 = ask("q15")
sku_pt = sql(Q["q15"].read_text().split("SELECT brand_type, coalesce")[0] + "SELECT brand_type, pass_through FROM pt")
fig, ax = plt.subplots(figsize=(8.2, 3.6))
bins = np.arange(-0.025, 1.08, 0.05)          # centred on 0%, 5% ... 100%
for bt, col in [("National brand", ACCENT), ("Private label", GOOD)]:
    v = sku_pt[sku_pt.brand_type == bt].pass_through.clip(-0.05, 1.05)
    ax.hist(v, bins=bins, alpha=.75, color=col, label=f"{bt} ({len(v)} SKUs, avg {100 * v.mean():.0f}%)")
ax.xaxis.set_major_formatter(mtick.PercentFormatter(1.0)); ax.set_xlabel("share of the GST cut passed to the shelf price"); ax.set_ylabel("SKUs")
nb = q15[(q15.brand_type == "National brand") & (q15.category == "All four categories")].iloc[0]
ax.set_title(f"Private label passed on the full cut; national brands passed on {nb.avg_pass_through_pct:.0f}% on average", loc="left")
ax.legend(frameon=False, loc="upper center")
fig.tight_layout(); fig.savefig(IMG / "03_gst_pass_through.png"); plt.show()"""),
    ("md", """\
### Q16 · Did units rise in the categories with the cut? (difference-in-differences)
The 8 weeks after the cut contain Diwali, which lifts Home Decor and Tableware (both cut) more than the control categories.
A plain DiD would credit that festive lift to the tax cut, so the same calendar windows a year earlier act as a placebo."""),
    ("code", """\
q16 = ask("q16")
weekly = sql(\"\"\"
WITH grp AS (SELECT DISTINCT category, gst_rate = 0.05 AS treated FROM tax_rates
             WHERE effective_from = DATE '2025-09-22' OR (effective_to = DATE '9999-12-31' AND gst_rate = 0.18)),
x AS (
    SELECT CASE WHEN d.date >= DATE '2025-04-01' THEN 'FY26' ELSE 'FY25' END AS fy,
           floor(date_diff('day', CASE WHEN d.date >= DATE '2025-04-01' THEN DATE '2025-09-22' ELSE DATE '2024-09-22' END, d.date) / 7) AS wk,
           g.treated, s.qty
    FROM fact_sales s JOIN dim_date d USING (date_key) JOIN dim_product p USING (product_key) JOIN grp g USING (category)
    WHERE s.booked_ex_gst > 0)
SELECT fy, wk, sum(qty) FILTER (WHERE treated) / sum(qty) FILTER (WHERE NOT treated) AS ratio
FROM x WHERE wk BETWEEN -8 AND 7 GROUP BY ALL ORDER BY fy, wk\"\"\")
weekly["idx"] = weekly.groupby("fy").ratio.transform(lambda r: r / r[weekly.loc[r.index, "wk"] < 0].mean())
fig, ax = plt.subplots(figsize=(8.2, 3.6))
for fy_, col, lab in [("FY25", MUTED, "2024, same weeks (no tax change)"), ("FY26", ACCENT, "2025, GST cut on 22 Sep")]:
    w = weekly[weekly.fy == fy_]; ax.plot(w.wk, w.idx, marker="o", ms=3.5, color=col, lw=2); ax.text(7.2, w.idx.iloc[-1], lab, color=col, va="center", fontsize=9)
ax.axvline(-0.5, color=INK, lw=.8, ls="--"); ax.axhline(1, color=INK, lw=.6)
ax.set_xlabel("weeks from 22 Sep"); ax.set_ylabel("treated / control units\\n(pre-period = 1)"); ax.set_xlim(-8.5, 13)
net = q16.net_of_placebo_pct.iloc[0]
ax.set_title(f"Units in the cut categories rose {net:+.1f}% relative to control, net of the festive placebo", loc="left")
fig.tight_layout(); fig.savefig(IMG / "03_gst_cut_did.png"); plt.show()"""),
    ("md", """\
### Q17 · Units before and after a list-price increase
The obvious method (average each SKU's log change in units, keeping only SKUs with at least 5 units before) selects SKUs that
had a good month before the change, and they fall back the month after whatever the price did. The query pools the events instead
(ratio of sums against the category's own change)."""),
    ("code", """\
q17 = ask("q17")
naive17 = sql(Q["q17"].read_text().split("r AS (")[0] + \"\"\"
r AS (SELECT ln(sku_after / sku_before) - ln(cat_after / cat_before) AS d FROM w WHERE sku_before >= 5 AND sku_after > 0)
SELECT count(*) AS events, round(100 * (exp(avg(d)) - 1), 1) AS naive_net_change_pct FROM r\"\"\")
print(); print(naive17.to_string(index=False))
allp = q17.set_index("price_increase").loc["4 All increases"]
print(f"\\npooled: {int(allp.events)} increases averaging {allp.avg_increase_pct}%, units {allp.net_change_pct + 0.0:+.1f}% vs expected -> no measurable volume loss")"""),
    ("md", "## D. Operations\n### Q18 · Returns"),
    ("code", """\
q18 = ask("q18")
online = q18[q18.channel != "Store"].groupby("category")[["units_returned", "units_delivered"]].sum()
store = q18[q18.channel == "Store"].set_index("category")
cmp = pd.DataFrame({"online_pct": 100 * online.units_returned / online.units_delivered, "store_pct": store.return_rate_pct}).round(2)
print(); print(cmp.sort_values("online_pct", ascending=False).to_string())"""),
    ("md", "### Q19 · Courier performance"),
    ("code", """\
q19 = ask("q19")
reg = q19[q19.region != "All regions"].pivot(index="region", columns="courier", values="on_time_pct")
fig, ax = plt.subplots(figsize=(8.2, 3.6))
x = np.arange(len(reg)); w = .26
for i, (c, col) in enumerate(zip(reg.columns, [INK, MUTED, BAD])):
    ax.bar(x + (i - 1) * w, reg[c], w, color=col, label=c)
    for xi, v in zip(x, reg[c]): ax.text(xi + (i - 1) * w, v + 1, f"{v:.0f}", ha="center", fontsize=8)
ax.set_xticks(x, reg.index); ax.set_ylabel("on-time deliveries, %"); ax.set_ylim(0, 95); ax.legend(frameon=False, ncol=3, loc="upper left")
allr = q19[q19.region == "All regions"].set_index("courier")
ax.set_title(f"Courier C is on time {allr.on_time_pct['Courier C']:.0f}% of the time vs {allr.on_time_pct['Courier A']:.0f}% for A, in every region", loc="left")
fig.tight_layout(); fig.savefig(IMG / "03_courier_on_time.png"); plt.show()"""),
    ("md", "### Q20 · Return to origin: COD vs prepaid"),
    ("code", "q20 = ask('q20')"),
    ("md", "### Q21 · Payment failures and recovery"),
    ("code", "q21 = ask('q21')"),
    ("md", "### Q22 · Cancellations by payment method"),
    ("code", "q22 = ask('q22')"),
    ("md", """\
## E. Order-to-cash
### Q23 · Booked vs cash vs refunds, and receivables at month-end
The first version of the tie-out failed: cash captured in the query was Rs 12.6 lakh short of the payments table. The gap was COD and
marketplace cash collected in April 2026 for March orders, outside the calendar. That is exactly the receivable at 31 Mar 2026, and
it is now a check of its own."""),
    ("code", """\
q23 = ask("q23")
fig, ax = plt.subplots(figsize=(8.2, 3.6))
m = pd.to_datetime(q23.month, format="%b %Y")
ax.bar(m, q23.outstanding_marketplace / 1e5, width=22, color=ACCENT, label="Marketplace settlements in transit")
ax.bar(m, q23.outstanding_cod / 1e5, width=22, bottom=q23.outstanding_marketplace / 1e5, color=MUTED, label="COD with the courier")
ax.set_ylabel("Rs lakh at month-end"); ax.legend(frameon=False, loc="upper left")
mkt_share = q23.outstanding_marketplace.sum() / (q23.outstanding_marketplace + q23.outstanding_cod + q23.outstanding_other).sum()
ax.set_title(f"Marketplace settlements are {mkt_share:.0%} of month-end receivables; peaks follow Diwali", loc="left")
fig.tight_layout(); fig.savefig(IMG / "03_month_end_receivables.png"); plt.show()"""),
    ("md", "### Q24 · Marketplace settlement lag"),
    ("code", "q24 = ask('q24')"),
    ("md", "## Findings, computed"),
    ("code", """\
lfl_share = contrib["1 Like-for-like stores"]; online_share = contrib["4 Online (web, app, marketplace)"]
pl = q15[(q15.brand_type == "Private label") & (q15.category == "All four categories")].iloc[0]
did = q16.iloc[0]
c = q19[q19.region == "All regions"].set_index("courier")
cod = q20[(q20.pay_type == "COD") & (q20.channel == "All online")].iloc[0]
mk = q20[(q20.pay_type == "Marketplace") & (q20.channel == "All online")].iloc[0]
s24 = q24.set_index("delivery_quarter").loc["All"]
gold = q11.set_index("win").avg_spend
wc = q14.set_index("first_order_type")
findings = [
    f"Growth: realised sales {g_sales:+.1%} with orders {g_orders:+.1%} and AOV {g_aov:+.1%}. Like-for-like stores grew {lfl.growth_pct:+.1f}% "
    f"and supplied {lfl_share:.0f}% of the increase; online supplied {online_share:.0f}%. The store share of sales fell {abs(store_shift):.1f} points in two years.",
    f"Productivity: Express stores make Rs {fmt.per_sqft['Express']:,.0f} per sq ft a year vs Rs {fmt.per_sqft['Flagship']:,.0f} for Flagships. "
    f"The best store per sq ft, {top.store_id} ({top.store_name}), is the one that closed on 31 Dec 2025.",
    f"Margin concentration: in Home Decor one SKU ({q5.set_index('category').top_sku['Home Decor']}) makes "
    f"{q5.set_index('category').top_sku_share_pct['Home Decor']}% of category margin; elsewhere "
    f"{q5[q5.category != 'Home Decor'].pct_of_skus_for_80pct.min():.0f}-{q5[q5.category != 'Home Decor'].pct_of_skus_for_80pct.max():.0f}% of SKUs make 80%.",
    f"Diwali festival window: booked sales {fw['FY26'] / fw['FY25'] - 1:+.1%} year on year, peaks {pk.index_7d.iloc[0]:.2f}x and {pk.index_7d.iloc[1]:.2f}x baseline (ties to notebook 02).",
    f"Customers: 2+ order omnichannel customers spend Rs {two.annual_spend['Omnichannel']:,.0f} a year vs Rs {two.annual_spend['Online only']:,.0f} online-only; "
    f"returning customers make {ret['FY26']}% of FY26 customer sales.",
    f"Gold upgrade: spend in the 180 days after is {gold.iloc[1] / gold.iloc[0] - 1:+.0%} vs the 180 days before, and "
    f"{gold.iloc[1] / gold.iloc[2] - 1:+.0%} once the qualifying order is removed: no evidence yet that the tier lifts spend.",
    f"Welcome coupon: 180-day repeat {wc.repeat_180d_pct['Welcome coupon']}% vs {wc.repeat_180d_pct['Full price']}% for full-price first orders.",
    f"GST cut: private label passed on {pl.avg_pass_through_pct}% of the cut, national brands {nb.avg_pass_through_pct}% "
    f"({nb.pct_skus_full}% of their SKUs in full). Units in the cut categories rose {did.did_pct:+.1f}% vs control, "
    f"{did.net_of_placebo_pct:+.1f}% net of the festive placebo.",
    f"Price increases: {int(allp.events)} list-price rises averaging {allp.avg_increase_pct}% moved units {allp.net_change_pct + 0.0:+.1f}% vs expected.",
    f"Couriers: Courier C is on time {c.on_time_pct['Courier C']}% (median {c.median_days['Courier C']} days) vs {c.on_time_pct['Courier A']}% for A "
    f"and {c.on_time_pct['Courier B']}% for B.",
    f"RTO: {cod.rto_rate_pct}% of COD orders come back ({lakh(cod.rto_value_rs)}), vs {mk.rto_rate_pct}% on the marketplace and none prepaid.",
    f"Cash: marketplace cash arrives on a {s24.usual_settlement_day}, {s24.median_lag_days:.0f} days (median) after delivery; "
    f"about {lakh(s24.avg_cash_in_transit_rs)} is in transit on an average day.",
]
for f_ in findings:
    print("-", f_)"""),
    ("md", """\
## What this notebook establishes
- All 24 questions have a single SQL answer that ties to the warehouse (17 checks), so there is one number per question.
- Four answers changed once the trap was handled: repeat rates (NULLs and censoring), the Gold uplift (the qualifying order),
  the GST volume effect (a festive placebo) and price increases (selection on a good month).
- For Thursday: confidence intervals for the DiD and the price-increase estimate, a matched comparison group for the Gold upgrade,
  query plans for the heaviest queries, and a reconciliation of every answer back to the source extracts."""),
]

SETUP04 = SETUP03 + """\
import validate_stats as vs, reconcile_source as rs, profile_queries as pq
VAL = ROOT / "data/validation"
"""

NB04 = [
    ("md", """\
# 04 · Validation: can the 24 answers be trusted, and how sure are the three causal ones?

Wednesday produced 24 answers that tie to the warehouse. This notebook tests them from four other directions:

1. **Back to source.** An independent implementation in pandas reads the raw CSV extracts and must reproduce 12 headline numbers.
2. **The test chain.** Every check that runs between the raw files and a published answer, in one table.
3. **Statistics for the causal questions.** Q16 (GST cut → units), Q17 (price increase → units) and Q11 (Gold → spend) each got a
   point estimate on Wednesday. Here each gets a 95% interval, and Q11 gets a comparison group. The data are generated, so the true
   effects are known (+12% for the GST cut, zero for the other two): the last table checks whether each method finds them.
4. **Query plans.** Which joins DuckDB chose for every query, and one rewrite that removes a range join.

Code lives in `src/validate_stats.py`, `src/reconcile_source.py`, `src/profile_queries.py`; the inputs to the statistics are SQL
files in `sql/stats/`. This notebook calls the same functions."""),
    ("code", SETUP04),
    ("md", """\
## 1. Back to source: a second implementation, in pandas

`reconcile_source.py` does not import the cleaning code and uses no SQL. It re-applies the documented rules (latest CDC version per
order, test orders out, five timestamp formats to IST, one capture per gateway reference) to the raw CSVs and compares the result with
the warehouse and with the published answer files. **On its first run it disagreed by 3 orders.** The cause was the second
implementation, not the pipeline: one QA account's email is stored as `"  Qa4@Homeco-Test.In "`, and the pandas test was case-sensitive.
That is the point of an independent path: a disagreement forces you to find out which side is wrong."""),
    ("code", """\
rs.main()
steps = pd.read_csv(VAL / "source_steps.csv")
recon = pd.read_csv(VAL / "source_reconciliation.csv")
print(recon[["metric", "source_pandas", "warehouse", "answer", "answer_file", "difference", "pass"]]
      .to_string(index=False, float_format=lambda x: f"{x:,.2f}", na_rep=""))"""),
    ("md", """\
## 2. The test chain from raw file to answer

Each layer stops the build if one of its checks fails, so a published number has passed every row of this table."""),
    ("code", """\
clean_v = json.loads((ROOT / "data/clean/validation.json").read_text())
wh_t = json.loads((ROOT / "data/warehouse/tests.json").read_text())
ans_c = json.loads((ROOT / "data/answers/checks.json").read_text())
def n_pass(x):
    items = x if isinstance(x, list) else x.get("checks", x.get("tests", []))
    return sum(bool(i.get("pass", i.get("passed"))) for i in items), len(items)
stats_json = json.loads((VAL / "stats.json").read_text())
layers = [("Cleaning: validation checks (src/clean.py)", *n_pass(clean_v)),
          ("Warehouse: tests (src/build_warehouse.py)", *n_pass(wh_t)),
          ("Answers: tie-outs to the warehouse (src/run_queries.py)", *n_pass(ans_c)),
          ("Statistics inputs: tie-outs to Q11, Q16, Q17 (src/validate_stats.py)", *n_pass(stats_json["checks"])),
          ("Answers back to raw CSVs, independent code (src/reconcile_source.py)", int(recon["pass"].sum()), len(recon))]
chain = pd.DataFrame(layers, columns=["layer", "passed", "checks"])
print(chain.to_string(index=False))
print(f"\\n{chain.passed.sum()} of {chain.checks.sum()} checks pass")"""),
    ("md", """\
## 3. Statistics for the three causal questions

All three use bootstraps (10,000 draws, seed 2026), resampling the unit that actually varies together: weeks for the DiD, SKUs for
price increases, customers for the Gold comparison. First, the inputs are tied back to Wednesday's answers."""),
    ("code", """\
r = vs.run(con)
for c in r["checks"]:
    print(("PASS " if c["pass"] else "FAIL ") + c["check"])"""),
    ("md", """\
### 3a. Q16 · The GST cut: is +12.9% distinguishable from zero?

Wednesday's estimate is one number from eight weekly windows. Weekly demand is noisy, especially around Diwali, so the interval comes
from resampling weeks: the 8 weeks before and the 8 after are each drawn with replacement, treated and control together (a busy week is
busy for both), and the year with the tax cut and the placebo year are resampled independently. A regression on the weekly log ratio
ln(treated ÷ control) gives a second, textbook interval."""),
    ("code", """\
g = r["gst_cut"]
wk = g["_weekly"]
print(f"DiD in the tax-cut year {g['did_pct']:+.1f}%, in the placebo year {g['placebo_did_pct']:+.1f}%, net {g['net_pct']:+.1f}%")
lo, hi = g["net_ci95_bootstrap_pct"]
print(f"week-block bootstrap 95% CI: [{lo:+.1f}%, {hi:+.1f}%]; share of draws above zero: {g['share_of_draws_above_zero']:.1%}")
wr = g["weekly_regression"]
print(f"weekly regression: {wr['net_pct']:+.1f}%, 95% CI [{wr['ci95_pct'][0]:+.1f}%, {wr['ci95_pct'][1]:+.1f}%], "
      f"t-test p = {wr['p_value_two_sided']:.3f} ({wr['dof']} df)")
print(f"true effect in the generator: {g['true_pct']:+.1f}%")

fig, (a1, a2) = plt.subplots(1, 2, figsize=(11.5, 3.8), gridspec_kw={"width_ratios": [1.35, 1]})
for yr, col, lab in (("FY26 (tax cut)", ACCENT, "2025 (GST cut on 22 Sep)"), ("FY25 (placebo)", MUTED, "2024 (no tax change)")):
    w = wk[yr]
    a1.plot(w.index, np.log(w["T"] / w["C"]), "o-", color=col, lw=1.6, ms=4, label=lab)
    for idx in (range(8), range(8, 16)):
        m = np.log(w["T"] / w["C"]).iloc[list(idx)].mean()
        a1.hlines(m, idx[0], idx[-1], color=col, lw=3, alpha=.35)
a1.axvline(7.5, color=INK, lw=.8, ls=":")
a1.text(7.6, a1.get_ylim()[1], " 22 Sep", va="top", fontsize=9)
a1.set_xlabel("week of the 16-week window (8 before, 8 after 22 Sep)")
a1.set_ylabel("ln(treated units / control units)")
a1.set_title("Treated categories gain on control after 22 Sep in both years;\\nmore in the year of the cut", fontsize=10, loc="left")
a1.legend(frameon=False, fontsize=8.5, loc="upper left")
d = 100 * (np.exp(g["_draws"]) - 1)
a2.hist(d, bins=60, color=ACCENT, alpha=.75)
a2.axvline(g["net_pct"], color=INK, lw=1.4)
a2.axvline(g["true_pct"], color=GOOD, lw=1.4, ls="--")
for x in g["net_ci95_bootstrap_pct"]:
    a2.axvline(x, color=INK, lw=.8, ls=":")
a2.axvline(0, color=BAD, lw=1)
a2.text(g["net_pct"], a2.get_ylim()[1] * .97, f" estimate {g['net_pct']:+.1f}%", fontsize=8.5, va="top")
a2.text(g["true_pct"], a2.get_ylim()[1] * .85, f" true {g['true_pct']:+.0f}%", fontsize=8.5, va="top", color=GOOD)
a2.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
a2.set_yticks([])
a2.set_title(f"Net effect, 10,000 week-block resamples:\\n95% CI {lo:+.1f}% to {hi:+.1f}%", fontsize=10, loc="left")
fig.tight_layout(); fig.savefig(IMG / "04_gst_did_interval.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\
The interval is wide (eight weeks per window is not much), but it excludes zero and contains the true +12%. The placebo year matters:
its own DiD interval shows how much of the raw +20% Diwali alone can produce."""),
    ("code", """\
lo, hi = g["placebo_ci95_bootstrap_pct"]
print(f"placebo-year DiD {g['placebo_did_pct']:+.1f}%, 95% CI [{lo:+.1f}%, {hi:+.1f}%]")"""),
    ("md", """\
### 3b. Q17 · List-price increases: is "no effect" a finding or a lack of data?

The pooled estimate (actual units ÷ expected units − 1) is resampled by SKU, so a SKU with two increases moves as one unit. The
minimum detectable effect says what the data could have found: the smallest change that a test at 5% would catch 80% of the time."""),
    ("code", """\
p, bands = r["price_increases"], r["_bands"]
print(f"all {int(bands.iloc[-1].events)} increases on {int(bands.iloc[-1].skus)} SKUs: net {p['net_change_pct']:+.1f}%, "
      f"95% CI [{p['net_ci95_pct'][0]:+.1f}%, {p['net_ci95_pct'][1]:+.1f}%]; elasticity {p['elasticity']:+.2f} "
      f"[{p['elasticity_ci95'][0]:+.2f}, {p['elasticity_ci95'][1]:+.2f}]")
print(f"minimum detectable change: {p['minimum_detectable_change_pct']:.1f}% of units, i.e. an elasticity of about "
      f"{p['minimum_detectable_elasticity']:.2f} at the average increase of {bands.iloc[-1].avg_increase_pct:.1f}%")
print(bands.round(2).to_string(index=False))

fig, ax = plt.subplots(figsize=(8.5, 2.9))
lab = {"1 under 7%": "under 7%", "2 7-9%": "7-9%", "3 10% and over": "10% and over", "4 All increases": "all increases"}
for i, b in bands.iloc[::-1].reset_index(drop=True).iterrows():
    col = INK if b.band.startswith("4") else ACCENT
    ax.plot([b.ci_low_pct, b.ci_high_pct], [i, i], color=col, lw=2.2, solid_capstyle="round")
    ax.plot(b.net_change_pct, i, "o", color=col, ms=7)
    ax.text(b.ci_high_pct + .8, i, f"{lab[b.band]}  ({int(b.events)} increases)  {b.net_change_pct:+.1f}%", va="center", fontsize=9)
ax.axvline(0, color=GOOD, lw=1.2, ls="--")
ax.set_yticks([])
ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
ax.set_xlim(bands.ci_low_pct.min() - 2, bands.ci_high_pct.max() + 28)
ax.set_xlabel("units after the increase vs expected (95% CI, SKU bootstrap); dashed line = the generator's true effect, zero")
ax.set_title("Every band's interval includes zero; the size bands are too small to rank", fontsize=10, loc="left")
fig.tight_layout(); fig.savefig(IMG / "04_price_increase_intervals.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\
### 3c. Q11 · Gold upgrade: a comparison group from placebo thresholds

Wednesday's answer: spend falls after a Gold upgrade, and the fall shrinks once the qualifying order is removed. But Gold is earned by a
burst of spend, so any customer who crosses *any* spend threshold should look the same. That gives a comparison group without any
customer data the CRM lacks: crossing Rs 8,000, 10,000 … 32,000 (except 20,000) is earned the same way and changes nothing.

For each threshold: pooled spend in the 180 days after crossing ÷ the 180 days before. If Gold mattered, the Rs 20,000 point would sit
off the curve its placebo neighbours trace (a regression discontinuity across thresholds). Two versions: all spend, and spend without
the order that crossed the threshold."""),
    ("code", """\
gd, curve = r["gold_upgrade"], r["_curve"]
print(f"{gd['customers']:,} customers cross at least one threshold in the window")
print(curve[["threshold", "customers", "ratio_all_spend", "ratio_ex_qualifying_order"]].round(3).to_string(index=False))
for k, name in (("all_spend", "all spend"), ("ex_qualifying_order", "without the qualifying order")):
    x = gd[k]
    print(f"\\n{name}: naive after/before at Rs 20,000 = {x['naive_before_after_pct']:+.1f}%")
    print(f"  gap to the line through the placebo neighbours: {x['effect_pct']:+.1f}%  "
          f"[{x['ci95_pct'][0]:+.1f}%, {x['ci95_pct'][1]:+.1f}%]")
    print("  the same gap at each centre:  " + ", ".join(f"Rs {c['threshold'] // 1000}k {c['effect_pct']:+.1f}%" for c in x["placebo_centres"]))
    print(f"  average placebo gap {x['mean_placebo_gap_pct']:+.1f}%  ->  placebo-calibrated Gold effect "
          f"{x['placebo_calibrated_pct']:+.1f}% [{x['placebo_calibrated_ci95_pct'][0]:+.1f}%, {x['placebo_calibrated_ci95_pct'][1]:+.1f}%]")"""),
    ("md", """\
On the measure without the qualifying order, the plain gap at Rs 20,000 is negative and its interval just excludes zero, which would read
as "Gold lowers spend". The placebo centres show why that is wrong: Rs 14k, 16k and 22k, where nothing happens, show gaps as large or
larger. The ratio curve bends, and a straight line through any point's neighbours sits above it. A bootstrap interval only measures
sampling noise; it cannot see a misspecified line. Subtracting the average placebo gap removes the bend, and the Gold effect is
indistinguishable from zero on both measures."""),
    ("code", """\
fig, (a1, a2) = plt.subplots(1, 2, figsize=(11.5, 3.9))
th = curve.threshold / 1000
for ax, k, title in ((a1, "all_spend", "All spend"), (a2, "ex_qualifying_order", "Without the order that crossed the threshold")):
    y, lo, hi = curve[f"ratio_{k}"], curve[f"ratio_{k}_ci_low"], curve[f"ratio_{k}_ci_high"]
    ax.fill_between(th, lo, hi, color=MUTED, alpha=.25, lw=0)
    ax.plot(th, y, "o-", color=MUTED, ms=4, lw=1.2)
    gi = curve.threshold == 20000
    ax.errorbar(th[gi], y[gi], yerr=[y[gi] - lo[gi], hi[gi] - y[gi]], fmt="o", color=ACCENT, ms=8, capsize=3)
    ax.annotate("Rs 20,000 = Gold", (20, y[gi].iloc[0]), xytext=(10, 12), textcoords="offset points", color=ACCENT, fontsize=9)
    x = gd[k]
    ax.set_title(f"{title}: calibrated Gold effect {x['placebo_calibrated_pct']:+.1f}%\\n"
                 f"(95% CI {x['placebo_calibrated_ci95_pct'][0]:+.1f}% to {x['placebo_calibrated_ci95_pct'][1]:+.1f}%)", fontsize=10, loc="left")
    ax.set_xlabel("cumulative spend threshold crossed (Rs '000)")
a1.set_ylabel("spend 180 days after / 180 days before")
fig.tight_layout(); fig.savefig(IMG / "04_gold_placebo_thresholds.png", bbox_inches="tight"); plt.show()"""),
    ("md", "### 3d. Every estimate against the truth the generator used"),
    ("code", """\
summ = pd.DataFrame(json.loads((VAL / "stats.json").read_text())["summary"])
summ"""),
    ("md", """\
Six of the seven intervals contain the true effect. The one that misses is the uncalibrated Gold gap on the curved measure, which is
the lesson of section 3c: check a method on placebos before reading its interval. In real data there is no answer key, and the placebo
centres are the only warning."""),
    ("md", """\
## 4. Query plans

`profile_queries.py` runs every query with DuckDB's JSON profiler and walks the plan. What matters at this size is not milliseconds but
the shape of the plan: no join should fall back to a nested loop, and no intermediate result should be far larger than the tables."""),
    ("code", """\
prof = pd.read_csv(VAL / "query_profile.csv")
print(f"{len(prof)} queries, nested-loop joins: {prof.nested_loop_joins.sum()}")
print(prof.sort_values("max_intermediate_rows", ascending=False)[["query", "joins", "max_intermediate_rows", "max_rows_operator"]]
      .head(6).to_string(index=False))"""),
    ("md", """\
Q23 is the outlier: its as-of balance range-joins every order to every month-end on or after it (`order_date <= month_end`), and DuckDB
runs that as a piecewise merge join producing over a million rows. The same balance is a running sum of signed events: +order value in
the month the order is placed, −order value in the month its cash arrives. Both forms are run on month-ends and on a daily spine,
and must give the same answer."""),
    ("code", """\
import subprocess
out = subprocess.run([sys.executable, str(ROOT / "src/profile_queries.py")], capture_output=True, text=True, check=True).stdout
print("\\n".join(l for l in out.splitlines() if "matches range join" in l))
rw = pd.read_csv(VAL / "q23_rewrite.csv")
print(rw[["variant", "periods", "max_intermediate_rows", "rows_through_plan", "joins"]].to_string(index=False))
day = rw.set_index("variant")
print(f"\\ndaily spine: largest intermediate result {day.loc['daily, range join', 'max_intermediate_rows'] / day.loc['daily, running sum', 'max_intermediate_rows']:.0f}x "
      "smaller with the running sum; wall times vary by machine and are in data/validation/q23_rewrite.csv")

fig, ax = plt.subplots(figsize=(8.5, 2.8))
order = ["month-end, range join (Q23)", "month-end, running sum", "daily, range join", "daily, running sum"]
vals = day.loc[order, "max_intermediate_rows"]
cols = [MUTED, ACCENT, MUTED, ACCENT]
ax.barh(range(4)[::-1], vals, color=cols)
for i, (k, v) in enumerate(vals.items()):
    ax.text(v * 1.15, 3 - i, f"{k}: {v:,.0f}", va="center", fontsize=9)
ax.set_xscale("log"); ax.set_yticks([]); ax.set_xlim(1e5, 1e9)
ax.set_xlabel("largest intermediate result in the plan (rows, log scale)")
ax.set_title("A running sum keeps the receivable query flat as the spine gets finer", fontsize=10, loc="left")
fig.tight_layout(); fig.savefig(IMG / "04_q23_plan_rows.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\
## What this notebook establishes
- The headline numbers come out the same from an independent pandas implementation on the raw files, so the SQL pipeline is not
  just consistent with itself.
- Q16: the GST cut raised units in the cut categories; the 95% interval is wide but excludes zero and contains the true +12%.
- Q17: price increases show no unit response, and the data could only have detected a fairly large one. "No effect found" is the
  honest wording, not "demand is inelastic".
- Q11: against placebo thresholds, Gold shows no effect on spend. The uncalibrated version of the same test would have reported a
  small, "significant" fall, which is why every causal estimate here is run on placebos first.
- Q11 itself was corrected: the qualifying order is now the one that crossed Rs 20,000, found when the stats input failed to tie.
- No query uses a nested-loop join; the one range join that grows with the spine (Q23) has a running-sum form with the same output."""),
]

NB05 = [
    ("md", """\
# 05 · The query console: one page for the 24 answers

Leadership asked 24 questions; the answers live in 24 CSV files and 24 SQL files. This notebook builds a single-file dashboard
(`dashboard/homeco_sql_console.html`) where you pick a question and see the finding as a headline, then switch between the chart,
the answer table and the SQL that produced it.

The build is a test before it is a page. `src/dashboard.py`:
1. executes every SQL file again against the warehouse; each output must be **byte-identical** to the published answer file,
2. requires the 17 answer tie-outs and the 16 statistics-input tie-outs to pass, and attaches each one to its question,
3. builds each headline from the answer table with code, so no number on the page is typed by hand,
4. stops without writing the page if any check fails.

`src/screenshot_dashboard.py` then opens the page in headless Chromium and fails on any JavaScript error, a question that does not
render, a broken keyboard shortcut or deep link, or sideways scrolling at 390 px."""),
    ("code", """\
from pathlib import Path
import json, re, subprocess, sys
import pandas as pd
from IPython.display import Image, display
ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
pd.set_option("display.width", 170, "display.max_colwidth", 120)
out = subprocess.run([sys.executable, str(ROOT / "src/dashboard.py")], capture_output=True, text=True, check=True).stdout
print(out.splitlines()[-1].split(";")[0] + ";" + out.splitlines()[-1].split(";")[1])   # timing varies by machine, so not printed here
checks = pd.DataFrame(json.loads((ROOT / "dashboard/checks.json").read_text()))
print(f"page checks passing: {int(checks['pass'].sum())}/{len(checks)}")
checks[["check", "pass"]].tail(6)"""),
    ("md", """\
## The headlines, as the page shows them

Each is a sentence returned by the function for that question in `src/dashboard.py`, reading only `data/answers/qNN.csv` (and,
for Q11, Q16 and Q17, the intervals in `data/validation/stats_summary.csv`)."""),
    ("code", """\
html = (ROOT / "dashboard/homeco_sql_console.html").read_text()
payload = json.loads(re.search(r"const D = (\\{.*?\\});\\nconst Q", html, re.S).group(1).replace("<\\\\/", "</"))
heads = pd.DataFrame([{"id": q["id"], "section": q["section"], "headline": q["headline"], "rows": len(q["rows"])}
                      for q in payload["questions"]])
print(heads.to_string(index=False))"""),
    ("md", """\
## Browser check and screenshots"""),
    ("code", """\
out = subprocess.run([sys.executable, str(ROOT / "src/screenshot_dashboard.py")], capture_output=True, text=True, check=True).stdout
print(out)"""),
    ("code", """\
display(Image(filename=str(ROOT / "images/05_console_q16_chart.png"), width=900))
display(Image(filename=str(ROOT / "images/05_console_q23_sql.png"), width=900))
display(Image(filename=str(ROOT / "images/05_console_mobile.png"), width=300))"""),
    ("md", """\
## Design choices
- **Layout:** a query console, because the deliverable is the 24 queries. Question list on the left (a select box on a phone),
  the answer on the right, a console line under it that reports rows, run time and the tie-outs that protect that answer.
- **Type and colour:** JetBrains Mono for code, numbers and tables; Manrope for prose. The palette is an editor's syntax colours
  on a dark background, used for meaning: orange for numbers, green for strings and passes, red only where the finding is a problem.
- **Library:** Vega-Lite 5, compiled in the page and rendered as SVG; each spec carries the answer rows, so chart, table and CSV are
  the same data.
- **Interaction:** pick a question (click, `j`/`k`, or the filter, which also searches the SQL text), toggle chart / table / SQL
  (`c`/`t`/`s`), sort any table column, copy the SQL, and share a deep link such as `#q16/chart`.
- **One file:** fonts and libraries are inlined, so the page makes no external requests."""),
]

SETUP06 = """\
from pathlib import Path
import json, sys
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
sys.path.insert(0, str(ROOT / "src"))
import impact
IMG = ROOT / "images"
pd.set_option("display.width", 170, "display.max_colwidth", 80, "display.max_columns", 20)
plt.rcParams.update({"figure.dpi": 110, "savefig.dpi": 150, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": .25, "font.size": 10, "svg.hashsalt": "sqlcase"})
INK, ACCENT, GOOD, BAD, MUTED = "#111827", "#7c3aed", "#059669", "#dc2626", "#9ca3af"
lakh = lambda x: f"Rs {x / 1e5:,.2f} lakh"
r = impact.run()
L = r["levers"]
ok = sum(c["pass"] for c in r["checks"])
print(f"impact tie-outs passing: {ok}/{len(r['checks'])}")
for c in r["checks"]:
    print(("  PASS " if c["pass"] else "  FAIL ") + c["check"])"""

NB06 = [
    ("md", """\\
# 06 · What the answers are worth: rupee impact and what to do first

The 24 answers say what happened. This notebook puts a rupee figure on the ones leadership can act on, so they can be ranked.
Each lever is sized as a **range**, and the range says where it comes from:
- **measured** uncertainty: the 95% intervals from Day 4 (Gold, price elasticity) or computed here (late delivery, GST by brand type);
- **assumptions** the data cannot supply (what an undelivered parcel costs in courier fees, how many COD shoppers switch to prepaid,
  the cost of capital). They are listed in `src/impact.py` (`ASSUMPTIONS`) and shown below with the range used.

All money is ex-GST gross margin (sales less unit cost). Inputs come from the SQL files in `sql/impact/` (I1-I8), and each input is
tied back to a published answer before anything is sized."""),
    ("code", SETUP06),
    ("code", """\\
pd.DataFrame([{"assumption": k, "low": v["low"], "base": v["base"], "high": v["high"], "why": v["why"]}
              for k, v in impact.ASSUMPTIONS.items()])"""),
    ("md", """\\
## The levers side by side

Two kinds of number sit in this table and they should not be added together: **realised** amounts (what the price increases and the
GST decision have already earned) and **annual** amounts for actions not yet taken. The chart keeps them apart."""),
    ("code", """\\
t = r["summary"]
print(t[["lever", "kind", "low_lakh", "base_lakh", "high_lakh", "range_from"]].to_string(index=False))"""),
    ("code", """\\
t2 = t.iloc[::-1].reset_index(drop=True)
fig, ax = plt.subplots(figsize=(10, 4.6))
for i, row in t2.iterrows():
    col = GOOD if row.base_lakh > 0 else (BAD if row.base_lakh < 0 else MUTED)
    ax.plot([row.low_lakh, row.high_lakh], [i, i], color=col, lw=6, alpha=.35, solid_capstyle="butt")
    ax.plot(row.base_lakh, i, "o", color=col, ms=7)
    ax.text(max(row.high_lakh, row.low_lakh, 0) + 2, i, f"{row.base_lakh:,.1f}", va="center", fontsize=9, color=INK)
ax.set_yticks(range(len(t2)), [f"{l}  [{k}]" for l, k in zip(t2.lever, t2.kind)], fontsize=8.5)
ax.axvline(0, color=INK, lw=.8)
ax.set_xlabel("Gross margin, Rs lakh (dot = base case, bar = low to high)")
ax.set_title("Pricing has earned far more than any operational fix is worth", loc="left", fontsize=11)
ax.set_xlim(-15, 130)
fig.tight_layout(); fig.savefig(IMG / "06_impact_ranges.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\\
## 1. List-price increases: the largest number, and how sure it is

Day 4 found that units did not move after a list-price increase (elasticity about 0, 95% CI -0.42 to +0.70), but with a limit: the
data could only detect an elasticity beyond about -0.80. The question here is whether the increases paid **even if** shoppers did react
by an amount the data could have missed."""),
    ("code", """\\
P = L["price"]
print(f"increases: {P['increases']} on {P['skus']} SKUs, average {P['avg_increase_pct']:.1f}%; units sold at the new prices: {P['units_at_new_price']:,.0f}")
print(f"extra margin if units did not react: {lakh(P['extra_margin_no_response'])}")
print(f"at the Day 4 elasticity interval: {lakh(P['cases']['low'])} (e = {P['elasticity_ci95'][0]:.2f}) to {lakh(P['cases']['high'])} (e = {P['elasticity_ci95'][1]:.2f})")
print(f"at the smallest elasticity the data could detect (e = {P['mde_elasticity']:.2f}): {lakh(P['net_at_mde_elasticity'])}")
print(f"at e = -1.0: {lakh(P['net_at_minus_1'])}")
print(f"break-even: the increases pay unless they cost {P['breakeven_unit_loss_pct']:.1f}% of units, an elasticity of {P['breakeven_elasticity']:.2f} at the average increase")"""),
    ("code", """\\
ev = r["i6"]
es = np.linspace(-2.6, 0.8, 69)
net = [impact.net_margin_at(e, ev) / 1e5 for e in es]
fig, ax = plt.subplots(figsize=(9, 4))
lo, hi = P["elasticity_ci95"]
ax.axvspan(lo, hi, color=ACCENT, alpha=.12)
ax.text((lo + hi) / 2, max(net) * .96, "Day 4 95% interval", ha="center", fontsize=9, color=ACCENT)
ax.plot(es, net, color=INK, lw=2)
ax.axhline(0, color=INK, lw=.8)
ax.axvline(P["breakeven_elasticity"], color=BAD, ls="--", lw=1)
ax.text(P["breakeven_elasticity"] + .04, max(net) * .55, f"break-even\\ne = {P['breakeven_elasticity']:.2f}", color=BAD, fontsize=9)
ax.axvline(P["mde_elasticity"], color=MUTED, ls=":", lw=1)
ax.text(P["mde_elasticity"] + .04, max(net) * .2, f"smallest effect\\nthe data could see\\ne = {P['mde_elasticity']:.2f}", color="#4b5563", fontsize=8.5)
ax.set_xlabel("Price elasticity of units (Q17 definition)"); ax.set_ylabel("Extra margin, Rs lakh")
ax.set_title(f"The {P['increases']} increases paid unless units fell {P['breakeven_unit_loss_pct']:.0f}%; the data rule out anything near that", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(IMG / "06_price_increase_net.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\\
## 2. The GST cut: what was kept, and did keeping it cost volume?

A full pass-through leaves the ex-GST price unchanged. National brands' ex-GST prices rose on 22 Sep 2025, so part of the cut stayed
with HomeCo. Unit cost does not change in the product master, so all of it shows up as gross margin; if suppliers raised their prices
at the same time, part of it sits with them instead. The second question is whether the private label, which passed on almost all
of the cut, gained more units than national brands: the Q16 difference-in-differences is re-run for each brand type, net of the
same placebo year, with the same week-block bootstrap."""),
    ("code", """\\
G = L["gst"]
print(f"national brands kept {lakh(G['national_kept_rs'])} in {G['days']} days: Rs {G['national_kept_per_unit']:.2f} a unit "
      f"(ex-GST price +{G['national_ex_gst_rise_pct']:.2f}%) on {G['national_units']:,.0f} units")
print(f"private label kept Rs {G['private_kept_rs']:,.0f} (rounding of shelf prices)")
for k, v in G["did"].items():
    print(f"{k:22s} units vs control, net of placebo: {v['net_pct']:+.1f}%  95% CI [{v['ci95_pct'][0]:+.1f}%, {v['ci95_pct'][1]:+.1f}%]")
print(f"private label minus national brands: {G['private_minus_national_pct']:+.1f}%  95% CI "
      f"[{G['private_minus_national_ci95_pct'][0]:+.1f}%, {G['private_minus_national_ci95_pct'][1]:+.1f}%]")"""),
    ("code", """\\
fig, ax = plt.subplots(figsize=(8, 2.8))
labels = list(G["did"].keys())
for i, k in enumerate(labels):
    v = G["did"][k]
    ax.plot(v["ci95_pct"], [i, i], color=ACCENT if "private" in k else INK, lw=5, alpha=.35, solid_capstyle="butt")
    ax.plot(v["net_pct"], i, "o", color=ACCENT if "private" in k else INK, ms=8)
    ax.text(v["ci95_pct"][1] + .6, i, f"{v['net_pct']:+.1f}%", va="center", fontsize=9)
ax.axvline(0, color=INK, lw=.8)
ax.set_yticks(range(len(labels)), ["Private label (passed on 95%)", "National brands (passed on 55%)"])
ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
ax.set_xlabel("Units vs 18% categories, net of the FY25 placebo year (95% interval)")
ax.set_title("Passing on more of the cut did not buy measurably more volume", loc="left", fontsize=11)
ax.set_ylim(-.6, 1.6)
fig.tight_layout(); fig.savefig(IMG / "06_gst_by_brand_type.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\\
## 3. Closing JAI01: what stayed and what went

Jaipur's only store closed on 31 Dec 2025. Identified customers can be followed to the app and website through the SCD2 city;
walk-in guests cannot. Jaipur customers' sales in Jan-Mar 2026 are compared with Jan-Mar 2025 and with the same change in cities
whose stores did not change. To judge whether Jaipur's gap is unusual, every other city gets the same comparison (I8)."""),
    ("code", """\\
J = L["jaipur"]
print(f"Jaipur customers, Jan-Mar 2026 vs 2025: {J['jaipur_growth_pct']:+.1f}%; comparison cities {J['comparison_growth_pct']:+.1f}%; "
      f"relative {J['relative_pct']:+.1f}% (Jaipur kept {100 * J['retained_share']:.0f}% of the expected sales)")
print(f"store share of Jaipur customers' sales in 2025: {J['jai01_store_share_2025']:.1f}%")
print(f"gaps in cities with no change: stable store cities {J['placebo_stable_range_pct'][0]:+.1f}% to {J['placebo_stable_range_pct'][1]:+.1f}%, "
      f"no-store cities {J['placebo_nostore_range_pct'][0]:+.1f}% to {J['placebo_nostore_range_pct'][1]:+.1f}%; "
      f"{J['cities_below_jaipur']} of {J['cities_compared']} are below Jaipur")
print(f"walk-in guests at JAI01 in 2025: {lakh(J['guest_sales_2025'])} sales, {lakh(J['guest_margin_2025'])} margin (no way to follow them)")
print(f"customer shortfall at the measured gap: {lakh(J['customer_shortfall_sales'])} sales, {lakh(J['customer_shortfall_margin'])} margin a year")
print(f"margin no longer earned: {lakh(-J['cases']['low'])} (guests only) to {lakh(-J['cases']['high'])} (guests + the full gap)")"""),
    ("code", """\\
c8 = r["i8"][r["i8"].city_type.isin(["Stable store city", "No store", "Jaipur (store closed)"])].sort_values("gap_vs_other_stable_cities_pct")
fig, ax = plt.subplots(figsize=(9, 5))
colors = [BAD if c == "Jaipur" else (INK if t == "Stable store city" else MUTED) for c, t in zip(c8.city, c8.city_type)]
ax.barh(c8.city, c8.gap_vs_other_stable_cities_pct, color=colors)
for y, (v, c) in enumerate(zip(c8.gap_vs_other_stable_cities_pct, c8.city)):
    ax.text(v + (1 if v >= 0 else -1), y, f"{v:+.1f}%", va="center", ha="left" if v >= 0 else "right", fontsize=8,
            color=BAD if c == "Jaipur" else INK)
ax.axvline(0, color=INK, lw=.8)
ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
ax.set_xlabel("Customer sales growth Jan-Mar 2026 vs 2025, relative to the stable store cities")
ax.set_title("After its store closed, Jaipur grew least of the 19 cities (black: stable store cities, grey: no store)", loc="left", fontsize=10.5)
ax.set_xlim(-30, 62)
fig.tight_layout(); fig.savefig(IMG / "06_jaipur_vs_cities.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\\
## 4. Cash on delivery: what an RTO costs and what a prepaid nudge is worth

An RTO order costs courier fees both ways (an assumption, Rs 150-250) and the margin on the sale, unless the customer buys again.
25% of RTO customers order again within 30 days, but so do about 22% of customers whose COD order arrived, so only the excess counts
as a recovered sale. The nudge: an instant discount for choosing prepaid at checkout, paid only on orders that switch."""),
    ("code", """\\
C = L["cod"]
print(f"FY26 COD: {C['fy26_cod_dispatched']:,} dispatched, {C['fy26_cod_rto']} RTO ({100 * C['rto_rate']:.2f}%), {lakh(C['rto_value_ex_gst'])} ex-GST, margin rate {100 * C['rto_margin_rate']:.1f}%")
print(f"reorder within 30 days: {C['recovered_30d_pct']:.1f}% after an RTO vs {C['baseline_reorder_30d_pct']:.1f}% after a delivery -> {100 * C['excess_recovery']:.1f}% of RTO sales recovered")
print(f"margin lost per RTO: Rs {C['margin_lost_per_rto']:,.0f}")
pd.DataFrame(C["cases"]).T.round(1)"""),
    ("code", """\\
inc = np.arange(0, 161, 5)
fig, ax = plt.subplots(figsize=(9, 3.8))
for case, col, ls in (("low", MUTED, ":"), ("base", INK, "-"), ("high", ACCENT, "--")):
    k = C["cases"][case]
    net = (k["rto_avoided"] * k["cost_per_rto"] - k["converted_orders"] * inc) / 1e5
    ax.plot(inc, net, color=col, ls=ls, lw=2, label=f"{case}: break-even Rs {k['breakeven_incentive_per_converted_order']:.0f}")
ax.axhline(0, color=INK, lw=.8)
ax.set_xlabel("Instant discount per order that switches to prepaid (Rs)"); ax.set_ylabel("Net margin a year, Rs lakh")
ax.legend(frameon=False, fontsize=9)
ax.set_title(f"RTOs cost {lakh(C['cases']['base']['annual_rto_cost'])} a year; a prepaid discount only pays below about Rs 60-130 an order", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(IMG / "06_cod_prepaid_breakeven.png", bbox_inches="tight"); plt.show()"""),
    ("md", """\\
## 5. Gold: the most the tier can be worth

Day 4 found no measurable effect of a Gold upgrade on spend. The upper end of the interval is the most Gold can be adding, so it sets
a ceiling on what Gold benefits should cost per new member."""),
    ("code", """\\
Gd = L["gold"]
print(f"new Gold members in FY26: {Gd['fy26_upgrades']:,}; average margin in the 180 days after upgrading: Rs {Gd['avg_margin_180d']:,.0f} "
      f"(sales Rs {Gd['avg_realised_180d']:,.0f})")
print(f"Gold effect: {Gd['effect_pct']:+.1f}% (95% CI {Gd['effect_ci95_pct'][0]:+.1f}% to {Gd['effect_ci95_pct'][1]:+.1f}%)")
print(f"most Gold can add per new member in 180 days: Rs {Gd['max_value_per_member_rs']:,.0f} of margin (point estimate Rs {Gd['point_value_per_member_rs']:,.0f})")
print(f"for the FY26 cohort: {lakh(Gd['cases']['low'])} to {lakh(Gd['cases']['high'])}")"""),
    ("md", """\\
## 6. Late deliveries: do they cost anything the data can see?

Courier C is on time 44.5% of the time against about 71% for A and B (Q19). If late parcels were returned more often, or the customer
came back less, moving C's volume would be worth money. Late and on-time orders are compared inside each region x courier cell,
because lateness is not random."""),
    ("code", """\\
D = L["late"]
for k, lab in (("return", "orders with a return"), ("reorder_180d", "customers reordering within 180 days")):
    v = D[k]
    print(f"late minus on time, {lab}: {v['gap_pts']:+.2f} points (95% CI {v['ci95_pts'][0]:+.2f} to {v['ci95_pts'][1]:+.2f}, p = {v['p_value']:.2f})")
print(f"Courier C on time {100 * D['courier_c_on_time']:.1f}% vs A+B {100 * D['courier_ab_on_time']:.1f}%: "
      f"moving C's volume avoids about {D['late_deliveries_avoided_per_year']:,.0f} late deliveries a year")
print(f"ceiling on the customer-behaviour value, at the worst end of both intervals and a {100 * D['margin_rate']:.0f}% margin "
      f"on an average order of Rs {D['avg_online_order_ex_gst']:,.0f}: {lakh(D['ceiling_margin_per_year'])} a year")
r["i2"][r["i2"].region == "All"]"""),
    ("md", """\\
## 7. Cash outstanding

Month-end receivables are mostly marketplace settlements in transit (Q23, Q24). Their cost is the interest on that cash."""),
    ("code", """\\
R = L["recv"]
print(f"average outstanding at month-end: {lakh(R['avg_month_end_outstanding'])}; marketplace cash in transit on an average day: {lakh(R['avg_marketplace_in_transit'])}")
print(f"carrying cost a year at 9-12%: {lakh(R['cases']['low'])} to {lakh(R['cases']['high'])}")
print(f"value of settling one week faster (base cost of capital): {lakh(R['settle_one_week_faster'])} a year")"""),
    ("md", """\\
## What this says to leadership

1. **Pricing is the lever.** The list-price increases earned more margin than every operational fix here is worth together, and they
   pay at any elasticity the data allow. The next round should be run as a test (a random half of eligible SKUs, the rest held back)
   so the elasticity is measured rather than bounded.
2. **The GST decision needs an owner.** Keeping part of the cut on national brands earned margin and no measurable volume was lost,
   but the interval is wide and pass-through has customer-trust and compliance angles that finance and legal should decide on, not analytics.
3. **Cap what Gold costs.** Gold benefits should cost less than the ceiling above per new member until a test shows the tier changes behaviour.
4. **Judge closures on guests as well as customers.** Walk-in guests cannot be followed, so a closure's loss is at least their margin.
5. **Courier C and COD are service and cost questions, not revenue ones.** Neither late deliveries nor RTOs move customer behaviour enough
   to matter in rupees; negotiate Courier C on price and SLA, and keep any prepaid discount below the break-even.

The full recommendations, with owners and next steps, are in [`reports/recommendations.md`](../reports/recommendations.md)."""),
]

NOTEBOOKS = {"01_data_quality.ipynb": NB01, "02_warehouse_eda.ipynb": NB02, "03_sql_deep_dive.ipynb": NB03,
             "04_validation_statistics.ipynb": NB04, "05_query_console.ipynb": NB05,
             "06_impact.ipynb": NB06}


def build(name: str, cells: list[tuple[str, str]]) -> None:
    nb = nbf.v4.new_notebook()
    nb.metadata = {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
                   "language_info": {"name": "python"}}
    nb.cells = [nbf.v4.new_markdown_cell(src) if kind == "md" else nbf.v4.new_code_cell(src) for kind, src in cells]
    for i, c in enumerate(nb.cells):
        c.id = f"{Path(name).stem[:2]}-{i:02d}"
    NB.mkdir(exist_ok=True)
    nbf.write(nb, NB / name)
    print("wrote", (NB / name).relative_to(ROOT))


if __name__ == "__main__":
    filt = sys.argv[1] if len(sys.argv) > 1 else ""
    for name, cells in NOTEBOOKS.items():
        if filt in name:
            build(name, cells)
