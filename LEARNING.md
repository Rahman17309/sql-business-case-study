# Learning log: HomeCo Advanced SQL Case Study

What I built each day, the concepts behind it, and the interview questions it prepares me for (with the answers I
would give).

## Day 1 (Mon 14 Dec 2026): problem, source data, staging and data quality

### What I did
- Framed the project as a leadership problem: six systems, three versions of the truth. Wrote the 24 business questions
  the warehouse must answer, grouped into sales, customers, pricing and tax, operations, and order-to-cash.
- Wrote `src/generate_data.py`, a seeded generator for a fictional omnichannel retailer: 124,361 true orders over FY25–FY26
  with real behaviour (customer lifetimes, channel shift to the app, Diwali build-up, a GST rate cut with partial
  pass-through) and 26 kinds of injected problems recorded in an answer key.
- Wrote `src/clean.py`: staging and cleaning as DuckDB SQL, 39 logged rules, a quarantine table with reasons, and 28
  validation checks that stop the build if any fails.
- Notebook 01 shows the cost of each shortcut, walks a revenue bridge from raw line value to clean sales (ties to
  Rs 0.00), and scores the pipeline against the answer key (orders, timestamps, statuses and sales match exactly).

### Key concepts
- **Change-data-capture (CDC) exports hold versions, not facts.** An order that went PLACED → SHIPPED → DELIVERED is three
  rows. `QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY updated_at DESC) = 1` keeps the current version. Counting
  rows would have overstated orders by 30.5% and sales by 27.9%.
- **Parse timestamps by source, not by guess.** One column held epoch milliseconds (UTC), UTC text, ISO 8601 with an offset,
  IST text and day-first IST text. Reading them all one way would have left 5,481 unparseable and put 3,162 orders (Rs 1.28
  crore) in the wrong month. A quick sanity check: after conversion, app orders peak at 21:00 IST; left in UTC they "peak" at
  15:00, which makes no sense for a consumer app.
- **Identity resolution needs a rule that can say no.** Merging on phone alone would have joined 119 families who share a phone.
  The rule merges on phone **and** (same email or one email missing), and leaves ambiguous cases alone. Merging changes the
  answers: the share of customers with 2+ orders moved from 49.00% to 50.42%.
- **Use control totals to repair, not just to check.** The order header total is what the customer paid. When exactly one line
  has a bad quantity, `(header − shipping − other lines + discount) ÷ unit price` recovers it, and it is accepted only if it is
  a whole number. All 214 bad lines were recovered instead of being deleted.
- **Ratio tests find unit errors.** Marketplace prices that were exactly shelf price ÷ (1 + GST rate) for three months are an
  ex-tax feed, not a discount. The fix only fires when the ratio matches the line's own GST rate within 1%.
- **Semi-join vs join.** In the revenue bridge, a `JOIN` to the quarantine table counted orphan lines twice because several
  share an order ID and line number; `WHERE key IN (SELECT ...)` counts each once. My first bridge did not tie until I fixed that.
- **Row conservation and an answer key.** For every table, raw rows = clean + quarantined + dropped (copies and old versions).
  With synthetic data you can go further and score detection; every count that differs should have a computed reason.

### Interview Q&A

**Q: Your orders table has 162,351 rows but finance says there were about 124,000 orders. What do you check first?**
A: The grain. I count rows per order_id and look at what differs between the rows. Here the export was CDC: each status change
added a row, and some batches were loaded twice. I remove exact copies with `SELECT DISTINCT`, then keep the latest version
per order with `row_number()` over `updated_at`, and the count drops to 124,361. Then I check the result: every order has lines,
the header total equals lines plus shipping, and sales tie to the line total.

**Q: How do you deduplicate when there is no exact duplicate, for example the latest record per key?**
A: A window function. `QUALIFY row_number() OVER (PARTITION BY key ORDER BY updated_at DESC, tie_breaker) = 1`. I always add
a tie-breaker so the result is deterministic, and I count what was dropped so the decision is visible in a log.

**Q: Timestamps arrive in UTC from one system and IST from another. How do you handle it?**
A: I store everything in one zone (IST here, because the business reports by Indian calendar days) and record which format each
row came in. I parse each format with its own rule and never guess. Then I test the result: are store orders inside opening hours,
does the online peak fall in the evening, and do day boundaries look right? Converting UTC moved 1,981 app and marketplace orders
to a different calendar day, so daily sales would have been wrong without it.

**Q: How would you deduplicate customers without a common ID?**
A: Normalise first (phone to 10 digits, email lower-case and trimmed), then match on strong keys with a rule that can refuse a
merge. Here: same phone and (same email or one missing). Different emails on the same phone are probably family members, so
they stay separate. I keep a cross-reference table from every source ID to the merged ID, so facts can be re-pointed and the merge
can be audited or undone.

**Q: What is a quarantine table and why not just delete bad rows?**
A: It is where removed records go with the rule that removed them. Deleting hides decisions; a quarantine lets anyone see what was
taken out, how much money it carried, and reverse a rule that turns out to be wrong. It also makes row conservation possible:
raw = clean + quarantined + dropped.

**Q: How do you prove a cleaned dataset still adds up?**
A: A bridge from the raw total to the clean total, one named rule per step, with the difference shown. Here it walks from Rs 46.09
crore of raw line value through duplicates, orphans, test orders, restored GST and recovered quantities, adds shipping fees, and
ends at the clean total with a difference of Rs 0.00. If the difference is not zero, something is being double-counted, which is
exactly how I found the join fan-out in my own bridge.

**Q: Why would you build a data generator instead of using a public dataset?**
A: For this project the point is the warehouse and the SQL, and I needed problems I could verify: CDC versions, time zones, duplicate
people, a tax change on a known date. A seeded generator gives realistic shape and an answer key, so I can score the cleaning
instead of hoping it worked. The limits are stated: the behaviour is modelled, so findings describe the model, and the method is
what transfers to real data.

## Day 2 (Tue 15 Dec 2026): the warehouse and a first look at the business

### What I did
- Wrote `src/build_warehouse.py`: a star schema in DuckDB SQL with five dimensions (date, store, product, effective-dated price,
  SCD Type 2 customer) and five facts (sales at order-line grain, orders, payments, shipments, returns), plus 37 tests that stop the
  build if any fails.
- Rebuilt customer history the CRM does not keep: tier before each upgrade (from the spend rule, which reproduces all 4,219 logged
  upgrades to within a minute and dates 20 that the log missed) and city before each move (inferred from store visits; 601 movers,
  all correct against the answer key; 3,111 left as Unknown).
- Added four sales measures (booked, RTO, refund, realised) so the e-commerce team's number and finance's number both live in one
  table, with booked − RTO − refunds = realised as a test.
- Notebook 02: schema and tests, SCD2 vs Type 1, the FY bridge, monthly trend, Diwali aligned by days to the festival, weekday and
  basket patterns, category margin vs return rate, and customer concentration.

### Key concepts
- **Grain first.** Every table gets one sentence: "one row per ...". `fact_sales` is one row per order line, `fact_orders` one row per
  order. Shipping fees and order counts come from the order grain; product measures from the line grain. Mixing them is how totals
  get counted once per line.
- **SCD Type 2.** Instead of overwriting a customer's city or tier, close the old row (`valid_to`) and open a new one (`valid_from`).
  Facts store the surrogate key of the version in force at order time. Checks: one current row per customer, versions contiguous,
  current row equals the source system.
- **ASOF JOIN.** `ASOF JOIN dim ON fact.id = dim.id AND fact.ts >= dim.valid_from` picks the latest version that started at or before
  the event, without needing `valid_to`. I tested that it gives the same answer as the classic `BETWEEN valid_from AND valid_to` join.
- **Filling history with a rule, then scoring the rule.** When the source only logs new values, the old value has to come from
  somewhere. A business rule (tier thresholds) can be checked against the history that *was* logged before trusting it for the
  history that wasn't. An inference (city from store visits) should be scored, and should say "Unknown" rather than guess.
- **Splitting effective-dated ranges.** A shelf-price period can straddle a GST change. Joining the two range tables on overlap
  (`a.from <= b.to AND b.from <= a.to`) and taking `greatest(from)`, `least(to)` gives periods with one price and one tax rate each.
- **Unknown and guest members.** Facts never carry a NULL foreign key: guests point to member 0 and IDs missing from the CRM to −1,
  so inner joins keep every sale and the reason is visible.
- **Align seasonal events by event time.** Diwali moved 11 days between the years, so October vs October compares the build-up with
  the lull. Indexing days to Diwali shows the two seasons have the same shape (peaks of 2.89x and 2.83x baseline).

### Interview Q&A

**Q: What is a slowly changing dimension, and when do you need Type 2 rather than Type 1?**
A: An attribute that changes over time, like a customer's city or loyalty tier. Type 1 overwrites it, so history is reported under
today's value. Type 2 keeps a row per version with valid-from and valid-to dates, and each fact points to the version in force at the
time. You need Type 2 whenever a question is "at the time": sales by the tier a customer held when they bought. Here, Type 1 would
have credited Gold members with 3.2x the sales they actually made while Gold, because most of their spend came before the upgrade.

**Q: How do you test a Type 2 dimension?**
A: Exactly one current row per business key; no gaps or overlaps between consecutive versions (each `valid_to` equals the next
`valid_from`); the current row matches the source system; every fact finds exactly one version. I run the same lookup two ways, ASOF
and BETWEEN, and require identical keys.

**Q: The source only logs new values. How do you know what a customer's tier was before an upgrade?**
A: From the business rule, but only after checking the rule against the history I do have. The spend thresholds reproduced every one
of the 4,219 logged upgrades to within a minute, so I trusted the rule for the 20 upgrades the log missed and for "Silver before the
first upgrade". For the city before a move there is no rule, so I inferred it from store visits, scored it against the answer key
(601 of 601 correct) and left the rest as Unknown, then measured what Unknown touches (1.51% of customer sales).

**Q: What is a surrogate key and why not use the customer ID?**
A: A warehouse-generated key, one per dimension row. With Type 2 a customer has several rows, so the natural ID is no longer unique.
Surrogate keys also let you add special members (guest, unknown) and keep facts stable if the source re-keys.

**Q: Finance says FY26 revenue is Rs 23.01 crore; the e-commerce team says Rs 23.94 crore. Who is right?**
A: Both, for different definitions. Booked sales count every order not cancelled. Realised sales subtract parcels returned to origin
(Rs 0.19 crore) and refunds on returns (Rs 0.74 crore). I keep all four measures in the fact table, test that booked − RTO − refunds
= realised, and label every chart with which one it uses.

**Q: How would you compare festive seasons when the festival moves each year?**
A: Build a calendar dimension with days-to-event and compare on that axis, normalised to a pre-season baseline. Here October vs
October would have mixed the Diwali peak with the lull; aligned on the festival, both years peak two to four days before Diwali at
about 2.8–2.9x baseline and fall below baseline afterwards.

**Q: How do you make sure a warehouse still matches the source after transformations?**
A: Tests that run on every build: row conservation (fact rows = source rows), sum tie-outs to the paisa (net amount, refunds),
internal identities (lines + shipping = order total), and foreign keys with no orphans. The build exits with an error if one fails,
so a broken warehouse never reaches a dashboard.

## Day 3 (Wed 16 Dec 2026): the 24 questions in SQL

### What I did
- Wrote the 24 leadership questions as 24 standalone DuckDB SQL files in `sql/`. Each header says the grain of the result, the
  definitions, the techniques and how the answer ties out.
- Wrote `src/run_queries.py`: registers the warehouse as views, runs every file (about a second in total), saves each answer to
  `data/answers/`, and runs 17 tie-out checks. If one fails, the run stops.
- Notebook 03 runs the same code and shows every answer. For four of them it also runs the naive version next to the correct
  one, and it makes five charts (growth bridge, GST pass-through, DiD with placebo, courier on-time, month-end receivables).

### Key concepts
- **One CTE per grain.** Aggregate lines to the month in one CTE and orders to the month in another, then join the two monthly
  results. Counting orders from the line table, or summing order totals after a join to lines, double-counts.
- **Window functions do the comparisons.** `LAG(x) OVER (PARTITION BY fiscal_month ORDER BY fy)` gives the same month last year;
  `SUM() OVER (PARTITION BY quarter)` gives a share of total; a running `SUM() OVER (ORDER BY ... ROWS UNBOUNDED PRECEDING)` gives a
  Pareto curve; `NTILE(10)` gives deciles; `RANK()` partitioned by region ranks stores within their region. Windows cannot be nested,
  so a share used inside another window is computed one CTE earlier.
- **NULLs disappear from averages.** `avg((days_to_second <= 90)::INT)` is NULL for a customer who never came back, and `avg()`
  skips NULLs. The naive 365-day repeat rate was 96.3%; the correct one (one-timers count as "no") is 57.2%.
- **Censoring.** Left: the data starts in April 2024, so a long-standing customer's first order in the data looks "new". Right: a
  customer who joined in February has not had 365 days to return. Show a rate only where the whole cohort has been observed.
- **Selection and regression to the mean.** Gold is earned by a burst of spending, so "before vs after the upgrade" falls even if the tier
  does nothing (−58%; −23% without the qualifying order). Keeping only SKUs that sold at least 5 units before a price rise selects
  SKUs that had a good month. The per-SKU average said −11.9%; the pooled ratio of sums says 0.0%.
- **Difference-in-differences with a placebo.** The GST cut came four weeks before Diwali, and Diwali lifts Home Decor and Tableware
  (both cut) more than the control categories. Running the same DiD on the same weeks a year earlier gives the festive part (+6.3%).
  Subtracting it leaves the tax effect (+12.9% instead of +20.0%).
- **Point-in-time lookups.** The price on 21 Sep and on 22 Sep comes from `DATE 'x' BETWEEN valid_from AND valid_to` on the
  effective-dated price table. Month-end receivables come from a date spine range-joined to every order placed by that date
  whose cash had not arrived yet.
- **Tie-outs are tests, not decoration.** The first run failed: cash by month was Rs 12.6 lakh short of the payments table.
  The gap was April 2026 cash for March orders, outside the calendar. It equals the 31 March receivable, so it became a check.

### Interview Q&A

**Q: Walk me through how you would compute year-on-year growth by month in SQL.**
A: Aggregate to one row per month in a CTE, keeping the fiscal year and the fiscal month number. Then
`value / LAG(value) OVER (PARTITION BY fiscal_month ORDER BY fy) - 1`. Partitioning by month number compares April with April
even if a month is missing. `LAG(value, 12)` over all rows would silently compare the wrong months if one month had no sales.

**Q: What is the difference between ROW_NUMBER, RANK and DENSE_RANK?**
A: On ties, ROW_NUMBER still gives 1, 2, 3 (arbitrary unless you add a tie-breaker), RANK gives 1, 1, 3, and DENSE_RANK gives 1, 1, 2.
For "top N per group" I use ROW_NUMBER with a deterministic tie-breaker, so the output is the same on every run. For a
league table that people will quote, I use RANK.

**Q: Your repeat-purchase rate looks too good. What do you check?**
A: Whether people who never came back are in the denominator. A NULL comparison inside `avg()` drops them, which here turned 57% into
96%. Then censoring: recent cohorts need the full window before they are measured. Then the definition of "new": with history that
starts at a fixed date, the first months are full of old customers who look new.

**Q: Loyalty members spend more after an upgrade, or less. How would you find out whether the tier causes it?**
A: Not with before vs after on the upgraded customers alone. The upgrade is triggered by high spend, so they regress to the mean.
I would compare them with customers who reached nearly the same spend in the same period but did not cross the threshold
(regression discontinuity or matching), or test the benefit on a random subset. My SQL answer reports the naive gap, the gap
without the qualifying order, and says a comparison group is needed.

**Q: Explain difference-in-differences and its main assumption.**
A: Compare the change in the treated group with the change in a control group over the same dates. The control's change stands in
for what would have happened to the treated group anyway. The assumption is parallel trends. Here it was broken, because Diwali
lifts the treated categories more, so I measured that gap in the same weeks a year earlier and subtracted it. The result was +20.0%
before the placebo and +12.9% after.

**Q: How do you show that a SQL answer is right, not just that it runs?**
A: Tie it to an independent total: sales by month add up to the fact table, channel shares add to 100%, refunds add up to the returns
fact, cash adds up to the payment fact. Reuse a definition from an earlier analysis and require the same number (Diwali peaks 2.89x
and 2.83x, top decile 39.2%). And check conservation: sales moved between cities must add to the same total. All of these are code
that fails the run.

**Q: A list-price increase seems to cut units by 12%. Would you believe it?**
A: Not before checking the method. Averaging per-SKU ratios of small counts, after keeping only SKUs with enough units before the change,
picks SKUs that had a good month before. They fall back afterwards whatever the price does. Pooling the events and comparing actual units
with what the category trend predicts gave 0.0% across 343 increases. Next step: a confidence interval, so "no effect" comes with a
range.

**Q: How do you compute an as-of balance such as receivables at each month-end?**
A: Build a spine of month-end dates and join every order placed on or before that date (a range join), then keep the orders whose cash
had not been captured by that date. Sum per month-end. The last month-end's balance should equal the cash collected after the period,
which here it did (Rs 12,59,324).
