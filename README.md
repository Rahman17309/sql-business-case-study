# HomeCo: Advanced SQL Case Study (warehouse schema, 24 business questions)

HomeCo, a fictional Indian home-and-kitchen retailer, sells through 23 stores in 12 cities, its own website and app,
and a marketplace. Each channel runs on a different system, and every department reports a different number. This
project builds the company's first analytics warehouse from the raw extracts and answers 24 questions from the
leadership team in **DuckDB SQL** (CTEs, window functions, slowly changing dimensions), with every answer reconciled
to finance totals.

> Status: **in progress, day 1 of 7** (week of 14–20 Dec 2026). Today: business problem, source data, staging and
> cleaning pipeline, data-quality notebook.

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

## Week plan

| Day | Focus | Status |
|---|---|---|
| Mon | Business problem, 24 questions, source data, staging and cleaning pipeline, data-quality notebook | done |
| Tue | Warehouse: star schema (SCD2 customer, effective-dated price and tax, line-grain facts), first EDA | |
| Wed | SQL deep-dive: the 24 questions | |
| Thu | Validation: warehouse tests, reconciliation to source, query plans; statistics for the pricing questions | |
| Fri | Query-console dashboard: pick a question, see the answer, the chart and the SQL | |
| Sat | Rupee impact, recommendations report, case-study page | |
| Sun | Final README, interview Q&A, fresh-clone check | |

## Reproduce

```bash
pip install -r requirements.txt
./run_all.sh      # generate extracts -> clean (stops if a check fails) -> build and execute notebooks
```

## Project structure

```
src/generate_data.py      seeded source-system extracts + answer key
src/clean.py              staging and cleaning in DuckDB SQL, DQ log, quarantine, validation
src/build_notebooks.py    notebook sources; src/run_notebooks.py executes them (nbclient)
data/clean/               clean tables (Parquet), dq_log.csv, validation.json, quarantine.parquet
data/truth/injected.json  what the generator injected (used only for scoring)
docs/data_dictionary.md   sources, traps, clean tables and definitions
notebooks/                executed notebooks
images/                   charts
LEARNING.md               what I learned each day, with interview questions and answers
```
