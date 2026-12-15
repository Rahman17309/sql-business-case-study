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

NOTEBOOKS = {"01_data_quality.ipynb": NB01, "02_warehouse_eda.ipynb": NB02}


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
