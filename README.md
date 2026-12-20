# HomeCo: Advanced SQL Case Study (warehouse schema, 24 business questions)

HomeCo, a fictional Indian home-and-kitchen retailer, sells through 23 stores in 12 cities, its own website and app,
and a marketplace. Each channel runs on a different system, and every department reports a different number. This
project builds the company's first analytics warehouse from the raw extracts and answers 24 questions from the
leadership team in **DuckDB SQL** (CTEs, window functions, slowly changing dimensions), with every answer reconciled
to finance totals.

> Status: **complete** (built 14–20 Dec 2026). A fresh clone generates the data and rebuilds every result in about
> 81 seconds, and `src/verify_rebuild.py` confirms that all 80 committed data files and notebooks reproduce.
>
> **Live dashboard:** [rahman17309.github.io/work/sql-console-dashboard.html](https://rahman17309.github.io/work/sql-console-dashboard.html) ·
> **Case study:** [rahman17309.github.io/work/sql-business-case-study.html](https://rahman17309.github.io/work/sql-business-case-study.html) ·
> **Recommendations:** [reports/recommendations.md](reports/recommendations.md)

## The business problem

HomeCo grew from a store chain into an omnichannel retailer over two financial years (FY25 and FY26, Apr 2024 – Mar 2026).
Leadership meets monthly and cannot agree on basic facts: the e-commerce team counts orders from the order export, finance
counts cash from the payment gateway, and the CRM team counts customers who are sometimes the same person twice. The new
analytics lead is asked to:

1. Build a **single source of truth**: a star-schema warehouse with a documented grain for every table, a customer
   dimension that remembers where a customer lived and which loyalty tier they held **at the time of each order** (SCD
   Type 2), and effective-dated prices and tax rates.
2. Answer the **24 questions** below in SQL, each one reconciled to the finance totals so nobody can argue about the base.

### The 24 questions

**A. Sales performance**
1. Net sales (ex-GST), orders and average order value by month and financial year; FY26 growth over FY25.
2. How has the channel mix (store, web, app, marketplace) shifted quarter by quarter?
3. Like-for-like growth: stores open for all 24 months vs stores opened or closed during the period.
4. Store productivity: net sales per square foot by format, and each store's rank within its region.
5. Top SKUs by gross margin within each category, and how few SKUs make 80% of category margin.
6. Diwali 2024 vs Diwali 2025, aligned by days-to-Diwali rather than by calendar date.

**B. Customers**
7. New vs returning customers' share of sales each month.
8. Repeat rate within 90 / 180 / 365 days, by first-order quarter and first channel.
9. Concentration: what share of sales comes from the top 10% of customers?
10. Omnichannel customers (store + online) vs single-channel: frequency and annual spend.
11. Do customers spend more after a Gold upgrade? (tier at order time, from the SCD2 dimension)
12. Sales by the city a customer lived in at order time vs their current city: how much moves?

**C. Pricing, promotions and tax**
13. Coupon campaigns: discount cost, share of orders, basket size with and without a coupon.
14. Do customers acquired with a welcome coupon come back as often as those who paid full price?
15. GST rates on four categories were cut on 22 Sep 2025. How much of the cut reached shelf prices, by brand type?
16. Did units sold rise in the categories with the cut, compared with categories without it (difference-in-differences)?
17. Units sold in the 30 days before and after a list-price increase.

**D. Operations**
18. Return rate by category and channel, rupees refunded and the main reasons.
19. On-time delivery and delivery days (median, 90th percentile) by courier and region.
20. Return-to-origin (RTO) rate for cash-on-delivery vs prepaid orders, and the value tied up.
21. Payment failure rate by method and channel; how many orders succeed after a failed attempt?
22. Cancellation rate by payment method.

**E. Order-to-cash**
23. Net sales booked vs cash captured vs refunds by month, and what is still outstanding at each month-end.
24. Marketplace settlement lag: days from delivery to cash.

## Results at a glance

| | FY25–FY26 (Apr 2024 – Mar 2026), all from code output in this repo |
|---|---|
| Clean base | **124,361 orders, 214,812 lines, 45,906 customers, 640 SKUs** after 39 logged cleaning rules; the raw order export would have overstated orders by 30.5% and sales by 27.9% |
| Growth | realised sales ex-GST **Rs 15.28 cr → Rs 23.01 cr (+50.6%)**: orders +47.3%, average order value +2.1% |
| Where it came from | like-for-like stores +27.8%; online made 55% of the increase, the three new stores 15% |
| Customer history | SCD Type 2 dimension rebuilt from a change log; a Type 1 (current-values) dimension would credit Gold members with **3.2x** the sales they made while Gold |
| GST cut (22 Sep 2025) | private label passed on 95.4%, national brands 55.0%; units in the cut categories **+12.9% (95% CI +4.2% to +22.5%)** net of a placebo year (true effect +12%) |
| Gold tier | **no measurable effect** on spend: +0.4% (CI −3.1% to +4.0%) against 12 placebo spend thresholds; worth at most Rs 98 per new member |
| Price increases | units moved 0.0% (CI −3.7% to +6.1%); 400 increases added **Rs 95.59 lakh** of margin and break even only at an elasticity of −2.39 |
| Operations | Courier C on time **44.5%** vs 70.6% and 70.8%; 10.29% of COD orders come back undelivered |
| Trust in the numbers | **110/110** checks from raw file to answer; 12/12 headline numbers re-derived from the raw CSVs in pandas |
| Query cost | Q23's month-end receivable rewritten as a running sum: largest intermediate result **1,310,614 → 240,827 rows**, same output |
| Reproducibility | fresh clone in a clean environment: **80/80** data files and notebooks reproduce |

**The leadership's questions, answered**

1. **Sales (Q1–Q6).** The business grew by half, and the growth is volume, not bigger baskets. Stores lost 11.1 points of share
   (62.0% → 50.9%) to the app. Like-for-like stores still grew 27.8%. Diwali sets the year: the same shape both years, peaking at
   2.89x and 2.83x baseline a few days before the festival. JAI01, closed on 31 Dec 2025, was the most productive store per square foot.
2. **Customers (Q7–Q12).** The top 10% of customers make 39.2% of customer sales. The 365-day repeat rate is 51.0–62.9% by cohort;
   letting `avg()` skip customers with no second order would have reported 96.3%. Omnichannel customers spend Rs 14,998 a year
   against Rs 10,981 online-only. Spend falls after a Gold upgrade, but it falls the same way after any spend threshold, so the tier
   itself does nothing measurable.
3. **Pricing and tax (Q13–Q17).** National brands kept 45% of the GST cut (Rs 12.77 lakh) and sold no fewer extra units than the
   private label that passed on all of it. List-price increases cost no measurable volume, with the limit stated: the data could
   only have detected a change of 7.1% of units.
4. **Operations (Q18–Q22).** Online return rates are 2.4–3.1x store rates in every category. Courier C is last in every region. COD
   drives both RTO and cancellations (6.18%, 1.62x the online average).
5. **Order-to-cash (Q23–Q24).** Rs 6.1–22.9 lakh is uncollected at each month-end, 88% of it marketplace settlements that arrive on
   Mondays a median 10 days after delivery.

What to do about it is in the [recommendations report](reports/recommendations.md): pricing first, then a GST pass-through policy,
a cost cap on Gold benefits, a prepaid nudge for COD under Rs 60 an order, and Courier C handled as a rate negotiation.

## The source data

Twelve CSV extracts from six systems, as a new team would receive them. They are produced by `src/generate_data.py`, a
seeded generator (`python src/generate_data.py`, seed 2026) so that the data is realistic in shape and every problem in it
is known. **HomeCo, its brands (`BR-01` … `BR-18`, plus the private label "HomeCo Basics"), couriers and customers are
fictional**; phones are random and emails use `example.com`.

| Extract | Source system | Rows | Grain and traps |
|---|---|---:|---|
| `orders.csv` | e-commerce + POS, CDC export | 162,351 | one row per order **version**; five timestamp formats; channel free text |
| `order_items.csv` | e-commerce + POS | 215,781 | one row per order line; SKU case, duplicates, orphans, bad quantities |
| `payments.csv` | payment gateway + POS tenders | 136,310 | attempts, captures and refunds; duplicate callbacks |
| `shipments.csv` | courier feed | 60,862 | one row per online shipment; clock errors |
| `returns.csv` | returns desk | 5,910 | one row per returned line |
| `customers.csv` | CRM, extracted 30 Mar 2026 | 46,838 | current values only; duplicate people, phone and city spellings |
| `customer_changes.csv` | CRM change log | 7,935 | city moves and tier upgrades (the history the SCD2 dimension needs) |
| `products.csv` | product master | 654 | stale duplicate rows, category spellings |
| `price_history.csv` | pricing | 1,513 | effective-dated GST-inclusive shelf prices |
| `tax_rates.csv` | finance | 11 | GST rate by category, effective-dated |
| `stores.csv`, `campaigns.csv` | reference | 26, 8 | stores (incl. 3 online "stores"), coupon rules |

### Data generation assumptions

The generator models behaviour, not just noise, so the questions above have real answers:
- **Customers:** 46,000 people; 30% signed up before Apr 2024. Each buys at a personal rate (gamma-distributed, about 2
  orders a year on average) until an exponentially distributed lifetime ends. 8% move city once. Loyalty tiers are earned
  from cumulative spend (Gold at Rs 20,000, Platinum at Rs 60,000) and logged as changes.
- **Channels:** store share falls and app share rises over the two years; customers in the 10 cities without a store buy
  online only. Walk-in guests (no loyalty number) make about a quarter of orders.
- **Demand:** about 22% a year underlying growth, weekends +30%, a festive build-up to Diwali (31 Oct 2024, 20 Oct 2025)
  and a post-Diwali lull, sale events, a monsoon dip.
- **Prices:** shelf prices include GST. 0–2 list-price changes per SKU. On 22 Sep 2025 the GST rate on four categories
  falls from 12% to 5% (modelled on India's 2025 GST rate cuts; the category rates are assumptions, not a tax reference).
  The private label passes the whole cut to the shelf price; national brands pass on between none and all of it. Demand in
  the cut categories rises 12% after the change.
- **Operations:** cash on delivery falls from 22% to 14% of online orders; 10% of COD shipments come back (RTO); return
  rates differ by category (2–8% online, about a third of that in stores); Courier C is slower.

Problems injected on purpose (rates in the generator): CDC versions and replayed rows, mixed time zones and formats,
duplicate customer records, family phones shared by different people, test orders, a marketplace feed that sent ex-GST
prices for a quarter, orphan and duplicate lines, zero quantities, duplicate gateway callbacks, rounding differences, courier
clock errors, impossible returns, stale master-data rows. The answer key in `data/truth/` is only used to score the pipeline.

## Day 1: staging, cleaning and data quality

`src/clean.py` runs 39 rules, each a DuckDB SQL statement that is logged with the rows (and rupees) it touches
(`data/clean/dq_log.csv`). Removed records go to `data/clean/quarantine.parquet` with the rule that removed them, and the script
exits with an error if any of its 28 validation checks fails. Notebook `01_data_quality.ipynb` shows the evidence.

**What was wrong, and what it would have cost**

| Problem | Rows | Effect if ignored | What the pipeline does |
|---|---:|---|---|
| Orders export holds every version of an order, and some batches twice | 36,001 old versions + 1,925 copies | orders overstated by **30.5%**, sales by **27.9%** | keep the latest version per order |
| Five timestamp formats: app in epoch ms (UTC), marketplace in UTC text, West POS in `DD-MM-YYYY` until Jun 2025 | 26,031 + 15,206 + 8,834 | 5,481 unparseable, 5,083 on the wrong day, 3,162 in the wrong month (Rs 1.28 crore) | parse each format by rule, convert UTC to IST |
| Same person registered twice | 917 records, 1,994 orders | repeat-customer share understated (49.00% vs **50.42%**) | merge on phone + matching or missing email; 119 family phones kept apart |
| Marketplace feed sent prices **without GST**, Jan–Mar 2025 | 2,825 lines | sales understated by **Rs 7.56 lakh** | restore the shelf price when the ratio equals the line's own GST rate |
| Quantity 0 or −1 | 214 lines | 214 orders lose a line and no longer match their header total | quantity recovered from the order's control total (all 214) |
| Duplicate gateway callbacks | 996 payments | cash overstated by **Rs 35.07 lakh** | keep the first capture per gateway reference |
| Orphan lines, test orders, impossible returns, courier clock errors, stale master rows | 260, 64, 41, 238, 26 | phantom sales and wrong delivery times | quarantined or set to unknown, with the reason |

**Results**

- Clean base: **124,361 orders, 214,812 order lines, 45,906 customers, 640 SKUs**, Rs 46.08 crore of sales including GST.
- The revenue bridge walks from Rs 46.09 crore of raw line value to the clean total in six named steps and ties to **Rs 0.00**.

  ![Revenue bridge](images/01_revenue_bridge.png)

- Scored against the generator's answer key: every order, status, total and timestamp (to the minute) matches, and clean
  sales equal the answer key **to the paisa**. Of 26 injected problems, 23 counts match exactly and 3 differ for computed
  reasons (for example, 3 duplicate customer records were created after the CRM extract, so they were never in the file).
  No customer was wrongly merged.
- First SQL pass: net sales ex-GST were **Rs 15.92 crore in FY25 and Rs 23.94 crore in FY26 (+50.4%)**. The store share of sales
  fell from 60.8% (Apr–Jun 2024) to 49.8% (Jan–Mar 2026) while the app rose from 13.3% to 22.9%.

![Marketplace prices without GST](images/01_marketplace_price_gap.png)
![App orders by hour](images/01_app_orders_by_hour.png)

## Day 2: the warehouse and a first look at the business

`src/build_warehouse.py` builds a star schema in DuckDB SQL from the clean tables: five dimensions (date, store, product,
effective-dated price, **SCD Type 2 customer**) and five facts (sales at order-line grain, orders, payments, shipments, returns).
It stops if any of its **37 tests** fails: primary and foreign keys, row conservation, tie-outs to the clean tables to the paisa,
SCD2 integrity (one current version, no gaps or overlaps, current version = CRM), and as-of joins for price and GST.
Notebook `02_warehouse_eda.ipynb` tours it. Grain, keys and measures are in the [data dictionary](docs/data_dictionary.md#warehouse-datawarehouse-parquet-built-by-srcbuild_warehousepy).

**Rebuilding customer history the CRM does not keep**

The CRM holds only each customer's current city and tier, and its change log stores only the new value. Two gaps, two rules:
- **Tier before an upgrade.** Tiers are earned from spend, so everyone starts Silver. The tier rule (Gold at Rs 20,000 of completed
  spend, Platinum at Rs 60,000) reproduces **all 4,219 logged upgrades to within a minute**, and dates the **20 upgrades** the CRM master
  shows but the log never recorded.
- **City before a move.** Inferred from the store city a mover shopped in most before moving: 601 movers, **all correct** against the
  answer key. The other 3,111 had no store orders before moving and are left as `Unknown`, which touches 1.51% of customer sales.

Why it matters: a Type 1 dimension (overwrite with current values) would credit Gold members with **3.2x** the sales they made while
Gold (Rs 9.81 crore vs Rs 3.04 crore) and file **31.96%** of customer sales under the wrong tier.

**First findings** (all from the notebook)

| | FY25 | FY26 |
|---|---:|---:|
| Orders (not cancelled) | 49,213 | 72,474 |
| Booked sales ex-GST | Rs 15.92 cr | Rs 23.94 cr |
| RTO | Rs 0.13 cr | Rs 0.19 cr |
| Refunds on returns | Rs 0.51 cr | Rs 0.74 cr |
| **Realised sales ex-GST** | **Rs 15.28 cr** | **Rs 23.01 cr (+50.6%)** |
| Realised gross margin | 34.8% | 37.0% |

- **Diwali drives the year.** October is the peak month in both years. Aligned by days to Diwali rather than by date, the two seasons
  have the same shape: the 7-day average peaks at **2.89x** baseline (FY25) and **2.83x** (FY26) two to four days before the festival,
  then falls below baseline (lows of 0.86x and 0.82x) 5–25 days after it.

  ![Diwali aligned](images/02_diwali_aligned.png)

- **Weekends** book 30% more than weekdays. Store baskets are the largest (median Rs 2,631 ex-GST vs Rs 2,115 on the website).
- **Returns:** Bedding & Bath has the highest online return rate (7.4% of delivered units); in every category the store rate is
  33–42% of the online rate. Home Decor has the lowest margin (32.4%).

  ![Category margin vs returns](images/02_category_margin_returns.png)

- **Customers:** half of identified customers ordered once in two years; the top 10% make **39.2%** of customer sales. The median
  gap between orders is 48 days. Guests (no loyalty number) make 51.6% of store sales, so store-customer analyses see only half the store.

![Monthly realised sales](images/02_monthly_realised_sales.png)

Questions these raise for the SQL deep-dive: why margin rose between the years (mix, price changes or the GST cut), whether Gold
customers really spend more once tier is taken at order time (Q11), and how much of the growth is like-for-like (Q3).

## Day 3: the 24 questions in SQL

Each question is one DuckDB SQL file in [`sql/`](sql/) whose header states the grain, the techniques and the tie-out.
`src/run_queries.py` runs all 24 (about 1 second in total), saves each answer to `data/answers/qNN.csv` and runs **17 tie-out checks**
(sales, margin, refunds, cash, receivables back to the warehouse). The run stops if one fails. [Notebook 03](notebooks/03_sql_deep_dive.ipynb)
shows every answer.

**Techniques used:** CTEs at one grain each, `LAG`/`LEAD`, running and centred moving windows, `RANK` / `NTILE` / `PERCENT_RANK`,
`FILTER` aggregates, `GROUPING SETS`, `arg_max`, `quantile_cont`, role-playing joins to the SCD2 dimension, point-in-time joins to
effective-dated prices, range joins to a month-end date spine, and a difference-in-differences with a placebo year.

**One tie-out failed on the first run, and it was a finding.** Cash captured by month was Rs 12.6 lakh short of the payments table. The gap was COD
and marketplace cash collected in April 2026 for March orders, outside the calendar. It equals the receivable the query reports at
31 Mar 2026 (Rs 12,59,324), and that is now a check of its own.

### Answers (all from `data/answers/`)

**A. Sales**
| # | Answer |
|---|---|
| 1 | Realised sales **+50.6%** in FY26: orders +47.3%, average order value +2.1%. The growth is volume, not bigger baskets. |
| 2 | Stores' share of sales fell from 62.0% (FY25 Q1) to 50.9% (FY26 Q4), a drop of 11.1 points. The app gained the most (12.9% → 22.5%). |
| 3 | Like-for-like stores grew **+27.8%** and made 31% of the increase. Online made 55% and the three new stores 15%. |
| 4 | Express stores sell Rs 1,704 per sq ft a year, Flagships Rs 1,112. The most productive store per sq ft was **JAI01, the store closed on 31 Dec 2025** (Rs 2,386, +40% vs other Express stores). |
| 5 | 17–40% of SKUs make 80% of margin in six categories. In Home Decor one SKU (Showpiece 09) makes 83.4% of the category's margin. |
| 6 | Same definition as notebook 02, same peaks (2.89x and 2.83x baseline). Booked sales in the festival window rose 51.7%. |

![Growth bridge](images/03_growth_bridge.png)

**B. Customers**
| # | Answer |
|---|---|
| 7 | Returning customers made 68.3% of FY26 customer sales (49.3% in FY25, inflated by "new" customers who are really old ones: the data starts in April 2024). |
| 8 | 365-day repeat rate: 51.0–62.9% by first quarter and channel. Letting `avg()` drop customers with no second order would report **96.3%** instead of 57.2%. |
| 9 | The top 10% of customers make 39.2% of customer sales (ties to notebook 02). |
| 10 | Among customers with 2+ orders, omnichannel customers spend Rs 14,998 a year vs Rs 10,981 online-only and Rs 12,182 store-only. |
| 11 | Spend in the 180 days after a Gold upgrade is 58% below the 180 days before, and 23% below once the order that earned Gold is removed. Against customers crossing placebo spend thresholds (Day 4), Gold has **no measurable effect** (+0.4%, 95% CI −3.1% to +4.0%). |
| 12 | 3.25% of customer sales sit in a different city at order time than the customer's current city; cities without a store are overstated by 8–12% when current city is used. |

**C. Pricing, promotions and tax**
| # | Answer |
|---|---|
| 13 | Sale coupons are used on about a third of eligible orders. Coupon discounts cost Rs 39.3 lakh ex-GST over two years; caps bring Diwali's 15% to 13.8–14.0% effective. |
| 14 | Welcome-coupon customers come back slightly less: 42.7% within 180 days vs 46.4% for full-price first orders. |
| 15 | Private label passed on **95.4%** of the GST cut; national brands **55.0%** (only 30.9% of their SKUs in full). |
| 16 | Units in the cut categories rose 20.0% relative to the control categories, but the same weeks in 2024 (no tax change) show 6.3% from Diwali alone. **Net effect: +12.9%.** |
| 17 | 343 list-price increases averaging 8.8% moved units by 0.0% vs expected. A per-SKU average with a minimum-units filter would have reported −11.9%. |

![GST pass-through](images/03_gst_pass_through.png)
![GST cut difference-in-differences](images/03_gst_cut_did.png)

**D. Operations**
| # | Answer |
|---|---|
| 18 | Online return rates are 2.4–3.1x the store rates in every category; Bedding & Bath is highest (7.36% online). |
| 19 | **Courier C is on time 44.5% of the time** (median 5.2 days) vs 70.6% for A and 70.8% for B, and is last in every region. |
| 20 | 10.29% of COD orders come back undelivered (Rs 26.1 lakh), 1.93% on the marketplace, none prepaid. |
| 21 | 6.4–9.5% of prepaid attempts fail; in this feed every failed order is paid on retry about 30 seconds later. |
| 22 | COD orders are cancelled at 6.18%, 1.62x the online average. |

![Courier on-time](images/03_courier_on_time.png)

**E. Order-to-cash**
| # | Answer |
|---|---|
| 23 | Rs 6.1–22.9 lakh is uncollected at each month-end; 88% of it is marketplace settlements in transit. |
| 24 | Marketplace cash always arrives on a Monday, a median 10 days (at most 13) after delivery; about Rs 6.7 lakh is in transit on an average day. |

![Month-end receivables](images/03_month_end_receivables.png)

**Four answers changed once the trap was handled:** repeat rates (NULLs and censoring), the Gold uplift (the qualifying order), the GST
volume effect (a festive placebo) and price increases (selection on a good month). Day 4 below puts intervals on the causal ones.

## Day 4: validation and statistics

Wednesday's answers tie to the warehouse. Day 4 tests them from four other directions. [Notebook 04](notebooks/04_validation_statistics.ipynb)
shows every result; the code is `src/validate_stats.py`, `src/reconcile_source.py` and `src/profile_queries.py`, and the inputs to the
statistics are SQL files in [`sql/stats/`](sql/stats/).

**1. Back to the raw files, with different code.** Every earlier check runs inside the same DuckDB pipeline, so a wrong cleaning rule
would pass all of them. `reconcile_source.py` re-implements the documented rules in **pandas** (no SQL, no import from the cleaning code)
and must reproduce 12 headline numbers from the raw CSVs: orders by FY, cancellations, RTO, order value, cash captured, refunds and the
31 March receivable. **All 12 match.** On its first run it was 3 orders out, and the bug was in the new code: one QA account's email is
stored as `"  Qa4@Homeco-Test.In "` and the pandas test was case-sensitive.

**2. One test chain.** From raw file to published answer, **110 of 110 checks pass**: 28 cleaning validations, 37 warehouse tests, 17
answer tie-outs, 16 tie-outs of the statistics inputs to Q11, Q16 and Q17, and the 12 source reconciliations. Each layer stops the build
if a check fails.

**3. Intervals and comparison groups for the three causal questions.** Bootstraps (10,000 draws) resample the unit that varies
together: weeks for the DiD, SKUs for price increases, customers for Gold. The data are generated, so the true effects are known, and
each method is scored against them.

| Question | Wednesday | Day 4: estimate and 95% interval | True effect |
|---|---|---|---:|
| Q16 GST cut → units in the cut categories | +12.9% (DiD net of a placebo year) | **+12.9%, CI +4.2% to +22.5%** (week-block bootstrap); weekly regression +13.5%, CI +3.3% to +24.7%, p = 0.010 | +12% |
| Q17 list-price increase → units | 0.0% (343 increases) | **0.0%, CI −3.7% to +6.1%**; elasticity 0.00 (−0.42 to +0.70) | 0% |
| Q11 Gold upgrade → 180-day spend | −58% / −23% before vs after | **+0.4%, CI −3.1% to +4.0%** against placebo thresholds | 0% |

- **Q16:** the interval is wide, because each window is only eight weeks, but it excludes zero (99.9% of resamples are above it) and
  contains the true +12%. The placebo year alone shows +6.3% (CI −0.6% to +13.0%): that is how much of the raw +20.0% Diwali can produce.

  ![GST DiD interval](images/04_gst_did_interval.png)

- **Q17:** "no effect" is the right reading, but only with its limit attached. With 343 increases on 292 SKUs, the smallest change the
  data could detect (80% power, 5% test) is **7.1%** of units, an elasticity of about 0.80 at the average 8.8% increase. A real
  elasticity of −0.5 could have been missed. The three size bands are too small to rank: every band's interval includes zero.

  ![Price increase intervals](images/04_price_increase_intervals.png)

- **Q11, a comparison group without new data.** Gold is earned by a burst of spend, so spend falls after *any* spend threshold. Crossing
  Rs 8,000, 10,000 … 32,000 is earned the same way and changes nothing, so 12 placebo thresholds trace what "no effect" looks like
  (7,943 customers). If Gold mattered, the Rs 20,000 point would sit off that curve. It does not: the after/before ratio at Rs 20,000
  (0.415) is in line with its neighbours (0.420 at Rs 18,000, 0.416 at Rs 22,000).

  ![Gold vs placebo thresholds](images/04_gold_placebo_thresholds.png)

- **The one estimate that missed the truth, and why.** On spend without the qualifying order, the plain gap between Rs 20,000 and a line
  through its neighbours is −3.6% with an interval of −6.9% to −0.2%: a "significant" fall that is not real. The same test at the placebo
  centres finds gaps as large where nothing happens (−9.7% at Rs 14,000, −4.2% at 16,000, −3.7% at 22,000), because the curve bends and a
  straight line through any point's neighbours sits above it. A bootstrap interval measures sampling noise, not a wrong model.
  Subtracting the average placebo gap gives **+0.0% (CI −3.9% to +4.2%)**. Six of the seven intervals contain the true effect; the
  seventh is why every causal estimate here is run on placebos first.
- **Q11 corrected.** Tying the statistics inputs back to Q11 failed on the first run (Rs 8,396 vs 8,402). Q11 had taken "the last order
  before the upgrade" as the qualifying order; for **4 customers** that was a second order placed in the two hours before the upgrade
  was logged. Q11 now uses the order that crossed Rs 20,000. The headline (−23%) is unchanged.

**4. Query plans.** `profile_queries.py` runs all 27 queries with DuckDB's JSON profiler and walks each plan. **No join falls back to a
nested loop**; range conditions run as piecewise merge joins. The one plan that grows with its input is Q23's month-end receivable: it
joins every order to every later month-end, **1,310,614** intermediate rows. Written as a running sum of signed events (+order value in
the month it is placed, −order value when its cash arrives), the largest intermediate result is **240,827** rows with the same output.
On a daily spine (what a dashboard with a daily receivable line needs) the range join reaches **38,007,814** rows, 158 times the
running sum, which stays at 240,827. Open-order counts match exactly; rupee amounts differ by Re 1 on 4 of 730 days from float
rounding in a long running total.

![Q23 plan rows](images/04_q23_plan_rows.png)

## Day 5: the query console

**[Open the dashboard](https://rahman17309.github.io/work/sql-console-dashboard.html)** (one file, also in
[`dashboard/homeco_sql_console.html`](dashboard/homeco_sql_console.html)). Pick one of the 24 questions on the left and the page shows
the finding as a headline, then the answer as a chart, as the table in `data/answers/`, or as the SQL file that produced it.

![Query console, Q16 chart](images/05_console_q16_chart.png)

**The build is a test before it is a page.** [`src/dashboard.py`](src/dashboard.py):
- executes all 24 SQL files again against the warehouse; each output must be **byte-identical** to its published answer file;
- requires the 17 answer tie-outs and the 16 statistics-input tie-outs to pass, and shows each one under the question it protects;
- builds every headline from the answer table in code (one function per question), so no number on the page is typed by hand;
- writes the page only if all **29 page checks** pass ([`dashboard/checks.json`](dashboard/checks.json)).

[`src/screenshot_dashboard.py`](src/screenshot_dashboard.py) then opens the page in headless Chromium: every question must render chart
marks, all of its answer rows and the whole SQL file; `j`/`k`/`t`/`s` and deep links must work; nothing may scroll sideways at 390 px
across all 72 question-and-view combinations; any JavaScript error fails the run. **9/9 browser checks pass.**
[Notebook 05](notebooks/05_query_console.ipynb) runs both and lists the 24 headlines.

| | |
|---|---|
| ![SQL view](images/05_console_q23_sql.png) | ![Phone width](images/05_console_mobile.png) |

**How it works**
| | |
|---|---|
| Layout | A query console, because the deliverable is the queries: question list on the left (a select box on a phone), the answer on the right, and a console line that reports rows, run time and the tie-outs for that answer. Grain and techniques appear as SQL comments. |
| Interaction | Click, `j`/`k` or the filter box (`/`), which also searches the SQL text. Toggle chart / table / SQL with `c`/`t`/`s`. Sort any table column. Copy the SQL. Share a deep link such as `#q16/chart`. |
| Type and colour | JetBrains Mono for code, numbers and tables; Manrope for prose. An editor's syntax colours on a dark background, used for meaning: orange for numbers, green for strings and passes, red only where the finding is a problem (Q05 Home Decor, Q11 spend after Gold, Q22 COD). |
| Charts | Vega-Lite 5, compiled in the page and rendered as SVG. Each spec carries the answer rows, so the chart, the table and the CSV are the same data. Labels sit on the bars and lines rather than in legends where possible. |
| One file | Fonts and the two libraries are inlined (1.14 MB); the page makes no external requests. |

Run times in the console line are medians of three runs on the build machine and change from build to build; the rows and the
byte-identical match do not.

## Day 6: what the answers are worth

The 24 answers say what happened; leadership's next question is what it is worth and what to do first. Eight impact queries in
[`sql/impact/`](sql/impact/) feed [`src/impact.py`](src/impact.py), which ties every input back to a published answer (**14/14 tie-outs**)
and sizes each lever as a low / base / high range. The range comes from a **measured interval** (Day 4, or computed here) or from a
**named assumption** the data cannot supply (courier fees per returned parcel, how many COD shoppers switch to prepaid, cost of capital),
and the two are kept apart. [Notebook 06](notebooks/06_impact.ipynb) prints every figure; the
**[recommendations report](reports/recommendations.md)** turns them into actions with owners.

![The levers side by side](images/06_impact_ranges.png)

| Lever | Kind | Gross margin, Rs lakh (low / base / high) | What sets the range |
|---|---|---|---|
| List-price increases already taken | realised | 81.77 / **95.59** / 116.55 | Day 4 elasticity interval |
| GST cut kept on national brands (191 days) | realised | **12.77** | measured |
| JAI01 closure, a year | decision taken | −9.13 / **−7.25** / −5.36 | guests certain; customer gap within city noise |
| Gold tier, FY26's new members, first 180 days | programme | −2.13 / **0.31** / 2.78 | Day 4 placebo-calibrated interval |
| Receivables carrying cost, a year | cost | −1.44 / **−1.26** / −1.08 | cost of capital 9–12% |
| Prepaid nudge for COD (Rs 50 discount), a year | action | 0.09 / **0.58** / 1.41 | courier fee, conversion, switchers' risk |
| Move Courier C volume, customer value, a year | action | 0.00 / **0.00** / 0.33 | no measurable return or reorder gap |

**What the numbers say**
- **Pricing is the lever.** 400 increases (average +8.6%) added Rs 95.72 lakh on 74,943 units if units did not react. At the smallest
  elasticity the data could have detected (−0.80) they still added Rs 68.32 lakh; they break even only at **−2.39** (20.5% of units lost).

  ![Extra margin at each elasticity](images/06_price_increase_net.png)

- **The GST cut.** National brands' ex-GST prices rose 3.00% on 22 Sep 2025, keeping Rs 12.77 lakh. Re-running the Q16 DiD by brand type,
  the private label (95% pass-through) gained +9.9% units (95% CI −0.1% to +21.4%) and national brands (55%) +13.6% (+3.8% to +24.5%):
  passing on more bought no measurable volume.
- **Jaipur.** After JAI01 closed, Jaipur's customers grew +18.1% (Jan–Mar 2026 vs 2025) against +44.2% in stable store cities, the lowest
  of the 19 cities given the same comparison. Walk-in guests bought Rs 14.42 lakh there in 2025 and cannot be followed.

  ![Jaipur against the other cities](images/06_jaipur_vs_cities.png)

- **Gold** can be adding at most 4.0% of a new member's six-month margin: **Rs 98 per member**, a cost cap for Gold benefits.
- **COD.** 10.17% of FY26 COD orders came back undelivered. 25.1% of those customers reordered within 30 days, but 21.6% of customers
  whose order arrived did too, so only 3.5% of the sales are recovered. A prepaid discount breaks even at Rs 60 / 94 / 131 per switched order.
- **Courier C.** Inside each region × courier cell, late orders are returned +0.12 points more often (95% CI −0.32 to +0.56) and reordered
  −0.35 points less often (−1.45 to +0.75). Neither is distinguishable from zero, so C is a rate and SLA question, not a revenue one.

**One thing I fixed on the way:** the first break-even elasticity (−2.23) came from a simpler model than the curve it was drawn on, which
crossed zero at −2.39. Both now come from the same function.

## Week plan

| Day | Focus | Status |
|---|---|---|
| Mon | Business problem, 24 questions, source data, staging and cleaning pipeline, data-quality notebook | done |
| Tue | Warehouse: star schema (SCD2 customer, effective-dated price and tax, line-grain facts), first EDA | done |
| Wed | SQL deep-dive: the 24 questions, one SQL file each, 17 tie-out checks | done |
| Thu | Validation: reconciliation to source in pandas, 110-check chain, intervals and placebo comparison groups for Q11/Q16/Q17, query plans | done |
| Fri | Query-console dashboard: pick a question, see the finding, the chart, the table and the SQL; 29 page checks, 9 browser checks | done |
| Sat | Rupee impact of seven levers (14 tie-outs, measured intervals vs named assumptions), recommendations report, case-study page | done |
| Sun | Final README, interview Q&A, fresh-clone check (80/80 files reproduce), `verify_rebuild.py` | done |

## Reproduce and verify

```bash
git clone https://github.com/Rahman17309/sql-business-case-study && cd sql-business-case-study
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-lock.txt     # tested versions (requirements.txt has the minimums)
python -m playwright install chromium    # headless browser for the dashboard check
bash run_all.sh                          # ~81 s: generate extracts -> clean -> warehouse -> 24 SQL answers -> statistics,
                                         # source reconciliation, impact, query plans -> dashboard and browser check -> notebooks
python src/verify_rebuild.py             # rebuilt results must match the committed ones; exits 1 if not
```

Every step stops the build if one of its checks fails. `verify_rebuild.py` then compares the 74 committed data files (clean
tables, warehouse, the 24 answers, validation, statistics and impact outputs) and the text output of the 6 notebooks with the
versions at HEAD. Numbers must agree to 12 significant digits and never by half a paisa or more. The raw extracts are not committed:
the seeded generator rebuilds them, so a match downstream also checks the generator. Query timings are measurements of the machine,
not results, and are left out, as are charts and the dashboard HTML.

**Fresh-clone check (20 Dec 2026):** a clean clone in a new environment (Python 3.13, pandas 3.1, DuckDB 2.0, NumPy 2.5, SciPy 1.18)
rebuilt everything with exit code 0 in 81 seconds, and every check in the chain passed again (28 validations, 37 warehouse tests,
17 + 16 tie-outs, 12 source reconciliations, 14 impact tie-outs, 29 page checks, 9 browser checks). What the comparison found:

- **The first comparison passed 79 of 80 files.** Notebook 03 was flagged, but no result had changed: it prints each query's run time
  right-aligned, so a 3-digit time takes one space less padding than a 2-digit one. The checker masked the number and not its padding.
  Fixed in the checker; 80/80.
- **70 of the 74 data files were byte-identical.** The other four: two query-profile files differ only in timings, and
  `stats.json` and `impact.json` differ in the last digits of 21 numbers (largest Rs 3.1e-9, relative 5.5e-12). Running those two
  steps again in the same environment gives byte-identical files, so the drift comes from library versions (bootstrap arithmetic in a
  newer NumPy/SciPy), not from randomness. No published figure moves.
- **Playwright's Python package must match the browser build installed with it**, and `requirements.txt` allows any version from
  1.45. `requirements-lock.txt` pins the versions that passed (Playwright 1.63.0), with the browser install step above.

## What I would do with real data

- Point the staging layer at the real extracts and keep the 28 validations and the source reconciliation as the acceptance test for
  each load; run `verify_rebuild.py` in CI so a changed answer has to be explained in a commit.
- Move the SQL into dbt models with the warehouse tests as dbt tests, and schedule the build daily.
- Price increases: the 7.1% detection limit is the real constraint. A planned test (increase on a random half of comparable SKUs)
  would measure elasticity instead of bounding it.
- Gold: a randomised change to benefits for new members, since the placebo design can rule out large effects but not small ones.
- Courier C: add rate cards and SLA penalties, which the generated data does not hold, before deciding on volume.

## Project structure

```
src/generate_data.py      seeded source-system extracts + answer key
src/clean.py              staging and cleaning in DuckDB SQL, DQ log, quarantine, validation
src/build_warehouse.py    star schema (SCD2 customer, effective-dated price and GST, facts) + 37 tests
src/run_queries.py        runs sql/q01-q24, saves data/answers, 17 tie-out checks
sql/                      the 24 business questions, one DuckDB SQL file each
sql/stats/                inputs for the statistics (threshold windows, daily DiD units, price events) and the Q23 rewrite
src/validate_stats.py     bootstraps, weekly regression and placebo-threshold comparison; scored against known effects
src/reconcile_source.py   independent pandas path from the raw CSVs to 12 headline numbers
sql/impact/               impact inputs I1-I8 (COD RTO, late delivery, Gold base, GST kept, price-increase gains, Jaipur closure)
src/impact.py             seven levers as low / base / high ranges, 14 tie-outs -> data/impact/
reports/recommendations.md  ranked actions with owners, assumptions and limits
src/profile_queries.py    query plans for every query; Q23 range join vs running sum
src/dashboard.py          query console: re-runs the 24 queries, 29 page checks, headlines from the answers -> dashboard/
src/screenshot_dashboard.py  headless-Chromium check of the page (JS errors, every question, 390 px) and screenshots
dashboard/                template.html, vendor/ (Vega, Vega-Lite, fonts, licences), homeco_sql_console.html, checks
src/build_notebooks.py    notebook sources; src/run_notebooks.py executes them (nbclient)
src/verify_rebuild.py     rebuilt data files and notebook outputs must match HEAD (exits 1 if not)
requirements-lock.txt     exact versions of the fresh-clone check
data/clean/               clean tables (Parquet), dq_log.csv, validation.json, quarantine.parquet
data/warehouse/           dimensions and facts (Parquet), tests.json
data/answers/             one CSV per question, index.json (titles, grain), checks.json
data/impact/              impact inputs, impact_summary.csv, impact.json
data/validation/          stats.json and summaries, source reconciliation, query profiles
data/truth/               what the generator injected, and true pre-move cities (used only for scoring)
docs/data_dictionary.md   sources, traps, clean tables and definitions
notebooks/                executed notebooks
images/                   charts
LEARNING.md               what I learned each day, with interview questions and answers
```
