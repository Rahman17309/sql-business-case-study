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

## Day 4 (Thu 17 Dec 2026): validation and statistics

### What I did
- Wrote `src/reconcile_source.py`, a second implementation in pandas (no SQL, nothing imported from the cleaning code) that rebuilds 12
  headline numbers from the raw CSVs. All 12 match the warehouse and the answer files. Its first run was 3 orders out, and the bug was
  mine: a case-sensitive email test missed a QA account stored as `"  Qa4@Homeco-Test.In "`.
- Put the whole test chain in one table: 110 of 110 checks pass from raw file to answer (28 cleaning, 37 warehouse, 17 answer tie-outs,
  16 statistics-input tie-outs, 12 source reconciliations).
- Wrote the inputs for the statistics as SQL (`sql/stats/`) and `src/validate_stats.py` for the estimates: a week-block bootstrap and a
  weekly regression for the GST DiD, a SKU-cluster bootstrap and minimum detectable effect for price increases, and a placebo-threshold
  comparison group for the Gold upgrade. Each estimate is scored against the effect the generator actually uses.
- Fixed Q11: tying the new inputs back to it failed by Rs 6 on an average, which traced to 4 customers whose "last order before the
  upgrade" was not the order that earned Gold.
- Wrote `src/profile_queries.py`: profiles all 27 queries, confirms no nested-loop joins, and rewrites Q23's month-end range join as a
  running sum with the same output.

### Key concepts
- **Independent re-implementation.** Tests inside one pipeline share its assumptions. A second path in another tool, written from the
  documentation rather than the code, tests the rules themselves. When the two disagree, either side can be wrong; here it was the new one.
- **Resample what varies together.** Weekly demand is shared by treated and control categories, so the DiD bootstrap draws whole weeks for
  both groups. Two increases on the same SKU are not independent, so the price bootstrap draws SKUs. Customers cross several thresholds, so
  the Gold bootstrap reweights customers across all of them at once.
- **Two intervals for one estimate.** The week-block bootstrap (+4.2% to +22.5%) and a t interval on weekly log ratios (+3.3% to +24.7%)
  agree. When two reasonable methods agree, the interval is not an artefact of one method.
- **Minimum detectable effect.** "No significant effect" means nothing without it. With 343 price increases the data could only detect a
  7.1% change in units (elasticity about 0.8), so the honest wording is "no effect found, and an elasticity of −0.5 could have been missed".
- **Placebo thresholds as a comparison group.** Gold is earned by crossing Rs 20,000; crossing Rs 8,000 … 32,000 is earned the same way
  and changes nothing. The placebos trace the "no effect" curve, and the treatment shows up only as a jump off it (a regression
  discontinuity across thresholds instead of across a running variable).
- **Intervals measure noise, not model error.** A straight line through a curved ratio curve leaves a gap even where nothing happens. The
  bootstrap interval on that gap excluded zero (−6.9% to −0.2%) although the true effect is zero. Running the same test at placebo
  centres exposed the bias (−9.7% at Rs 14,000) and subtracting it fixed the estimate (+0.0%).
- **Reading a query plan.** At this data size timings hardly matter; the plan shape does. Hash joins for equality, piecewise merge (or IE)
  joins for range conditions, and a nested-loop join only as a warning sign. The number to watch is the largest intermediate result
  relative to the inputs.
- **Range join vs running sum.** An as-of balance can be written as "join each item to every date after it" (rows = items × dates) or
  as a running total of signed events (rows = events). Same answer; the second does not grow with the date spine (240,827 rows vs
  38,007,814 on a daily spine). Floating-point sums can differ in the last paisa, so compare rupees with a tolerance and counts exactly.

### Interview Q&A

**Q: All your tests pass. How do you know the pipeline is right and not just consistent with itself?**
A: Tests inside one pipeline share its rules, so a wrong rule passes them all. I add a second implementation from the documentation, in
a different tool, for the numbers that matter most. Here pandas on the raw CSVs reproduced orders, cancellations, order value, cash,
refunds and the year-end receivable. When it disagreed by 3 orders, I traced it to my new code (a case-sensitive email test), which is
also useful: it shows the check can fail.

**Q: Your DiD says +12.9%. How confident are you?**
A: 95% interval +4.2% to +22.5% from resampling whole weeks, treated and control together, and +3.3% to +24.7% from a regression on
weekly log ratios. It is clearly positive but imprecise, because eight weeks per window is not much. I would report "about +13%,
plausibly anywhere from +4% to +22%", and say the placebo year alone produces +6% from Diwali, which is why it is subtracted.

**Q: How do you bootstrap correctly when observations are not independent?**
A: Resample the unit that varies together, not the row. Days in the same week share demand, so resample weeks; events on the same SKU
share a SKU, so resample SKUs; one customer appears at several thresholds, so draw customers once per resample and reuse the draw
everywhere they appear. Row-level resampling would give intervals that are too narrow.

**Q: A test finds no effect of price increases. What do you tell the pricing team?**
A: That we found no effect, and what we could have found. With 343 increases the minimum detectable change is about 7% of units, which
at an 8.8% average increase is an elasticity of about 0.8. So "demand is inelastic" is not supported; "no large response" is. If they need
to know whether elasticity is −0.3 or −0.6, they need more events or a planned test.

**Q: You cannot randomise a loyalty tier. How would you estimate its effect?**
A: Find people who went through the same process without the treatment. Gold is earned by crossing a spend threshold, and spend falls
after any burst. So I measured spend after crossing twelve other thresholds that change nothing, which traces the expected fall at every
spend level, and checked whether Rs 20,000 sits off that curve. It does not: +0.4%, CI −3.1% to +4.0%. A random holdout of the
Gold benefits would still be the stronger test if the business can run one.

**Q: Your confidence interval excludes zero but the true effect is zero. How can that happen?**
A: The interval only covers sampling noise. If the model is wrong, the estimate is biased and the interval is centred in the wrong place.
Here a straight line through a curved relationship produced a −3.6% "effect". Running the same test where nothing happens (placebo
centres) showed similar gaps, which revealed the bias. So I run every causal method on placebos before I read its interval.

**Q: How do you read a DuckDB or Postgres query plan?**
A: Top down for the shape, bottom up for the rows. I check the join operators (hash for equality, merge or IE for ranges, nested loop is
a red flag), where filters are applied, and the largest intermediate result. If an intermediate result is much bigger than the inputs,
there is a fan-out: a range join, a many-to-many join, or a join at the wrong grain. `EXPLAIN ANALYZE` gives actual rows per operator.

**Q: How would you speed up a query that computes a balance at every date?**
A: Replace the range join (every item joined to every later date) with a running sum: one +amount event when the item opens and one
−amount event when it closes, then `SUM() OVER (ORDER BY date)`. The work scales with the number of events, not events × dates. I proved
the rewrite with a comparison against the original on both a monthly and a daily spine before using it.

## Day 5 (Fri 18 Dec 2026): the query console

### What I did
- Built `dashboard/homeco_sql_console.html`, one self-contained page: the 24 questions on the left, the finding as a headline on the
  right, and a toggle between the chart, the answer table and the SQL file. Keyboard (`j`/`k`, `c`/`t`/`s`, `/` to filter), sortable
  tables, copy-the-SQL, and deep links such as `#q16/chart`.
- Made the build a test: `src/dashboard.py` re-runs all 24 SQL files and requires each output to be byte-identical to the published
  answer CSV, requires the 17 answer and 16 statistics tie-outs to pass, and only then writes the page (29/29 page checks).
- Wrote the headlines as code: one small function per question reads the answer table and returns a sentence. Writing them this way
  caught a headline that would have been wrong: Q12's "understated by up to 100%" was the Unknown-city bucket, not a real city.
- Wrote `src/screenshot_dashboard.py`: headless Chromium opens every question in every view at desktop and 390 px and fails on a JS
  error, a missing chart, a short table, a broken shortcut or a sideways scroll (9/9 pass). It caught two real bugs: deep links did
  nothing when only the hash changed, and the header overflowed a phone by 14 px.
- Notebook 05 runs both scripts and lists the 24 headlines.

### Key concepts
- **Byte-identical regeneration as a test.** If the page re-executes the SQL and compares the CSV text, a change in the warehouse, the
  SQL or the library version cannot silently change a published number. Comparing text is stricter than comparing values with a
  tolerance, which is right here because the inputs are fixed; it only works because DuckDB runs on one thread (deterministic float sums).
- **Generated prose.** A headline built from the table cannot drift from the table. The cost is that the code has to handle the edge
  cases a human would notice (an Unknown bucket, a range that rounds to the same number, a percentage that should not carry a sign).
- **Grammar of graphics specs as data.** A Vega-Lite spec is JSON, so Python can write one per question with the rows embedded. The
  browser compiles it (`vegaLite.compile`) to a Vega dataflow and renders SVG. Chart, table and CSV share one source of rows.
- **Measure text with the real font.** Chart libraries size axes by measuring label text. If they measure before the web font has
  loaded, the layout is computed for the fallback font. Waiting for `document.fonts.ready` before the first render avoids it.
- **`replaceState` vs `hashchange`.** Updating the URL with `history.replaceState` keeps a shareable link without adding history entries
  and does not fire `hashchange`; a link that changes only the hash does fire it and needs a listener, or the page ignores it.
- **Testing a UI like a pipeline.** The browser check asserts on outcomes (marks rendered, rows equal to the answer's row count, no
  sideways scroll) rather than on pixels, so it does not break when the styling changes.

### Interview Q&A

**Q: How do you make sure a dashboard shows the same numbers as the analysis?**
A: The dashboard build reads the published answer files and re-runs the queries behind them; if any output differs from the file, the
page is not written. Headlines are generated from the same tables. Then a browser test checks that every view renders the full answer.
In this project that is 29 checks at build time and 9 in the browser.

**Q: Why not build this in Power BI or Tableau?**
A: For a recurring operational report with many users, I would. This page has a different job: show 24 one-off answers next to the SQL
that produced them, so a reviewer can check the logic. A single HTML file needs no licence or server, can live in the repository, and
can be regenerated and tested in CI with the rest of the pipeline.

**Q: Your test compares CSVs byte for byte. Isn't that brittle?**
A: It is strict on purpose. The inputs are fixed Parquet files and DuckDB runs single-threaded, so the same query must give the same
bytes. If a library upgrade changes rounding, I want to know before a number on the page changes. For live data I would compare
values with a stated tolerance instead.

**Q: A stakeholder says a chart "looks wrong". What do you do first?**
A: Switch the same question to the table and the SQL. If the table matches the published answer and the SQL matches what was agreed,
the issue is the chart's encoding (axis, sort, scale) or the reader's expectation, and I fix or explain that. If the table is wrong, it
is a data or query problem, and the tie-out checks tell me which layer.

**Q: How did you choose what to colour red?**
A: Red is reserved for the answer that is a problem: the single SKU carrying Home Decor, spend after a Gold upgrade, COD
cancellations, RTO. Everything else uses neutral or categorical colours, so red means "look here" rather than decoration.

## Day 6 (Sat 19 Dec 2026): what the answers are worth

### What I did
- Wrote eight impact queries in `sql/impact/` (I1–I8): the cost of a COD return-to-origin and whether the sale comes back, returns and
  reorders after a late delivery by region × courier, the spend base of new Gold members, the GST cut each brand type kept, daily units
  by brand type for a difference-in-differences, the margin from every list-price increase, the Jaipur store closure, and a placebo
  check that gives every other city the same comparison as Jaipur.
- Wrote `src/impact.py`: each lever sized as low / base / high, with the range coming either from a measured interval (Day 4, or
  computed here) or from a named assumption with its range. 14 tie-outs to the published answers run first; the script stops if one fails.
- Notebook 06 executed, five charts, and a recommendations report (`reports/recommendations.md`) with owners and next steps.
- Fixed my own break-even: the first version solved a simpler model than the curve it was drawn on (−2.23 against a curve crossing at
  −2.39). Both numbers now come from the same function.

### Key concepts
- **Realised vs annual.** Money already earned (the price increases, the GST margin) and money a year from an action not yet taken are
  different kinds of number. Adding them into one "total opportunity" is a common way to overstate a report.
- **Measured uncertainty vs assumptions.** An interval from the data and a range for a number the data do not contain (courier fees per
  RTO) both widen the answer, but for different reasons, and the reader needs to know which is which to know what would narrow it.
- **Baselines for "recovered".** 25.1% of RTO customers ordered again within 30 days, which sounds like a quarter of the sales come back.
  But 21.6% of customers whose order arrived also ordered again. Only the excess (3.5%) is recovered.
- **Comparing inside cells.** Late deliveries are not random: Courier C and the cities without a store are late more often. Comparing late
  with on-time inside each region × courier cell and pooling the differences removes that mix before asking whether lateness matters.
- **Using the interval, not the point.** When the effect is "not detected", the upper end of its interval is the most it can be worth.
  For Gold that gives a cost cap per member (Rs 98), which is a usable decision even without a significant effect.
- **Break-even instead of a forecast.** The elasticity of a price increase is uncertain, but the elasticity at which the increases
  stop paying (−2.39) is far outside anything the data allow. A decision that holds across the whole interval does not need a precise estimate.
- **A placebo for a one-off event.** One store closed, so there is no sample of closures. Running the same before/after comparison for
  every city where nothing happened shows how big a gap appears by chance (−13.7% to +47.7%), and where Jaipur sits (lowest).
- **Who you cannot follow.** Walk-in guests have no ID, so a closure's loss of guests is invisible in any customer-level analysis. The
  store's own guest sales are the floor on what a closure costs.

### Interview Q&A

**Q: How do you size the impact of a recommendation when you do not have all the costs?**
A: I split the number into what the data measure and what they do not. For COD returns-to-origin, the RTO rate, the value of the orders
and their margin are measured; the courier fee per returned parcel is not, so it enters as a stated range (Rs 150–250). The report
shows low, base and high cases and says which assumption drives the spread, so the person who knows the courier contract can tighten it.

**Q: Your analysis found no effect of the Gold tier. So it is worth nothing?**
A: Not detected is not zero. The 95% interval runs from −3.1% to +4.0% of spend, so Gold could be adding up to 4.0% of the margin a new
member brings in six months, Rs 98. I would turn that into a rule (Gold benefits should cost less than Rs 98 per new member) and
recommend a randomised test of one benefit if the business wants to know more.

**Q: The price increases showed no volume loss. Would you recommend raising prices further?**
A: Not on that alone. The data could only detect an elasticity beyond about −0.80, so a moderate reaction could have been missed. What I
can say is that the increases already taken paid at any elasticity the data allow: they break even only at −2.39. For the next round I
would raise a random half of the eligible SKUs and hold the rest back for 30 days, so the elasticity is measured, not bounded.

**Q: A store closed and its city's customers kept buying online. Was the closure a success?**
A: Two parts. Identified customers kept 82% of the sales they would have made, mostly through the app. Walk-in guests cannot be
followed, and they bought Rs 14.42 lakh at that store in its last year. So the closure gave up Rs 5.4–9.1 lakh of margin a year. Whether
that was right depends on the store's rent and staff costs, which are not in the data; that comparison is what I would ask finance for.

**Q: How do you avoid overstating impact in a report to leadership?**
A: Use the interval rather than the point, value only the excess over a baseline, keep realised and annual amounts apart, list the
assumptions next to the numbers they drive, and tie every input back to an answer that has already been checked. Then rank by the
base case and show the range, so a large but uncertain item is not mistaken for a sure one.

**Q: Courier C is late almost twice as often as A and B (55.5% vs 29.3% of deliveries). Why did you not recommend dropping it?**
A: Because in this data late deliveries do not change returns or reorders: both gaps are within ±1.5 points and not significant, so
even at the worst end the customer value of moving its volume is about Rs 0.33 lakh a year. That makes Courier C a rate and SLA
question. If its rate is lower, keeping it is the cheaper choice; if A and B charge the same, move the volume for service reasons.

## Day 7 (Sun 20 Dec 2026): fresh-clone check and final write-up

### What I did
- Wrote `src/verify_rebuild.py`. It lists every data file and notebook committed at HEAD and compares the rebuilt copy:
  CSV, Parquet and JSON to 12 significant digits and never by half a paisa, notebooks by the text each cell prints, and any
  committed file that the build did not write again counts as a failure. Query timings are left out.
- Cloned the repo into an empty folder, installed the requirements into a new environment (Python 3.13, pandas 3.1, DuckDB 2.0,
  NumPy 2.5, SciPy 1.18) and ran `run_all.sh`. Exit code 0 in 81 seconds, and every check in the chain passed again: 28 validations,
  37 warehouse tests, 17 answer tie-outs, 16 statistics tie-outs, 12 source reconciliations, 14 impact tie-outs, 29 page checks and
  9 browser checks.
- The first comparison passed 79 of 80 files. Notebook 03 was flagged although no answer had changed: it prints each query's run time
  right-aligned, and the checker masked the number but not the padding in front of it. Fixed the mask; 80/80.
- 70 of the 74 data files came back byte-identical. Two query-profile files differ only in timings. `stats.json` and `impact.json`
  differ in the last digits of 21 numbers (at most Rs 3.1e-9). Running those two steps again in the same environment gave
  byte-identical files, so the cause is the library versions, not randomness.
- While testing the checker on the committed tree, it reported 5 Parquet files as different from themselves: nullable integer columns
  turn missing values into NaN, and NaN minus NaN is NaN, which failed the "at most half a paisa" test. Missing values are now compared
  as missing before any arithmetic.
- Added `requirements-lock.txt` with the exact versions that passed, and wrote the final README: results at a glance, the leadership's
  questions answered, reproduce-and-verify with what the check found, and what I would do with real data.

### Key concepts
- **A seeded generator is part of the test.** The raw extracts are not committed; `generate_data.py` rebuilds them from seed 2026.
  If 74 downstream files match, the generator produced the same 42 MB of input, which is a stronger check than storing a hash of it.
- **Results vs measurements.** Row counts, answers and intervals are results and must reproduce. Query run times are measurements of
  the machine and never will. A checker that compares both fails on every run and gets ignored, so it must know the difference.
- **Diagnose drift before tolerating it.** A small difference can come from randomness (unseeded draws, parallel float sums) or from
  a different environment. Re-running the same step twice in the same environment separates the two: identical means environment,
  different means the code is not deterministic and should be fixed, not tolerated.
- **NaN is not equal to itself.** Any comparison or difference that touches a missing value has to handle it first. The same trap as
  `avg()` skipping NULLs on Day 3, in Python this time.
- **Check what should exist, not just what does.** Listing the files committed at HEAD and requiring each one to be rebuilt catches a
  step that silently stopped writing its output. Globbing the working tree would not.
- **Minimums vs a lock file.** `requirements.txt` says what the code needs at least; `requirements-lock.txt` says exactly what produced
  the committed results. Use the lock to reproduce, the minimums to upgrade. Playwright also needs its browser build to match.

### Interview Q&A

**Q: Walk me through this project in two minutes.**
A: HomeCo is a fictional omnichannel retailer with 23 stores, a website, an app and a marketplace, and every team reports a different
number. I generated twelve realistic source extracts with known problems, cleaned them with 39 logged SQL rules (order versions alone
would have overstated sales by 27.9%), and built a star-schema warehouse in DuckDB with an SCD Type 2 customer dimension rebuilt from a
change log. Then I answered 24 leadership questions in SQL, one file each, every answer tied to finance totals. Realised sales grew
50.6%, almost all volume. The causal questions got intervals and placebo groups: the GST cut lifted units 12.9% (CI +4.2% to +22.5%),
Gold has no measurable effect, price increases cost no measurable volume and added Rs 95.59 lakh of margin. 110 checks run from raw file
to answer, a query console shows each answer with its SQL, and a fresh clone reproduces all 80 output files.

**Q: How do you know your SQL answers are right?**
A: Four ways that do not share a failure. Each answer ties to an independent total (17 tie-outs). The warehouse has its own tests (37).
Twelve headline numbers are re-derived from the raw CSVs in pandas with no shared code. And because the data are generated, the cleaning
is scored against an answer key and the causal estimates against the true effects. The pandas path found its own bug on the first run
(a case-sensitive email match), which is the point of writing it independently.

**Q: Why use generated data instead of a public dataset?**
A: For this question set I needed things public data rarely has together: SCD history, effective-dated prices and tax, a known tax
change, a store closure and courier feeds. A generator also gives an answer key, so I can say whether a method recovered the truth,
not just whether it ran. The cost is realism, so the assumptions are written down and the README never presents a finding as a fact
about a real company.

**Q: Your rebuild differed in the 12th digit. Why not just say "close enough"?**
A: I did accept it, but only after finding the cause. Re-running the two steps in the same environment gave byte-identical files, so the
difference came from newer NumPy and SciPy, not from unseeded randomness. If the rerun had differed, the right fix would have been
seeding or single-threading, not a looser tolerance.

**Q: How would you put this into production?**
A: Staging on the real extracts with the 28 validations as an acceptance gate for each load, the SQL as dbt models with the warehouse
tests as dbt tests, a daily schedule, and `verify_rebuild.py` in CI so any changed answer must be explained in the commit. The month-end
receivable would use the running-sum version of Q23, which keeps intermediate rows flat as the date spine grows.

**Q: What would you do differently?**
A: Write the rebuild check on day one, so every day's commit is verified rather than only the last. And for the two questions that
ended in "no measurable effect" (Gold and price increases), I would propose randomised tests up front, since an observational design
can bound the effect but not measure it.
