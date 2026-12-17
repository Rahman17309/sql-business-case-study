# Data dictionary

HomeCo is fictional. The extracts are produced by `src/generate_data.py` (seed 2026) and cleaned by `src/clean.py`.
Rule IDs (C1, O3, I5 ...) refer to `data/clean/dq_log.csv`.

## Definitions used all week

| Term | Definition |
|---|---|
| Financial year | Indian FY, April to March. FY25 = 1 Apr 2024 – 31 Mar 2025; FY26 = 1 Apr 2025 – 31 Mar 2026. In SQL: `'FY' \|\| year(order_date + INTERVAL 9 MONTH) % 100`. |
| Order | The latest version of an order in the CDC export (rule O2). Test orders are excluded (O5). |
| Sale | An order whose status is not `CANCELLED` (online, before dispatch) or `VOIDED` (store, same day). RTO orders were dispatched and are sales until the return is booked; Tuesday's warehouse treats them as reversed sales. |
| Net amount | Line value after coupon discount, **including GST** (what the customer paid for the line). |
| Net sales ex-GST | `net_amount / (1 + gst_rate)` with the rate in force on the order date. This is the revenue finance reports. |
| Customer | A merged person (rule C6). `orders.customer_id` is the merged ID; `source_customer_id` is the ID the source system sent. |
| Guest | Store order with no loyalty number (`customer_id` is NULL). Excluded from customer analyses, included in sales. |
| Channel | Derived from `store_id` (WEB, APP, MKT or a physical store), not from the free-text channel field (rule O4). |
| Time zone | Every timestamp in the clean tables is IST (UTC+05:30), stored without a zone. |

## Source extracts (data/raw)

### orders.csv: order headers, change-data-capture export
| Column | Meaning | Traps found |
|---|---|---|
| order_id | `HC` + 7 digits | repeats once per version (O2) and in replayed batches (O1) |
| customer_id | CRM ID, empty for walk-in guests | may be a duplicate person's second ID (O7) or not yet in the CRM extract (O6) |
| store_id | physical store, or WEB / APP / MKT | `TST01` is a training till (O5) |
| channel | free text | 15 spellings (`app`, `android`, `POS`, `MKT` ...) (O4) |
| order_ts | order time | five formats by source (O3): app epoch ms UTC; marketplace `YYYY-MM-DD HH:MM:SS` UTC; web ISO 8601 with `+05:30`; POS `YYYY-MM-DD HH:MM:SS` IST; West-region POS `DD-MM-YYYY HH:MM` IST until 31 May 2025 (no seconds) |
| status | PLACED, SHIPPED, DELIVERED, RTO, CANCELLED, COMPLETED, VOIDED | earlier statuses survive as older versions |
| payment_method | UPI, Card, Cash, GiftCard+Card, COD, Wallet, NetBanking, Marketplace | |
| coupon_code | see campaigns.csv | |
| shipping_fee | Rs 49 on web/app orders under Rs 499 | |
| order_total | header total incl. GST and shipping | the control total used to check lines (I8) and recover quantities (I6) |
| updated_at | time of this version | decides which version is current |

### order_items.csv: order lines
| Column | Meaning | Traps found |
|---|---|---|
| order_id, line_no | line key | exact duplicate lines (I2); lines whose order is not in the extract (I4) |
| sku | `HC-` + 5 digits | lower case or padded with spaces (I1) |
| qty | units | 0 or −1 on 214 lines (I6) |
| unit_price | GST-inclusive shelf price on the order date | marketplace lines Jan–Mar 2025 sent **ex-GST** (I5) |
| discount | coupon discount on the line, Rs | capped per order and spread across lines in proportion to value |

### payments.csv
| Column | Meaning | Traps found |
|---|---|---|
| payment_id | row key | |
| order_id | order paid | |
| method | tender | split tenders appear as two rows (GiftCard + Card) |
| amount | Rs; refunds are negative | captures may differ from the order total by up to Rs 1 (PY4) |
| status | SUCCESS, FAILED, REFUNDED | FAILED rows are attempts, never money (PY3) |
| paid_at | capture / attempt / refund time (IST) | COD is captured on delivery; marketplace cash arrives on a weekly settlement day |
| gateway_ref | gateway reference | the same reference captured twice = duplicate callback (PY1) |

### shipments.csv
awb (key), order_id, courier (A/B/C), shipped_at, delivered_at, rto_at, promised_date, shipment_status (DELIVERED / RTO).
Traps: exact duplicate rows (S1); delivered before shipped (S2); delivered with no time (S3).

### returns.csv
return_id, order_id, line_no, sku, return_qty, refund_amount (incl. GST), reason, return_ts.
Traps: duplicate rows (R1); line not on the order (R2); return dated before the order (R3); more units than bought (R4);
refund that covers fewer units than the quantity claims (R6).

### customers.csv: CRM master, current values, extracted 30 Mar 2026 00:00 IST
customer_id, phone, email, city, state, created_at, signup_channel, loyalty_tier (Silver / Gold / Platinum).
Traps: the same person under two IDs, with the phone written differently and the email in another case or missing (C6);
families sharing one phone with different emails (C7, must not merge); city aliases such as Bangalore, Gurgaon, Bombay,
Secunderabad (C3); missing state (C4); QA accounts `@homeco-test.in` (C5); customers created after the extract are absent
(their orders are kept with an unknown customer, O6).

### customer_changes.csv: CRM change log
customer_id, changed_at, field (`city` or `loyalty_tier`), new_value. The only record of a customer's past city and tier,
so it feeds the SCD Type 2 customer dimension.

### products.csv, price_history.csv, tax_rates.csv
- products: sku, product_name, category (7), subcategory (35), brand, brand_type (Private label / National brand),
  unit_cost (current, ex-GST), launch_date, discontinued_date, updated_at. Traps: category spellings (P1), stale duplicate
  rows with an old cost (P2). Cost history is not available, so margin uses the current cost (a stated limitation).
- price_history: sku, effective_from, list_price (GST-inclusive), reason (launch, list price change, GST rate change), loaded_at.
  Trap: the same SKU and date loaded twice (PH1).
- tax_rates: category, gst_rate, effective_from, effective_to. Four categories move from 12% to 5% on 22 Sep 2025.

### stores.csv, campaigns.csv
- stores: 23 physical stores (store_id, name, city, state, region, format Flagship / Standard / Express, sqft, open_date,
  close_date) plus WEB, APP and MKT. Opened in the period: KOC01 (15 Jan 2025), LKO01 (1 Jul 2025), HYD03 (1 Oct 2025).
  Closed: JAI01 (31 Dec 2025).
- campaigns: coupon_code, name, start and end date, discount_pct, max_discount per order, channels, first_order_only.

## Clean tables (data/clean, Parquet)

| Table | Grain (one row per) | Key | Notes |
|---|---|---|---|
| orders | order | order_id | IST `order_ts`, `order_date`, derived `channel`, `ts_format`, merged `customer_id`, `order_total` recomputed from lines, `order_total_header` as sent |
| order_lines | order line | (order_id, line_no) | `unit_price` (fixed) and `unit_price_raw`, `qty` and `qty_raw`, `gross_amount`, `discount`, `net_amount`, `gst_rate`, `net_ex_gst`, `gst_amount` |
| payments | payment attempt / capture / refund | payment_id | amounts signed (refunds negative) |
| shipments | shipment | awb | `delivered_at` NULL when unknown or invalid; `delivered_time_invalid` flag |
| returns | returned line | return_id | `refund_qty_mismatch` flag |
| customers | merged person | customer_id | current city, state, tier; `source_records` = IDs merged |
| customer_xref | source customer ID | source_customer_id | maps every CRM ID to the merged ID |
| customer_changes | change event | (customer_id, changed_at, field) | keyed by merged ID, city names standardised |
| products | SKU | sku | canonical category |
| price_history | SKU price period | (sku, valid_from) | `valid_to` = next change − 1 day (9999-12-31 if current) |
| tax_rates | category rate period | (category, effective_from) | |
| stores, campaigns | store, coupon | store_id, coupon_code | |
| quarantine | removed record | (source_table, source_key, rule_id) | `detail` says why |

## Join map

```
customers ─< customer_xref (source IDs)          stores ─< orders >─ customers (NULL = guest)
customers ─< customer_changes                    orders ─< order_lines >─ products ─< price_history
orders ─< payments      orders ─< shipments      products.category ─< tax_rates
order_lines ─< returns (order_id, line_no)       orders.coupon_code >─ campaigns
```

Grain traps: joining orders to payments multiplies orders by attempts and refunds; joining orders to order_lines and then
summing `order_total` counts the header once per line. Aggregate each fact to the order first, then join.

## Warehouse (data/warehouse, Parquet), built by `src/build_warehouse.py`

Star schema. Facts reference dimensions by surrogate key; the build stops if any of its 37 tests fails (`tests.json`).

| Table | Grain (one row per) | Key | Rows | Notes |
|---|---|---|---:|---|
| dim_date | calendar day, 1 Apr 2024 – 31 Mar 2026 | date_key (`YYYYMMDD`) | 730 | `fy`, `fiscal_month` (Apr = 1), `fiscal_quarter`, `is_weekend`, `days_to_diwali` (31 Oct 2024 for FY25, 20 Oct 2025 for FY26) |
| dim_store | store | store_key | 26 | `is_lfl` = physical store open before 1 Apr 2024 and never closed (19 stores) |
| dim_product | SKU | product_key | 640 | current attributes and cost (no cost history) |
| dim_price | SKU price period | (sku, valid_from) | 1,515 | shelf price split at GST-rate changes, so each row has one GST rate and an ex-GST price |
| dim_customer | customer version (SCD Type 2) | customer_sk | 53,859 | `city`, `loyalty_tier` as of `valid_from` → `valid_to`; `is_current`; `city_source`; members 0 = guest, −1 = ID not in the CRM extract |
| fact_sales | order line | (order_id, line_no) | 214,812 | `booked_ex_gst`, `rto_ex_gst`, `refund_ex_gst`, `realised_ex_gst`, `realised_cost_ex_gst`, `realised_margin_ex_gst`, `list_price_at_order` |
| fact_orders | order | order_id | 124,361 | order totals, `customer_order_seq`, `days_since_prev_order`, `is_cancelled`, `is_rto` |
| fact_payments | payment event | payment_id | 135,314 | `event_seq` within the order |
| fact_shipments | shipment | awb | 60,680 | `delivery_days` (order to delivery), `on_time` (delivered on or before the promised date) |
| fact_returns | returned line | return_id | 5,840 | `refund_ex_gst` at the line's GST rate |

### Measures in fact_sales (all ex-GST)
| Measure | Definition |
|---|---|
| booked | `net_ex_gst` of every line whose order was not CANCELLED or VOIDED (the e-commerce team's number) |
| RTO | `net_ex_gst` of lines on orders returned to origin (refused or undeliverable) |
| refund | refund on returned units ÷ (1 + the line's GST rate) |
| realised | booked − RTO − refund: the revenue the business kept. booked − RTO − refunds = realised is a warehouse test |
| realised cost / margin | units kept × current unit cost; returned and RTO units are assumed restocked |

### How the customer history is built
- A new version opens at each logged change (city move or tier upgrade); the first version is open from 1900-01-01 so that every
  order finds one. Orders join with `ASOF JOIN dim_customer ON customer_id = ... AND order_ts >= valid_from`; a test checks this gives
  the same version as `order_ts >= valid_from AND order_ts < valid_to`.
- Tier before the first upgrade is Silver. The tier rule (Gold at Rs 20,000 of completed spend, Platinum at Rs 60,000, applied two
  hours after the qualifying order) reproduces all 4,219 logged upgrades to within a minute. The CRM master shows 20 upgrades the log
  never recorded (the master was refreshed after the log was cut); their dates come from the same rule.
- The change log stores only the new city. A mover's earlier city is inferred from the store city they shopped in most before the
  move (601 movers, all correct against the answer key); the other 3,111 movers had no store orders before the move and get
  `Unknown`, which touches 1,585 orders (1.51% of customer sales).

## Answers (data/answers), written by `src/run_queries.py`

One CSV per question (`q01.csv` … `q24.csv`), produced by the SQL file of the same number in `sql/`. `index.json` lists each
question's title, file, grain, techniques, row count and columns (the Friday dashboard reads it). `checks.json` holds the 17 tie-out
results.

Definitions that the answers add to the ones above:

| Term | Definition | Used in |
|---|---|---|
| Like-for-like store | `dim_store.is_lfl`: open before 1 Apr 2024 and never closed (19 stores) | Q3 |
| Annualised sales per sq ft | FY26 realised sales / months with a sale × 12 / sq ft | Q4 |
| New customer (in a month) | the customer's first sale in the data (`customer_order_seq = 1`); left-censored at 1 Apr 2024 | Q7 |
| N-day repeat rate | share of a cohort with a second sale within N days; shown only if the cohort's last first order is N days before 31 Mar 2026 | Q8, Q14 |
| Omnichannel customer | at least one store sale and one online sale | Q10 |
| Gold upgrade time | `valid_from` of the customer's first Gold version in `dim_customer` | Q11 |
| GST pass-through | (1 − price on 22 Sep 2025 / price on 21 Sep 2025) / (1 − 1.05/1.12) | Q15 |
| Treated / control categories | GST cut 12% → 5% (Cookware, Tableware, Home Decor, Bedding & Bath) / unchanged at 18% | Q16 |
| Return rate | returned units / units that reached the customer (not cancelled, not RTO) | Q18 |
| RTO rate | RTO orders / online orders not cancelled | Q20 |
| Payment failure rate | FAILED / (FAILED + SUCCESS) gateway events, web and app prepaid methods | Q21 |
| Outstanding at month-end | GST-inclusive value of orders placed by that date, not cancelled or RTO, with no cash captured by that date | Q23 |
| Settlement lag | marketplace settlement date − delivery date | Q24 |

## Validation outputs (`data/validation/`, built on Day 4)

| File | Built by | Grain / content |
|---|---|---|
| `stats.json` | `src/validate_stats.py` | every estimate, interval, placebo gap and tie-out for Q11, Q16, Q17 (bootstrap: 10,000 draws, seed 2026) |
| `stats_summary.csv` | `src/validate_stats.py` | one row per estimate: point, 95% interval, the generator's true effect, whether the interval covers it |
| `gold_thresholds.csv` | `src/validate_stats.py` | one row per spend threshold (Rs 8,000–32,000): customers, summed spend before and after, ratios with intervals |
| `price_bands.csv` | `src/validate_stats.py` | one row per price-increase band: events, SKUs, net change, elasticity, intervals |
| `source_reconciliation.csv` | `src/reconcile_source.py` | one row per headline number: pandas-from-raw value, warehouse value, answer value, difference |
| `source_steps.csv` | `src/reconcile_source.py` | row counts at each step of the pandas path |
| `query_profile.csv` | `src/profile_queries.py` | one row per query: median ms (varies by machine), join operators, nested-loop joins, largest intermediate result |
| `q23_rewrite.csv` | `src/profile_queries.py` | Q23 receivable as a range join vs a running sum, on month-end and daily spines |

**Definitions added on Day 4**

| Term | Definition |
|---|---|
| Qualifying order (Q11) | The order that took cumulative delivered-or-completed `order_total` to Rs 20,000 or more (the tier rule), not the last order before the logged upgrade |
| Placebo threshold | A cumulative-spend level (Rs 8,000 … 32,000, except 20,000) crossed the same way as Gold but with no change for the customer |
| Placebo-calibrated effect | Gap at Rs 20,000 to the line through its neighbours, minus the average of the same gap at six placebo centres |
| Minimum detectable change | (1.96 + 0.84) × bootstrap standard error: the change a two-sided 5% test would detect 80% of the time |
