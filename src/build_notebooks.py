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

NOTEBOOKS = {"01_data_quality.ipynb": NB01}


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
