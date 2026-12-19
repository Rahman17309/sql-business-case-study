# HomeCo: what the 24 answers are worth, and what to do first

**To:** CEO, CFO and leadership team · **From:** Analytics · **Data to:** 31 Mar 2026 (FY25 and FY26) · **Basis:**
[`notebooks/06_impact.ipynb`](../notebooks/06_impact.ipynb), [`sql/impact/`](../sql/impact/) (I1–I8), [`src/impact.py`](../src/impact.py),
Day 4 intervals in [`data/validation/stats.json`](../data/validation/stats.json)

HomeCo is a fictional retailer and the data are generated (see the [README](../README.md#the-source-data)). Every figure below is
printed by the notebook; nothing is typed in by hand.

## In one paragraph

The biggest money in the data has already been made, and it came from **pricing**. The 400 list-price increases taken in FY25 and FY26
(average +8.6%) added **Rs 95.7 lakh** of gross margin on the 74,943 units sold at the new prices, and units did not measurably react.
Even at the pessimistic end of the measured elasticity (−0.42) they added Rs 81.8 lakh; they would only have lost money if they had cost
**20.5% of units** (an elasticity of −2.39). The second-largest item is also pricing: national brands passed on only 55% of the
22 Sep 2025 GST cut, which kept **Rs 12.8 lakh** of margin in 191 days, and the private label (which passed on 95%) did not gain
measurably more units for its generosity. Against that, the operational fixes the answers point to are small in rupees: a prepaid nudge
for cash-on-delivery orders is worth **Rs 0.1–1.4 lakh a year**, moving Courier C's volume has **no measurable revenue effect**, and the
cash tied up in receivables costs **Rs 1.1–1.4 lakh a year**. Closing the Jaipur store gave up **Rs 5.4–9.1 lakh** of margin a year,
at least Rs 5.4 lakh of it from walk-in guests nobody can follow. The Gold tier changes nothing measurable, so its benefits should cost
less than **Rs 98 per new member** in their first six months.

![The levers side by side](../images/06_impact_ranges.png)

## The levers, ranked by what they are worth

Gross margin (ex-GST sales less unit cost), Rs lakh. "Realised" rows are money already earned and are not added to the annual rows.

| # | Lever | Kind | Low | Base | High | What sets the range |
|---|---|---|---:|---:|---:|---|
| 1 | List-price increases already taken (to 31 Mar 2026) | realised | 81.77 | 95.59 | 116.55 | measured: Day 4 elasticity interval (−0.42 to +0.70) |
| 2 | GST cut kept on national brands (22 Sep 2025 – 31 Mar 2026) | realised | 12.77 | 12.77 | 12.77 | measured; no volume difference found |
| 3 | JAI01 closure: margin no longer earned, a year | decision taken | −9.13 | −7.25 | −5.36 | guests certain; the customer gap is within city-to-city noise |
| 4 | Gold tier: extra margin it causes (FY26's 2,847 new members, first 180 days) | programme | −2.13 | 0.31 | 2.78 | measured: Day 4 placebo-calibrated interval |
| 5 | Receivables: carrying cost of month-end cash outstanding, a year | cost | −1.44 | −1.26 | −1.08 | assumption: cost of capital 9–12% |
| 6 | Prepaid nudge for COD orders (Rs 50 instant discount), a year | action | 0.09 | 0.58 | 1.41 | assumptions: RTO courier cost, conversion, risk of switchers |
| 7 | Move Courier C volume to A/B: customer-behaviour value, a year | action | 0.00 | 0.00 | 0.33 | measured: no return or reorder gap; high = worst end of both intervals |

## Recommendations

### 1. Make pricing a tested, owned process (Owner: CFO and category heads)

**Finding.** 400 increases on 323 SKUs, average +8.6%. Margin added at the new prices if units did not react: Rs 95.72 lakh. Day 4
measured the reaction on the 343 cleanest increases: units 0.0% vs expected (95% CI −3.7% to +6.1%), elasticity −0.00 (−0.42 to +0.70).

**How sure.** The data could only detect an elasticity beyond about −0.80, so "no reaction" is a bound, not a fact. The money is robust
to that: at −0.80 the increases still added Rs 68.32 lakh, at −1.0 Rs 61.04 lakh, and they break even only at −2.39 (20.5% of units lost).

![Extra margin from the increases at each elasticity](../images/06_price_increase_net.png)

**Do.**
- Run the next round of increases as a **controlled test**: pick the eligible SKUs, raise a random half and hold the other half for 30 days.
  The Day 4 method then measures the elasticity directly instead of bounding it, and the held-back half costs little because the
  test can stop early if units fall.
- Track the 30-day unit change of every increase on the dashboard, with the category as the control (the Q17 method), so a
  price that hurts is spotted in weeks.
- **What would change this:** an elasticity near −1 or worse in the test. Then increases should be smaller and targeted at the SKUs
  with the least reaction.

### 2. Decide the GST pass-through policy explicitly (Owner: CFO with Legal)

**Finding.** National brands' ex-GST prices rose 3.00% on 22 Sep 2025 (Rs 46.37 a unit), keeping **Rs 12.77 lakh** on 35,599 units in
the 191 days to 31 Mar 2026. The private label kept Rs 641 (shelf-price rounding). Units in the cut categories rose relative to the 18%
categories, net of the FY25 placebo year, by +13.6% for national brands (95% CI +3.8% to +24.5%) and +9.9% for the private label
(−0.1% to +21.4%). The difference, private label minus national, is −3.2% (−13.4% to +7.7%): no evidence that passing on more bought
more volume.

![Units by brand type](../images/06_gst_by_brand_type.png)

**How sure.** The intervals are wide (each window is eight weeks), so a modest volume benefit from full pass-through cannot be ruled out.
Unit cost does not change in the product master; if suppliers raised their prices on 22 Sep, part of the Rs 12.77 lakh sits with them.

**Do.**
- Treat pass-through as a **decision with an owner**, not something each brand manager sets. Analytics can say what it earned; whether
  keeping part of a tax cut is acceptable to customers and regulators is for finance and legal.
- Confirm with buying whether supplier costs moved on 22 Sep 2025, so the margin figure is split correctly.

### 3. Judge store closures on guests as well as members (Owner: Head of Retail)

**Finding.** JAI01 closed on 31 Dec 2025. In Jan–Mar 2026 Jaipur's identified customers bought +18.1% more than a year earlier, against
+44.2% in the cities whose stores did not change: Jaipur kept 82% of the sales it would otherwise have had, through the app and website.
In 2025, walk-in guests (no loyalty number) bought Rs 14.42 lakh at JAI01, Rs 5.36 lakh of margin, and cannot be followed.

**How sure.** Guests are certain to be lost from the store; some may buy online without a loyalty number, which the data cannot see.
Jaipur's −18.1% gap is the lowest of the 19 cities compared (stable store cities range from −10.4% to +17.6%, cities without a store
from −13.7% to +47.7%), so it is probably real, but one city's quarter is noisy. The range keeps both readings: Rs 5.36 lakh (guests
only) to Rs 9.13 lakh (guests plus the full gap) of margin a year.

![Jaipur against the other cities](../images/06_jaipur_vs_cities.png)

**Do.**
- Before the next closure, compare the store's occupancy cost with **guest margin plus the measured customer gap**, not with member sales alone.
- Ask stores to capture a phone number at checkout: guests make 51.6% of store sales (Day 2), and every guest who joins can be followed.
- Re-measure Jaipur after Diwali 2026, when a full year is available.

### 4. Cap what Gold costs until it is tested (Owner: Head of CRM)

**Finding.** Gold upgrades have no measurable effect on spend: +0.4% (95% CI −3.1% to +4.0%) against 12 placebo thresholds (Day 4). A new
Gold member brings Rs 2,434 of margin in the 180 days after upgrading (sales Rs 6,726). The most Gold can be adding is 4.0% of that:
**Rs 98 per member** (point estimate Rs 11). For FY26's 2,847 new members, between −Rs 2.13 lakh and Rs 2.78 lakh.

**Do.**
- Keep the cost of Gold benefits (discounts, free delivery, gifts) below Rs 98 per new member in their first six months, or cut them.
- If the tier is meant to change behaviour, test one benefit on a random half of new Gold members; the placebo-threshold method
  (Day 4) can then be checked against a true experiment.

### 5. Treat COD and Courier C as cost and service questions (Owner: Head of E-commerce Operations)

**COD.** In FY26, 443 of 4,356 dispatched COD orders came back undelivered (10.17%), Rs 13.24 lakh ex-GST. Only 3.5% of those sales were
recovered: 25.1% of RTO customers ordered again within 30 days, but so did 21.6% of customers whose COD order arrived. An RTO costs its
margin (Rs 1,038) plus courier fees both ways (assumed Rs 150–250): **Rs 5.49 lakh a year** in the base case. COD's share of dispatched
online orders already fell from 14.8% in FY25 to 11.7% in FY26.

A prepaid nudge (instant discount on switching to prepaid) breaks even at **Rs 60, 94 or 131** per switched order in the low, base and
high cases; at Rs 50 it nets Rs 0.09–1.41 lakh a year.

![Prepaid discount break-even](../images/06_cod_prepaid_breakeven.png)

**Courier C.** On time 44.5% vs 70.7% for A and B together (Q19). Inside each region × courier cell, late orders are returned
+0.12 points more often (95% CI −0.32 to +0.56) and their customers reorder within 180 days −0.35 points less often (−1.45 to +0.75):
neither is distinguishable from zero. Moving C's volume avoids about 1,541 late deliveries a year; even at the worst end of both
intervals that is worth at most **Rs 0.33 lakh** of margin a year.

**Do.**
- If a prepaid discount is offered, keep it **below Rs 60** (the low-case break-even) and A/B test it at checkout.
- Negotiate Courier C on rate and SLA penalties, or move volume if A and B quote the same price; the customer data do not justify
  paying more for speed.
- **What would change this:** courier rates per shipment (not in any extract) and a customer-satisfaction measure. Lateness may
  hurt reviews or complaints that these extracts do not contain.

### 6. Leave receivables alone (Owner: Finance)

On average Rs 12.02 lakh is outstanding at month-end, mostly marketplace settlements in transit (Rs 6.74 lakh on an average day,
paid every Monday a median 10 days after delivery, Q24). At a 9–12% cost of capital that is **Rs 1.08–1.44 lakh a year**; settling one
week faster would save about Rs 0.50 lakh. Not worth a project; keep the month-end receivable check (Q23) as a control.

## Assumptions

| Assumption | Low | Base | High | Used in |
|---|---:|---:|---:|---|
| Courier fees and handling for one RTO parcel, both ways | Rs 150 | Rs 200 | Rs 250 | COD |
| Share of COD choosers who switch when offered a prepaid discount | 20% | 30% | 40% | COD |
| RTO risk of switchers relative to the COD average | 0.50 | 0.75 | 1.00 | COD |
| Prepaid discount per switched order (scenario) | Rs 50 | Rs 50 | Rs 50 | COD |
| Annual cost of capital | 9.0% | 10.5% | 12.0% | Receivables |

Everything else is measured from the warehouse. The low, base and high cases move all COD assumptions together, so the range is wide
rather than optimistic.

## Limits

- **No cost data beyond unit cost.** Store rent, staff, courier rates and marketing spend are not in the extracts, so every figure is
  gross margin. A closure, a courier switch or a loyalty tier can only be judged in full with those costs.
- **Short windows.** Jaipur has one post-closure quarter; the GST comparison uses eight-week windows. Both are re-measurable as data arrive.
- **Bounds, not effects.** For Gold and price increases the data say "no effect detected", and the money is sized on the interval,
  not on zero.
- **Generated data.** The generator's true effects are known (Day 4): +12% units for the GST cut, none for Gold or price increases,
  and late delivery does not affect customer behaviour. The methods above recover them, which is what makes them worth using on
  real data, where the answers are not known in advance.

## Next steps

1. Pricing test on the next round of increases (random half of eligible SKUs, 30 days), measured with the Q17 method.
2. Pass-through decision for future tax changes, with supplier-cost confirmation for 22 Sep 2025.
3. Phone capture at store checkout, and a guest-share line in the store closure template.
4. Cap or test Gold benefits.
5. Prepaid-discount A/B test below Rs 60; Courier C renegotiation on rates.
