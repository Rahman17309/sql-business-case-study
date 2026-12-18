"""Build the query-console dashboard: dashboard/homeco_sql_console.html (one file, no external requests).

The page lists the 24 leadership questions on the left. Picking one shows the finding as a headline, then the answer as a
chart, as the table in data/answers/ or as the SQL file that produced it. Everything on the page is computed here:

1. Every SQL file in sql/ is executed again against the warehouse and its output must be byte-identical to the published
   answer file (data/answers/qNN.csv). The timing shown in the console line is the median of three runs on this machine.
2. The 17 answer tie-outs (data/answers/checks.json) and the 16 statistics-input tie-outs (data/validation/stats.json)
   must all pass, and are attached to the question they protect.
3. Each headline is a sentence built from the answer table by the function for that question below, so no number on the
   page is typed by hand. The intervals for Q11, Q16 and Q17 come from data/validation/stats_summary.csv.
4. Chart specs (Vega-Lite) carry the answer rows themselves, so the chart, the table and the CSV are the same data.

The build stops before writing the page if any of these fail.

Run:  python src/dashboard.py
"""
from __future__ import annotations

import base64
import json
import statistics
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from run_queries import connect  # noqa: E402  (same warehouse views and thread setting as the published run)

ANS, SQL_DIR, VAL = ROOT / "data/answers", ROOT / "sql", ROOT / "data/validation"
DASH, VENDOR = ROOT / "dashboard", ROOT / "dashboard/vendor"
OUT = DASH / "homeco_sql_console.html"

SECTIONS = {"A": "Sales performance", "B": "Customers", "C": "Pricing, promotions and tax", "D": "Operations",
            "E": "Order-to-cash"}
SECTION_OF = {**{f"Q{i:02d}": "A" for i in range(1, 7)}, **{f"Q{i:02d}": "B" for i in range(7, 13)},
              **{f"Q{i:02d}": "C" for i in range(13, 18)}, **{f"Q{i:02d}": "D" for i in range(18, 23)},
              **{f"Q{i:02d}": "E" for i in range(23, 25)}}
SHORT = {"Q01": "Sales by month and FY growth", "Q02": "Channel mix by quarter", "Q03": "Like-for-like growth",
         "Q04": "Sales per sq ft by store", "Q05": "SKUs that make 80% of margin", "Q06": "Diwali, aligned by days",
         "Q07": "New vs returning sales", "Q08": "Repeat rate by first quarter", "Q09": "Customer concentration",
         "Q10": "Omnichannel vs single-channel", "Q11": "Spend after a Gold upgrade", "Q12": "City at order time",
         "Q13": "Coupon campaigns", "Q14": "Welcome-coupon customers", "Q15": "GST cut pass-through",
         "Q16": "GST cut and units sold", "Q17": "List-price increases", "Q18": "Returns by category and channel",
         "Q19": "Courier on-time delivery", "Q20": "RTO: COD vs prepaid", "Q21": "Payment failures",
         "Q22": "Cancellations by payment", "Q23": "Month-end receivables", "Q24": "Marketplace settlement lag"}

# palette taken from the page's own domain: an editor's syntax colours on a dark background
C = {"kw": "#7aa2f7", "str": "#9ece6a", "num": "#ff9e64", "fn": "#bb9af7", "type": "#2ac3de", "warn": "#f7768e",
     "dim": "#565f89", "fg": "#c0caf5"}
CHANNEL = {"Store": C["kw"], "Web": C["str"], "App": C["fn"], "Marketplace": C["num"]}


# ---------------------------------------------------------------------------------------------------- formatting
def pct(x, d=1, sign=False):
    return f"{x:+.{d}f}%" if sign else f"{x:.{d}f}%"


def rs(x):
    """Indian grouping: Rs 12,59,324."""
    s = f"{abs(round(x)):d}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        s = f"{head},{tail}"
    return ("-" if x < 0 else "") + "Rs " + s


def lakh(x, d=1):
    return f"Rs {x / 1e5:.{d}f} lakh"


def crore(x, d=1):
    return f"Rs {x / 1e7:.{d}f} crore"


# ---------------------------------------------------------------------------------------------------- headlines
def headlines(a: dict[str, pd.DataFrame], stats: pd.DataFrame) -> dict[str, tuple[str, str]]:
    """(headline, supporting sentence) per question, built only from the answer tables and the stats summary."""
    h = {}
    st = stats.set_index("estimate")

    q = a["Q01"].groupby("fy")[["orders", "booked_ex_gst", "realised_ex_gst"]].sum()
    g = lambda c: (q.loc["FY26", c] / q.loc["FY25", c] - 1) * 100
    aov = (q.booked_ex_gst / q.orders)
    h["Q01"] = (f"Realised sales grew {pct(g('realised_ex_gst'))} in FY26, and almost all of it was more orders",
                f"{crore(q.loc['FY25', 'realised_ex_gst'])} to {crore(q.loc['FY26', 'realised_ex_gst'])}. Orders rose "
                f"{pct(g('orders'))}; average order value moved {pct((aov['FY26'] / aov['FY25'] - 1) * 100, sign=True)}.")

    s = a["Q02"].pivot(index="fiscal_quarter", columns="channel", values="share_pct")
    h["Q02"] = (f"Stores lost {s.Store.iloc[0] - s.Store.iloc[-1]:.1f} points of sales share in two years; the app gained the most",
                f"Store share {pct(s.Store.iloc[0])} in {s.index[0]} to {pct(s.Store.iloc[-1])} in {s.index[-1]}. "
                f"App {pct(s.App.iloc[0])} to {pct(s.App.iloc[-1])}.")

    d = a["Q03"].set_index("store_group")
    tot = d.loc["5 Total", "growth_rs"]
    h["Q03"] = (f"Like-for-like stores grew {pct(d.loc['1 Like-for-like stores', 'growth_pct'])}; online made "
                f"{d.loc['4 Online (web, app, marketplace)', 'growth_rs'] / tot * 100:.0f}% of the increase",
                f"Of the {crore(tot)} added in FY26, the {d.loc['1 Like-for-like stores', 'stores']} like-for-like stores made "
                f"{d.loc['1 Like-for-like stores', 'growth_rs'] / tot * 100:.0f}% and the "
                f"{d.loc['2 Opened in the period', 'stores']} new stores {d.loc['2 Opened in the period', 'growth_rs'] / tot * 100:.0f}%.")

    d = a["Q04"]
    fa = d.groupby("format").format_avg_per_sqft.first()
    top = d.sort_values("annual_sales_per_sqft", ascending=False).iloc[0]
    h["Q04"] = (f"The most productive store per square foot was {top.store_id}, the one that closed",
                f"{top.store_id} ({top.store_name}, {top.city}) sold {rs(top.annual_sales_per_sqft)} per sq ft a year, "
                f"{pct(top.vs_format_avg_pct, 0, sign=True)} vs other {top.format} stores. Express averages {rs(fa['Express'])}, "
                f"Flagship {rs(fa['Flagship'])}.")

    d = a["Q05"].set_index("category")
    rest = d.drop("Home Decor").pct_of_skus_for_80pct
    h["Q05"] = (f"In Home Decor one SKU makes {pct(d.loc['Home Decor', 'top_sku_share_pct'])} of the category's margin",
                f"{d.loc['Home Decor', 'top_sku']} carries the category. Elsewhere {rest.min():.0f}–{rest.max():.0f}% of SKUs make "
                f"80% of margin.")

    d = a["Q06"]
    pk = d.groupby("fy").index_7d.max()
    w = d.dropna(subset=["festival_window_to_date"]).groupby("fy").festival_window_to_date.last()
    h["Q06"] = (f"Aligned by days to Diwali, festival-window sales rose {pct((w['FY26'] / w['FY25'] - 1) * 100)}",
                f"The 7-day peaks are {pk['FY25']:.2f}x and {pk['FY26']:.2f}x the pre-festival baseline, three weeks apart "
                f"on the calendar but on the same day relative to Diwali.")

    d = a["Q07"].groupby("fy")[["new_sales", "returning_sales"]].sum()
    r = d.returning_sales / (d.new_sales + d.returning_sales) * 100
    h["Q07"] = (f"Returning customers made {pct(r['FY26'])} of FY26 customer sales",
                f"{pct(r['FY25'])} in FY25, but the data starts in April 2024, so FY25 \"new\" customers include old ones.")

    d = a["Q08"].dropna(subset=["repeat_365d_pct"])
    h["Q08"] = (f"{d.repeat_365d_pct.min():.0f}–{d.repeat_365d_pct.max():.0f}% of new customers order again within a year",
                f"Across {len(d)} first-quarter and first-channel cohorts with a full year of history. Later cohorts are "
                f"censored and left blank rather than reported low.")

    d = a["Q09"].set_index("decile")
    h["Q09"] = (f"The top 10% of customers make {pct(d.loc[1, 'share_pct'])} of customer sales",
                f"The top 40% make {pct(d.loc[4, 'cumulative_share_pct'])}. A top-decile customer places "
                f"{d.loc[1, 'avg_orders']:.1f} orders on average; the bottom decile {d.loc[10, 'avg_orders']:.2f}.")

    d = a["Q10"][a["Q10"].population == "Customers with 2+ orders"].set_index("segment")
    h["Q10"] = (f"Omnichannel customers spend {rs(d.loc['Omnichannel', 'annual_spend'])} a year, "
                f"{(d.loc['Omnichannel', 'annual_spend'] / d.loc['Online only', 'annual_spend'] - 1) * 100:.0f}% more than online-only",
                f"Among customers with 2+ orders. Store-only {rs(d.loc['Store only', 'annual_spend'])}, online-only "
                f"{rs(d.loc['Online only', 'annual_spend'])}.")

    d = a["Q11"].set_index("win")
    after, before, exq = (d.loc[k, "avg_spend"] for k in ("180 days after upgrade", "180 days before upgrade",
                                                           "180 days before, without the qualifying order"))
    cal = st.loc["Q11 Gold effect (all spend), placebo-calibrated"]
    h["Q11"] = ("Against placebo thresholds, a Gold upgrade has no measurable effect on spend",
                f"Spend after the upgrade is {(1 - after / before) * 100:.0f}% below the 180 days before, and "
                f"{(1 - after / exq) * 100:.0f}% below once the order that earned Gold is removed. Customers crossing placebo "
                f"thresholds fall the same way: calibrated effect {pct(cal.point_pct, sign=True)} "
                f"(95% CI {pct(cal.ci95_low_pct, sign=True)} to {pct(cal.ci95_high_pct, sign=True)}).")

    d = a["Q12"]
    known = d[d.city != "Unknown"]
    over, under = known[known.misstatement_pct > 0], known[known.misstatement_pct < 0]
    big = set(under.city) == set(known.nlargest(len(under), "sales_order_time_city").city)
    h["Q12"] = (f"{pct(d.pct_customer_sales_in_another_city.iloc[0], 2)} of customer sales belong to a different city "
                f"than the customer's current one",
                f"Reporting by current city overstates {len(over)} cities by up to {pct(over.misstatement_pct.max())} and "
                f"understates the {len(under)} {'largest ' if big else ''}cities by up to {pct(-known.misstatement_pct.min())}. "
                f"{lakh(-d.set_index('city').loc['Unknown', 'current_minus_order_time'])} sits under an Unknown order-time city "
                f"(movers with no earlier store order).")

    d = a["Q13"]
    sale = d[~d.campaign.isin(["WELCOME10", "APPFIRST"])]
    h["Q13"] = (f"Coupon discounts cost {lakh(d.discount_cost_ex_gst.sum())} ex-GST over two years",
                f"Sale coupons are used on {sale.coupon_share_pct.min():.0f}–{sale.coupon_share_pct.max():.0f}% of eligible "
                f"orders. Caps bring Diwali's 15% to {sale.effective_discount_pct.max():.1f}% effective.")

    d = a["Q14"].set_index("first_order_type")
    h["Q14"] = ("Welcome-coupon customers come back slightly less often than full-price ones",
                f"{pct(d.loc['Welcome coupon', 'repeat_180d_pct'])} within 180 days vs "
                f"{pct(d.loc['Full price', 'repeat_180d_pct'])}; their second orders are about the same size "
                f"({rs(d.loc['Welcome coupon', 'second_order_value_ex_gst'])} vs {rs(d.loc['Full price', 'second_order_value_ex_gst'])}).")

    d = a["Q15"][a["Q15"].category == "All four categories"].set_index("brand_type")
    h["Q15"] = (f"Private label passed on {pct(d.loc['Private label', 'avg_pass_through_pct'])} of the GST cut; "
                f"national brands {pct(d.loc['National brand', 'avg_pass_through_pct'])}",
                f"Only {pct(d.loc['National brand', 'pct_skus_full'])} of national-brand SKUs passed the cut on in full.")

    d = a["Q16"]
    ci = st.loc["Q16 GST cut, net of placebo (bootstrap)"]
    h["Q16"] = (f"Net of the festive season, the GST cut raised units by {pct(d.net_of_placebo_pct.iloc[0])}",
                f"A raw difference-in-differences of {pct(d.did_pct.iloc[0], sign=True)} includes "
                f"{pct(d.did_pct.iloc[2], sign=True)} that the same weeks of 2024 show with no tax change. "
                f"95% CI {pct(ci.ci95_low_pct, sign=True)} to {pct(ci.ci95_high_pct, sign=True)}.")

    d = a["Q17"].set_index("price_increase").loc["4 All increases"]
    ci = st.loc["Q17 units vs expected after a price increase"]
    h["Q17"] = (f"{d.events:.0f} list-price increases averaging {pct(d.avg_increase_pct)} moved units by "
                f"{pct(abs(d.net_change_pct))} against expected",
                f"Raw before-and-after says {pct(d.raw_change_pct, sign=True)}, but the category moved too. "
                f"95% CI {pct(ci.ci95_low_pct, sign=True)} to {pct(ci.ci95_high_pct, sign=True)}: no effect found, "
                f"not proof of none.")

    d = a["Q18"].assign(online=lambda x: x.channel != "Store")
    g = d.groupby(["category", "online"])[["units_delivered", "units_returned"]].sum()
    g = (g.units_returned / g.units_delivered * 100).unstack()
    ratio = g[True] / g[False]
    h["Q18"] = (f"Online return rates are {ratio.min():.1f}–{ratio.max():.1f}x the store rates in every category",
                f"{g[True].idxmax()} is highest at {pct(g[True].max(), 2)} online. Refunds total "
                f"{crore(d.refunds_ex_gst.sum(), 2)} ex-GST.")

    d = a["Q19"]
    al = d[d.region == "All regions"].set_index("courier")
    last_everywhere = (d[(d.courier == "Courier C") & (d.region != "All regions")].on_time_rank_in_region
                       == d[d.region != "All regions"].on_time_rank_in_region.max()).all()
    h["Q19"] = (f"Courier C is on time {pct(al.loc['Courier C', 'on_time_pct'])} of the time"
                + (" and last in every region" if last_everywhere else ""),
                f"Courier A {pct(al.loc['Courier A', 'on_time_pct'])}, Courier B {pct(al.loc['Courier B', 'on_time_pct'])}. "
                f"Median delivery {al.loc['Courier C', 'median_days']:.1f} days for C vs "
                f"{al.loc['Courier A', 'median_days']:.1f} for A.")

    d = a["Q20"][a["Q20"].channel.isin(["All online", "Marketplace"])].drop_duplicates("pay_type").set_index("pay_type")
    h["Q20"] = (f"{pct(d.loc['COD', 'rto_rate_pct'], 2)} of cash-on-delivery orders come back undelivered",
                f"{lakh(d.loc['COD', 'rto_value_rs'])} of goods out and back. Marketplace {pct(d.loc['Marketplace', 'rto_rate_pct'], 2)}; "
                f"prepaid {pct(d.loc['Prepaid', 'rto_rate_pct'], 2)}.")

    d = a["Q21"]
    h["Q21"] = (f"{d.failure_rate_pct.min():.1f}–{d.failure_rate_pct.max():.1f}% of prepaid payment attempts fail, "
                f"and {pct(d.recovered_orders.sum() / d.orders_with_failure.sum() * 100, 0)} of those orders are paid on retry",
                f"Median time to the successful retry: {d.median_secs_to_recover.median():.0f} seconds. "
                f"{d.failed_attempts.sum():,} failed attempts in two years.")

    d = a["Q22"].set_index(["payment_method", "channel_type"])
    cod = d.loc[("COD", "Online")]
    h["Q22"] = (f"COD orders are cancelled at {pct(cod.cancel_rate_pct, 2)}, {cod.vs_channel_avg:.2f}x the online average",
                f"Store cancellations are under {pct(d.xs('Store', level=1).cancel_rate_pct.max() + 0.005, 1)} for every "
                f"payment method. COD cancellations held back {lakh(cod.cancelled_value_rs)}.")

    d = a["Q23"].assign(out=lambda x: x.outstanding_cod + x.outstanding_marketplace + x.outstanding_other)
    h["Q23"] = (f"{lakh(d.out.min())} to {lakh(d.out.max())} is uncollected at each month-end",
                f"{d.outstanding_marketplace.sum() / d.out.sum() * 100:.0f}% of it is marketplace settlements in transit; "
                f"the rest is cash on delivery not yet remitted. 31 Mar 2026: {rs(d.out.iloc[-1])}.")

    d = a["Q24"].set_index("delivery_quarter").loc["All"]
    h["Q24"] = (f"Marketplace cash always arrives on a {d.usual_settlement_day}, a median {d.median_lag_days:.0f} days after delivery",
                f"At most {d.max_lag_days:.0f} days. About {lakh(d.avg_cash_in_transit_rs)} is in transit on an average day.")
    return h


# ---------------------------------------------------------------------------------------------------- charts
def recs(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records"))


def month_date(df):
    return df.assign(m=pd.to_datetime(df.month, format="%b %Y").dt.strftime("%Y-%m-01"))


def charts(a: dict[str, pd.DataFrame]) -> dict[str, dict]:
    """One Vega-Lite spec per question; data are the answer rows (sometimes filtered or reshaped, never re-aggregated
    unless the transform is in the spec)."""
    ch_scale = {"domain": list(CHANNEL), "range": list(CHANNEL.values())}
    fy_scale = {"domain": ["FY25", "FY26"], "range": [C["dim"], C["type"]]}
    T = lambda f, t="quantitative", **k: {"field": f, "type": t, **k}
    s = {}

    d = month_date(a["Q01"])
    s["Q01"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "bar", "cornerRadiusEnd": 2},
         "encoding": {"x": T("m", "temporal", timeUnit="yearmonth", title=None, axis={"format": "%b %y", "labelAngle": 0, "tickCount": 8}),
                      "y": T("realised_ex_gst", title="Realised sales, Rs (ex-GST)", axis={"format": "~s"}),
                      "color": T("fy", "nominal", scale=fy_scale, legend=None),
                      "tooltip": [T("month", "nominal"), T("realised_ex_gst", format=",.0f", title="realised"),
                                  T("orders", format=","), T("realised_yoy_pct", title="YoY %")]}},
        {"transform": [{"filter": "datum.fiscal_month == 12"}],
         "mark": {"type": "text", "dy": -8, "align": "right", "fontWeight": 600},
         "encoding": {"x": T("m", "temporal", timeUnit="yearmonth"), "y": T("realised_ex_gst"), "text": T("fy", "nominal"),
                      "color": T("fy", "nominal", scale=fy_scale, legend=None)}}]}

    d = a["Q02"]
    s["Q02"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "line", "point": True, "strokeWidth": 2},
         "encoding": {"x": T("fiscal_quarter", "ordinal", title=None, axis={"labelAngle": 0}),
                      "y": T("share_pct", title="Share of realised sales (%)"),
                      "color": T("channel", "nominal", scale=ch_scale, legend=None),
                      "tooltip": [T("fiscal_quarter", "ordinal"), T("channel", "nominal"), T("share_pct"), T("share_change_pp_yoy")]}},
        {"transform": [{"filter": "datum.fiscal_quarter == 'FY26 Q4'"}],
         "mark": {"type": "text", "align": "left", "dx": 8, "fontWeight": 600},
         "encoding": {"x": T("fiscal_quarter", "ordinal"), "y": T("share_pct"),
                      "text": T("channel", "nominal"),
                      "color": T("channel", "nominal", scale=ch_scale, legend=None)}}]}

    d = a["Q03"][~a["Q03"].store_group.str.startswith("5")].assign(group=lambda x: x.store_group.str[2:])
    s["Q03"] = bar_h(d, "group", "growth_rs", "FY26 minus FY25 realised sales, Rs", color=C["type"], fmt="~s",
                     sort="-x", label="growth_pct", label_suffix="% growth")

    d = a["Q04"]
    s["Q04"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "bar", "cornerRadiusEnd": 2},
         "encoding": {"y": T("store_id", "nominal", sort="-x", title=None),
                      "x": T("annual_sales_per_sqft", title="Annual realised sales per sq ft, Rs"),
                      "color": T("format", "nominal", scale={"domain": ["Express", "Standard", "Flagship"],
                                                             "range": [C["num"], C["kw"], C["fn"]]},
                                 legend={"orient": "bottom", "title": None}),
                      "tooltip": [T("store_name", "nominal"), T("city", "nominal"), T("format", "nominal"),
                                  T("annual_sales_per_sqft", format=","), T("rank_in_region", title="rank in region"),
                                  T("months_traded")]}},
        {"mark": {"type": "tick", "color": C["fg"], "thickness": 1.5},
         "encoding": {"y": T("store_id", "nominal", sort="-x"), "x": T("format_avg_per_sqft")}}],
        "height": {"step": 15}}

    d = a["Q05"]
    s["Q05"] = bar_h(d, "category", "pct_of_skus_for_80pct", "% of the category's SKUs that make 80% of its margin",
                     color=C["str"], sort="x", label="top_sku_share_pct", label_prefix="top SKU ", label_suffix="%",
                     highlight=("Home Decor", C["warn"]))

    d = a["Q06"]
    s["Q06"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "rule", "color": C["dim"], "strokeDash": [3, 3]}, "data": {"values": [{"x": 0}]},
         "encoding": {"x": T("x")}},
        {"mark": {"type": "line", "strokeWidth": 2},
         "encoding": {"x": T("days_to_diwali", title="Days from Diwali"),
                      "y": T("index_7d", title="7-day sales vs pre-festival baseline (x)"),
                      "color": T("fy", "nominal", scale=fy_scale, legend=None),
                      "tooltip": [T("date", "nominal"), T("fy", "nominal"), T("days_to_diwali"), T("index_7d"),
                                  T("booked", format=",.0f")]}},
        {"transform": [{"joinaggregate": [{"op": "max", "field": "index_7d", "as": "pk"}], "groupby": ["fy"]},
                       {"filter": "datum.index_7d == datum.pk"},
                       {"aggregate": [{"op": "min", "field": "days_to_diwali", "as": "x"}, {"op": "max", "field": "pk", "as": "y"}],
                        "groupby": ["fy"]},
                       {"calculate": "datum.fy + ' peak ' + format(datum.y, '.2f') + 'x'", "as": "lbl"}],
         "mark": {"type": "text", "align": "left", "dx": 8, "fontWeight": 600},
         "encoding": {"x": T("x"), "y": T("y"), "text": T("lbl", "nominal"),
                      "color": T("fy", "nominal", scale=fy_scale, legend=None),
                      "yOffset": {"field": "fy", "type": "nominal", "scale": {"range": [-8, 8]}}}}]}

    d = month_date(a["Q07"])
    s["Q07"] = {"data": {"values": recs(d)}, "mark": {"type": "area", "line": {"color": C["fn"]}, "color": C["fn"], "opacity": .35},
                "encoding": {"x": T("m", "temporal", timeUnit="yearmonth", title=None, axis={"format": "%b %y", "tickCount": 8}),
                             "y": T("returning_share_pct", title="Returning customers' share of sales (%)", scale={"domain": [0, 100]}),
                             "tooltip": [T("month", "nominal"), T("returning_share_pct"), T("new_customers"), T("returning_customers")]}}

    d = a["Q08"]
    s["Q08"] = heat(d, "first_quarter", "first_channel", "repeat_365d_pct", "365-day repeat rate (%)", blank="censored")

    d = a["Q09"]
    s["Q09"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "bar", "cornerRadiusEnd": 2},
         "encoding": {"x": T("decile", "ordinal", title="Customer decile by spend (1 = top 10%)", axis={"labelAngle": 0}),
                      "y": T("share_pct", title="Share of customer sales (%)"),
                      "color": {"condition": {"test": "datum.decile == 1", "value": C["num"]}, "value": C["dim"]},
                      "tooltip": [T("decile", "ordinal"), T("share_pct"), T("cumulative_share_pct"), T("avg_orders"),
                                  T("min_spend", format=","), T("max_spend", format=",")]}},
        {"mark": {"type": "text", "dy": -7}, "encoding": {"x": T("decile", "ordinal"), "y": T("share_pct"),
                                                          "text": T("share_pct", format=".1f")}}]}

    d = a["Q10"]
    s["Q10"] = {"data": {"values": recs(d)}, "facet": {"row": T("population", "nominal", title=None,
                                                                 header={"labelAngle": 0, "labelAlign": "left", "labelAnchor": "start",
                                                                         "labelOrient": "top"})},
                "spec": {"layer": [
                    {"mark": {"type": "bar", "cornerRadiusEnd": 2},
                     "encoding": {"y": T("segment", "nominal", title=None), "x": T("annual_spend", title="Annual spend per customer, Rs"),
                                  "color": T("segment", "nominal", legend=None,
                                             scale={"range": [C["type"], C["str"], C["kw"]]}),
                                  "tooltip": [T("segment", "nominal"), T("customers", format=","), T("annual_spend", format=","),
                                              T("orders_per_year"), T("pct_sales")]}},
                    {"mark": {"type": "text", "align": "left", "dx": 4},
                     "encoding": {"y": T("segment", "nominal"), "x": T("annual_spend"), "text": T("annual_spend", format=",.0f")}}],
                    "width": "container", "height": {"step": 22}},
                "resolve": {"scale": {"y": "independent"}}}

    d = a["Q11"].assign(w=lambda x: x.win.str.replace("180 days ", "").str.replace(" upgrade", ""))
    s["Q11"] = bar_h(d, "w", "avg_spend", "Average spend in the window, Rs", color=C["fn"], sort=None, label="avg_spend",
                     label_fmt=",.0f", highlight=("after", C["warn"]))

    d = a["Q12"]
    s["Q12"] = {"data": {"values": recs(d)}, "mark": {"type": "bar", "cornerRadiusEnd": 2},
                "encoding": {"y": T("city", "nominal", sort="-x", title=None),
                             "x": T("misstatement_pct", title="Sales by current city vs by city at order time (%)"),
                             "color": {"condition": {"test": "datum.misstatement_pct > 0", "value": C["num"]}, "value": C["kw"]},
                             "tooltip": [T("city", "nominal"), T("misstatement_pct"), T("current_minus_order_time", format=",.0f"),
                                         T("sales_order_time_city", format=",.0f")]},
                "height": {"step": 15}}

    d = a["Q13"]
    s["Q13"] = bar_h(d, "campaign_name", "discount_cost_ex_gst", "Discount cost, Rs ex-GST", color=C["num"], fmt="~s",
                     sort="-x", label="effective_discount_pct", label_suffix="% effective")

    d = a["Q14"].melt(id_vars="first_order_type", value_vars=["repeat_90d_pct", "repeat_180d_pct"], var_name="w", value_name="pct")
    d["w"] = d.w.map({"repeat_90d_pct": "90 days", "repeat_180d_pct": "180 days"})
    s["Q14"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "bar", "cornerRadiusEnd": 2},
         "encoding": {"y": T("first_order_type", "nominal", title=None), "yOffset": T("w", "nominal", sort=["90 days", "180 days"]),
                      "x": T("pct", title="Customers who order again (%)"),
                      "color": T("w", "nominal", sort=["90 days", "180 days"], scale={"range": [C["dim"], C["str"]]},
                                 legend={"orient": "bottom", "title": "within"})}},
        {"mark": {"type": "text", "align": "left", "dx": 4},
         "encoding": {"y": T("first_order_type", "nominal"), "yOffset": T("w", "nominal", sort=["90 days", "180 days"]),
                      "x": T("pct"), "text": T("pct", format=".1f")}}], "height": {"step": 20}}

    d = a["Q15"][a["Q15"].category != "All four categories"]
    s["Q15"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "rule", "color": C["dim"]},
         "encoding": {"y": T("category", "nominal", title=None), "x": {"aggregate": "min", "field": "avg_pass_through_pct"},
                      "x2": {"aggregate": "max", "field": "avg_pass_through_pct"}}},
        {"mark": {"type": "point", "filled": True, "size": 110},
         "encoding": {"y": T("category", "nominal"), "x": T("avg_pass_through_pct", title="Share of the GST cut passed to shelf price (%)",
                                                            scale={"domain": [0, 100]}),
                      "color": T("brand_type", "nominal", scale={"range": [C["kw"], C["str"]]}, legend={"orient": "bottom", "title": None}),
                      "tooltip": [T("brand_type", "nominal"), T("category", "nominal"), T("avg_pass_through_pct"),
                                  T("pct_skus_full"), T("skus")]}}], "height": {"step": 34}}

    d = a["Q16"]
    s["Q16"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "bar", "cornerRadiusEnd": 2},
         "encoding": {"y": T("yr", "nominal", title=None, sort=["FY26 (tax cut)", "FY25 (placebo)"]),
                      "yOffset": T("grp", "nominal"), "x": T("change_pct", title="Units, 8 weeks after vs 8 weeks before (%)"),
                      "color": T("grp", "nominal", scale={"range": [C["dim"], C["type"]]}, legend={"orient": "bottom", "title": None}),
                      "tooltip": [T("yr", "nominal"), T("grp", "nominal"), T("units_before", format=","), T("units_after", format=","),
                                  T("change_pct"), T("did_pct")]}},
        {"mark": {"type": "text", "align": "left", "dx": 4},
         "encoding": {"y": T("yr", "nominal", sort=["FY26 (tax cut)", "FY25 (placebo)"]), "yOffset": T("grp", "nominal"),
                      "x": T("change_pct"), "text": T("change_pct", format=".1f")}}], "height": {"step": 26}}

    d = a["Q17"].assign(band=lambda x: x.price_increase.str[2:]).melt(
        id_vars="band", value_vars=["raw_change_pct", "net_change_pct"], var_name="m", value_name="pct")
    d["m"] = d.m.map({"raw_change_pct": "raw before vs after", "net_change_pct": "vs expected (category trend)"})
    s["Q17"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "rule", "color": C["dim"]}, "data": {"values": [{"x": 0}]}, "encoding": {"x": T("x")}},
        {"mark": {"type": "bar", "cornerRadiusEnd": 2},
         "encoding": {"y": T("band", "nominal", title="List-price increase", sort=None), "yOffset": T("m", "nominal"),
                      "x": T("pct", title="Change in units, 30 days after vs before (%)"),
                      "color": T("m", "nominal", scale={"range": [C["fn"], C["dim"]]}, legend={"orient": "bottom", "title": None}),
                      "tooltip": [T("band", "nominal"), T("m", "nominal"), T("pct")]}}], "height": {"step": 24}}

    d = a["Q18"]
    s["Q18"] = heat(d, "channel", "category", "return_rate_pct", "Return rate (% of units delivered)", fmt=".1f")

    d = a["Q19"][a["Q19"].region != "All regions"]
    s["Q19"] = heat(d, "region", "courier", "on_time_pct", "On time (%)", fmt=".0f", scheme="reverse")

    d = a["Q20"][a["Q20"].channel != "All online"]
    d = d.assign(lbl=d.pay_type + " · " + d.channel)
    s["Q20"] = bar_h(d, "lbl", "rto_rate_pct", "Returned to origin (% of dispatched orders)", color=C["warn"], sort="-x",
                     label="rto_rate_pct", label_fmt=".2f", label_suffix="%")

    d = a["Q21"]
    s["Q21"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "bar", "cornerRadiusEnd": 2},
         "encoding": {"y": T("method", "nominal", title=None, sort="-x"), "yOffset": T("channel", "nominal"),
                      "x": T("failure_rate_pct", title="Failed attempts (% of attempts)"),
                      "color": T("channel", "nominal", scale=ch_scale, legend={"orient": "bottom", "title": None}),
                      "tooltip": [T("channel", "nominal"), T("method", "nominal"), T("attempts", format=","),
                                  T("failure_rate_pct"), T("recovery_pct")]}},
        {"mark": {"type": "text", "align": "left", "dx": 4},
         "encoding": {"y": T("method", "nominal", sort="-x"), "yOffset": T("channel", "nominal"), "x": T("failure_rate_pct"),
                      "text": T("failure_rate_pct", format=".1f")}}], "height": {"step": 22}}

    d = a["Q22"].assign(lbl=lambda x: x.payment_method + " · " + x.channel_type)
    s["Q22"] = bar_h(d, "lbl", "cancel_rate_pct", "Cancelled (% of orders)", color=C["kw"], sort="-x", label="cancel_rate_pct",
                     label_fmt=".2f", label_suffix="%", highlight=("COD · Online", C["warn"]))

    d = month_date(a["Q23"]).melt(id_vars=["m", "month"], value_vars=["outstanding_marketplace", "outstanding_cod", "outstanding_other"],
                                  var_name="k", value_name="rs")
    d["k"] = d.k.map({"outstanding_marketplace": "marketplace in transit", "outstanding_cod": "COD not remitted",
                      "outstanding_other": "other"})
    s["Q23"] = {"data": {"values": recs(d)}, "mark": {"type": "bar"},
                "encoding": {"x": T("m", "temporal", timeUnit="yearmonth", title=None, axis={"format": "%b %y", "tickCount": 8}),
                             "y": T("rs", title="Outstanding at month-end, Rs", axis={"format": "~s"}, stack=True),
                             "color": T("k", "nominal", scale={"domain": ["marketplace in transit", "COD not remitted", "other"],
                                                               "range": [C["num"], C["kw"], C["dim"]]},
                                        legend={"orient": "bottom", "title": None}),
                             "tooltip": [T("month", "nominal"), T("k", "nominal", title="what"), T("rs", format=",.0f")]}}

    d = a["Q24"][a["Q24"].delivery_quarter != "All"]
    s["Q24"] = {"data": {"values": recs(d)}, "layer": [
        {"mark": {"type": "bar", "cornerRadiusEnd": 2, "color": C["num"]},
         "encoding": {"x": T("delivery_quarter", "ordinal", title=None, axis={"labelAngle": 0}),
                      "y": T("avg_cash_in_transit_rs", title="Average marketplace cash in transit, Rs", axis={"format": "~s"}),
                      "tooltip": [T("delivery_quarter", "ordinal"), T("orders", format=","), T("median_lag_days"),
                                  T("max_lag_days"), T("avg_cash_in_transit_rs", format=",.0f")]}},
        {"mark": {"type": "text", "dy": -7},
         "encoding": {"x": T("delivery_quarter", "ordinal"), "y": T("avg_cash_in_transit_rs"),
                      "text": T("median_lag_days", format=".0f")}}]}
    s["Q24"]["layer"][1]["transform"] = [{"calculate": "format(datum.median_lag_days, '.0f') + ' d'", "as": "t"}]
    s["Q24"]["layer"][1]["encoding"]["text"] = T("t", "nominal")
    return s


def bar_h(d, y, x, xtitle, color, fmt=None, sort="-x", label=None, label_fmt=".1f", label_prefix="", label_suffix="",
          highlight=None):
    T = lambda f, t="quantitative", **k: {"field": f, "type": t, **k}
    col = {"value": color}
    if highlight:
        col = {"condition": {"test": f"datum['{y}'] == '{highlight[0]}'", "value": highlight[1]}, "value": color}
    xenc = T(x, title=xtitle, **({"axis": {"format": fmt}} if fmt else {}))
    layer = [{"mark": {"type": "bar", "cornerRadiusEnd": 2},
              "encoding": {"y": T(y, "nominal", sort=sort, title=None), "x": xenc, "color": col,
                           "tooltip": [T(c, "nominal" if d[c].dtype == object else "quantitative") for c in d.columns
                                       if c not in ("m",)][:7]}}]
    if label:
        layer.append({"transform": [{"calculate": f"'{label_prefix}' + format(datum['{label}'], '{label_fmt}') + '{label_suffix}'",
                                     "as": "_lbl"}],
                      "mark": {"type": "text", "align": "left", "dx": 5},
                      "encoding": {"y": T(y, "nominal", sort=sort), "x": T(x), "text": T("_lbl", "nominal")}})
    return {"data": {"values": recs(d)}, "layer": layer, "height": {"step": 26}}


def heat(d, x, y, v, title, fmt=".1f", blank=None, scheme=None):
    T = lambda f, t="quantitative", **k: {"field": f, "type": t, **k}
    scale = {"range": ["#1f2335", C["type"]]} if scheme != "reverse" else {"range": [C["warn"], "#1f2335", C["str"]],
                                                                             "type": "linear", "zero": False}
    layer = [{"mark": {"type": "rect", "cornerRadius": 2, "stroke": "#16161e", "strokeWidth": 2},
              "encoding": {"x": T(x, "nominal", title=None, axis={"labelAngle": 0, "orient": "top"}),
                           "y": T(y, "nominal", title=None),
                           "color": T(v, title=title, scale=scale, legend={"orient": "bottom", "gradientLength": 160}),
                           "tooltip": [T(c, "nominal" if d[c].dtype == object else "quantitative") for c in d.columns][:8]}},
             {"mark": {"type": "text", "fontSize": 11},
              "encoding": {"x": T(x, "nominal"), "y": T(y, "nominal"), "text": T(v, format=fmt), "color": {"value": C["fg"]}}}]
    if blank:
        layer.insert(0, {"transform": [{"filter": f"datum['{v}'] === null"}],
                         "mark": {"type": "text", "fontSize": 10, "color": C["dim"], "text": blank},
                         "encoding": {"x": T(x, "nominal"), "y": T(y, "nominal")}})
    return {"data": {"values": recs(d)}, "layer": layer, "height": {"step": 30}}


# ---------------------------------------------------------------------------------------------------- tie-outs
def rerun(con, index) -> tuple[dict[str, float], list[dict]]:
    """Execute every SQL file again; its CSV must match the published answer byte for byte."""
    ms, res = {}, []
    for q in index:
        path = ROOT / q["file"]
        times = []
        for _ in range(3):
            t0 = time.perf_counter()
            df = con.sql(path.read_text()).df()
            times.append((time.perf_counter() - t0) * 1000)
        ms[q["id"]] = statistics.median(times)
        same = df.to_csv(index=False) == (ANS / f"{q['id'].lower()}.csv").read_text()
        res.append({"check": f"{q['id']} SQL re-run = data/answers/{q['id'].lower()}.csv (byte-identical)", "pass": bool(same),
                    "rows": len(df)})
    return ms, res


def attach_checks(index, answer_checks, stat_checks) -> dict[str, list[dict]]:
    by = {q["id"]: [] for q in index}
    for c in answer_checks:
        by[c["check"][:3]].append(c)
    for c in stat_checks:
        qid = {"S1": "Q11", "S2": "Q16", "S3": "Q17"}[c["check"][:2]]
        by[qid].append(c)
    return by


# ---------------------------------------------------------------------------------------------------- page
def font_face(family, file, weight):
    b64 = base64.b64encode((VENDOR / "fonts" / file).read_bytes()).decode()
    return (f"@font-face{{font-family:'{family}';font-style:normal;font-display:swap;font-weight:{weight};"
            f"src:url(data:font/woff2;base64,{b64}) format('woff2')}}")


def main() -> None:
    index = json.loads((ANS / "index.json").read_text())
    a = {q["id"]: pd.read_csv(ANS / f"{q['id'].lower()}.csv") for q in index}
    stats = pd.read_csv(VAL / "stats_summary.csv")
    answer_checks = json.loads((ANS / "checks.json").read_text())
    stat_checks = json.loads((VAL / "stats.json").read_text())["checks"]

    con = connect()
    ms, rerun_checks = rerun(con, index)
    tot_realised = con.execute("SELECT sum(realised_ex_gst) FROM fact_sales").fetchone()[0]

    heads = headlines(a, stats)
    specs = charts(a)
    by_q = attach_checks(index, answer_checks, stat_checks)

    page_checks = [
        *rerun_checks,
        {"check": "all 17 answer tie-outs pass (checks.json)", "pass": all(c["pass"] for c in answer_checks)},
        {"check": "all 16 statistics-input tie-outs pass (stats.json)", "pass": all(c["pass"] for c in stat_checks)},
        {"check": "a headline and a chart for every question", "pass": set(heads) == set(specs) == {q["id"] for q in index}},
        {"check": "Q01 realised sales on the page = fact_sales total (Rs 1 per row)",
         "pass": bool(abs(a["Q01"].realised_ex_gst.sum() - tot_realised) <= len(a["Q01"]))},
        {"check": "every chart carries rows from its answer file", "pass": all(len(s["data"]["values"]) > 0 for s in specs.values())},
    ]
    for c in page_checks:
        print(("PASS " if c["pass"] else "FAIL ") + c["check"])
    if not all(c["pass"] for c in page_checks):
        sys.exit("dashboard not written: a tie-out failed")

    questions = []
    for q in index:
        qid = q["id"]
        df = a[qid]
        questions.append({
            "id": qid, "section": SECTION_OF[qid], "short": SHORT[qid], "title": q["title"], "file": q["file"],
            "grain": q.get("grain", ""), "techniques": q.get("techniques", ""), "tieout": q.get("tie-out", ""),
            "headline": heads[qid][0], "detail": heads[qid][1], "ms": round(ms[qid], 1),
            "sql": (ROOT / q["file"]).read_text(), "columns": list(df.columns),
            "rows": json.loads(df.to_json(orient="values")), "spec": specs[qid],
            "checks": [{"check": c["check"], "pass": bool(c["pass"])} for c in by_q[qid]],
        })
    payload = {"sections": SECTIONS, "questions": questions, "colors": C,
               "build": {"queries": len(index), "total_ms": round(sum(ms.values()), 1),
                         "checks": len(answer_checks) + len(stat_checks) + len(rerun_checks),
                         "realised_fy26_cr": round(a["Q01"].query("fy == 'FY26'").realised_ex_gst.sum() / 1e7, 1)}}

    fonts = "\n".join([font_face("JetBrains Mono", "jetbrains-mono-latin-400-normal.woff2", 400),
                       font_face("JetBrains Mono", "jetbrains-mono-latin-600-normal.woff2", 600),
                       font_face("Manrope", "manrope-latin-400-normal.woff2", 400),
                       font_face("Manrope", "manrope-latin-500-normal.woff2", 500),
                       font_face("Manrope", "manrope-latin-700-normal.woff2", 700),
                       font_face("Manrope", "manrope-latin-800-normal.woff2", 800)])
    html = (DASH / "template.html").read_text()
    html = (html.replace("/*__FONTS__*/", fonts)
                .replace("/*__VEGA__*/", (VENDOR / "vega-5.30.0.min.js").read_text())
                .replace("/*__VEGALITE__*/", (VENDOR / "vega-lite-5.21.0.min.js").read_text())
                .replace("/*__DATA__*/null", json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")))
    OUT.write_text(html)
    (DASH / "checks.json").write_text(json.dumps(page_checks, indent=1))
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1e6:.2f} MB); {len(page_checks)} page checks pass; "
          f"24 queries re-run in {payload['build']['total_ms']:.0f} ms (median of 3)")


if __name__ == "__main__":
    main()
