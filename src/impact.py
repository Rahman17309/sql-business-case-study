"""Day 6: put rupees on the findings. Seven levers, each sized from the warehouse, with its uncertainty and its assumptions.

The 24 answers say what happened. Leadership's next question is "so what is it worth, and what do we do first?". This script
runs the impact queries in sql/impact/ (I1-I8), ties their inputs back to the published answers, and sizes each lever as a
range: a low, base and high case. The ranges come from two places, kept apart in the output:
  - measured uncertainty: 95% intervals from Day 4 (Gold, price elasticity) or computed here (late delivery, GST by brand type);
  - assumptions the data cannot supply (logistics cost of an RTO, conversion to prepaid, cost of capital), listed in ASSUMPTIONS
    with the range used. Every assumption is named in the report next to the number it drives.

All money is ex-GST. "Margin" is gross margin (sales ex-GST less unit cost), the line a pricing or operations change moves.
FY26 (Apr 2025 - Mar 2026) is the run-rate year where a figure is "a year".

Run:  python src/impact.py     -> data/impact/*.csv, data/impact/impact.json; stops if a tie-out fails
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_queries import connect  # noqa: E402
from validate_stats import gst_cut  # noqa: E402  (the Q16 estimator and week-block bootstrap, reused per brand type)

ROOT = Path(__file__).resolve().parents[1]
SQL, ANS, VAL, OUT = ROOT / "sql/impact", ROOT / "data/answers", ROOT / "data/validation", ROOT / "data/impact"
SEED = 2026
LAKH = 1e5

# What the data cannot tell us. Each is a range; the base case is the middle value.
ASSUMPTIONS = {
    "rto_logistics_cost_rs": {"low": 150, "base": 200, "high": 250,
                              "why": "forward + return courier charge and handling for one undelivered parcel; not in any extract"},
    "prepaid_conversion": {"low": 0.20, "base": 0.30, "high": 0.40,
                           "why": "share of COD choosers who switch to prepaid when offered an instant discount at checkout"},
    "converted_rto_risk_vs_cod": {"low": 0.50, "base": 0.75, "high": 1.00,
                                  "why": "RTO risk of the COD orders that convert, relative to the COD average (switchers are likelier "
                                         "to be serious buyers, so lower than average)"},
    "prepaid_incentive_rs": {"low": 50, "base": 50, "high": 50,
                             "why": "scenario: instant discount per converted order (the break-even amount is reported separately)"},
    "cost_of_capital": {"low": 0.09, "base": 0.105, "high": 0.12,
                        "why": "annual cost of cash tied up in receivables (working-capital borrowing rate)"},
}
A = {k: v for k, v in ASSUMPTIONS.items()}


def q(con, name: str) -> pd.DataFrame:
    return con.sql((SQL / f"{name}.sql").read_text()).df()


def ans(qid: str) -> pd.DataFrame:
    return pd.read_csv(ANS / f"{qid}.csv")


# ---------------------------------------------------------------------------------------------------- L1 COD -> prepaid
def cod_rto(i1: pd.DataFrame) -> dict:
    r = i1[(i1.fy == "FY26") & (i1.pay_type == "COD")].iloc[0]
    p_rto = r.rto_orders / r.dispatched
    excess_recovery = max(0.0, (r.recovered_30d_pct - r.delivered_reorder_30d_pct) / 100)
    margin_lost_per_rto = r.rto_value_ex_gst * r.rto_margin_rate_pct / 100 * (1 - excess_recovery) / r.rto_orders
    out = {"fy26_cod_dispatched": int(r.dispatched), "fy26_cod_rto": int(r.rto_orders), "rto_rate": p_rto,
           "rto_value_ex_gst": float(r.rto_value_ex_gst), "rto_margin_rate": r.rto_margin_rate_pct / 100,
           "recovered_30d_pct": float(r.recovered_30d_pct), "baseline_reorder_30d_pct": float(r.delivered_reorder_30d_pct),
           "excess_recovery": excess_recovery, "margin_lost_per_rto": margin_lost_per_rto, "cases": {}}
    for case in ("low", "base", "high"):
        logi = A["rto_logistics_cost_rs"][case]
        cost_per_rto = logi + margin_lost_per_rto
        annual_cost = r.rto_orders * cost_per_rto
        # programme: offer the incentive to every COD chooser; conversion and risk of the converted orders vary together
        conv, risk = A["prepaid_conversion"][case], A["converted_rto_risk_vs_cod"][case]
        converted = r.dispatched * conv
        avoided = converted * p_rto * risk
        breakeven_incentive = p_rto * risk * cost_per_rto
        net = avoided * cost_per_rto - converted * A["prepaid_incentive_rs"][case]
        out["cases"][case] = {"cost_per_rto": cost_per_rto, "annual_rto_cost": annual_cost, "converted_orders": converted,
                              "rto_avoided": avoided, "breakeven_incentive_per_converted_order": breakeven_incentive,
                              "net_annual_value_at_incentive": net}
    return out


# ---------------------------------------------------------------------------------------------------- L2 late delivery
def pooled_gap(cells: pd.DataFrame, n_col: str, k_col: str) -> tuple[float, float]:
    """Late minus on-time rate inside each region x courier cell, pooled with order weights. Returns (gap, se) in points."""
    rows = []
    for (reg, cou), g in cells.groupby(["region", "courier"]):
        late, ont = g[g.delivery == "late"], g[g.delivery == "on time"]
        if late.empty or ont.empty or late[n_col].iloc[0] == 0 or ont[n_col].iloc[0] == 0:
            continue
        n1, k1, n0, k0 = late[n_col].iloc[0], late[k_col].iloc[0], ont[n_col].iloc[0], ont[k_col].iloc[0]
        p1, p0 = k1 / n1, k0 / n0
        rows.append({"w": n1 + n0, "d": p1 - p0, "v": p1 * (1 - p1) / n1 + p0 * (1 - p0) / n0})
    t = pd.DataFrame(rows)
    w = t.w / t.w.sum()
    return 100 * float((w * t.d).sum()), 100 * float(np.sqrt((w ** 2 * t.v).sum()))


def late_delivery(i2: pd.DataFrame, margin_rate: float) -> dict:
    cells = i2[(i2.region != "All") & (i2.courier != "All")]
    out = {}
    for name, n_col, k_col in (("return", "delivered_orders", "orders_with_return"),
                               ("reorder_180d", "orders_with_180d_window", "reordered_180d")):
        gap, se = pooled_gap(cells, n_col, k_col)
        out[name] = {"gap_pts": gap, "se_pts": se, "ci95_pts": [gap - 1.96 * se, gap + 1.96 * se],
                     "p_value": float(2 * stats.norm.sf(abs(gap / se)))}
    tot = i2[(i2.region == "All")]
    c = tot[tot.courier == "Courier C"].set_index("delivery")
    ab = tot[tot.courier.isin(["Courier A", "Courier B"])].groupby("delivery").delivered_orders.sum()
    c_n = c.delivered_orders.sum()
    c_on, ab_on = c.loc["on time", "delivered_orders"] / c_n, ab["on time"] / ab.sum()
    online = tot[tot.courier == "All"]
    aov = online.net_ex_gst.sum() / online.delivered_orders.sum()
    years = 2.0                                       # the shipments cover FY25 and FY26
    late_avoided_per_year = c_n * (ab_on - c_on) / years
    # Ceiling: if the true reorder loss were at the bottom of its interval, each late delivery would cost that share of one order.
    worst_reorder_loss = max(0.0, -out["reorder_180d"]["ci95_pts"][0]) / 100
    worst_return_gain = max(0.0, out["return"]["ci95_pts"][1]) / 100
    out.update({"courier_c_delivered": int(c_n), "courier_c_on_time": c_on, "courier_ab_on_time": ab_on,
                "late_deliveries_avoided_per_year": late_avoided_per_year, "avg_online_order_ex_gst": aov,
                "ceiling_margin_per_year": late_avoided_per_year * (worst_reorder_loss + worst_return_gain) * aov * margin_rate,
                "margin_rate": margin_rate})
    return out


# ---------------------------------------------------------------------------------------------------- L3 Gold
def gold(i3: pd.DataFrame, st: dict) -> dict:
    allr, fy26 = i3[i3.fy_of_upgrade == "All"].iloc[0], i3[i3.fy_of_upgrade == "FY26"].iloc[0]
    g = st["gold_upgrade"]["all_spend"]
    lo, hi = g["placebo_calibrated_ci95_pct"]
    pt = g["placebo_calibrated_pct"]
    per = allr.avg_margin_180d
    return {"fy26_upgrades": int(fy26.upgrades), "avg_margin_180d": float(per), "avg_realised_180d": float(allr.avg_realised_180d),
            "effect_pct": pt, "effect_ci95_pct": [lo, hi],
            "max_value_per_member_rs": per * hi / 100, "point_value_per_member_rs": per * pt / 100,
            "cases": {"low": fy26.upgrades * per * lo / 100, "base": fy26.upgrades * per * pt / 100,
                      "high": fy26.upgrades * per * hi / 100}}


# ---------------------------------------------------------------------------------------------------- L4 GST cut kept
def gst_kept(i4: pd.DataFrame, i5: pd.DataFrame) -> dict:
    nat = i4[(i4.brand_type == "National brand") & (i4.category == "All four categories")].iloc[0]
    pl = i4[(i4.brand_type == "Private label") & (i4.category == "All four categories")].iloc[0]
    res = {"national_kept_rs": float(nat.kept_rs), "national_units": float(nat.realised_units_at_new_price),
           "national_kept_per_unit": float(nat.avg_kept_per_unit_rs), "national_ex_gst_rise_pct": float(nat.avg_ex_gst_rise_pct),
           "private_kept_rs": float(pl.kept_rs), "days": int((pd.Timestamp("2026-03-31") - pd.Timestamp("2025-09-22")).days + 1),
           "did": {}}
    for grp in ("Cut: private label", "Cut: national brands"):
        sub = i5[i5.grp.isin([grp, "Control (18%)"])]
        g = gst_cut(sub, np.random.default_rng(SEED))
        res["did"][grp] = {"net_pct": g["net_pct"], "ci95_pct": g["net_ci95_bootstrap_pct"],
                           "draws": g["_draws"]}
    d_pl, d_nat = res["did"]["Cut: private label"]["draws"], res["did"]["Cut: national brands"]["draws"]
    diff = 100 * (np.exp(d_pl - d_nat) - 1)          # independent resamples, so this interval is conservative
    res["private_minus_national_pct"] = float(100 * (np.exp(np.log(1 + res["did"]["Cut: private label"]["net_pct"] / 100)
                                                            - np.log(1 + res["did"]["Cut: national brands"]["net_pct"] / 100)) - 1))
    res["private_minus_national_ci95_pct"] = [float(np.quantile(diff, .025)), float(np.quantile(diff, .975))]
    for v in res["did"].values():
        v.pop("draws")
    return res


# ---------------------------------------------------------------------------------------------------- L5 price increases
def net_margin_at(e: float, ev: pd.DataFrame) -> float:
    """Extra margin from the increases if units responded with elasticity e: U = U0 (1 + e dp) -> U0 = U / (1 + e dp)."""
    u, dp = ev.realised_units_at_new_price.to_numpy(), ev.price_change.to_numpy()
    u0 = u / (1 + e * dp)
    return float((u * (ev.new_ex_gst - ev.old_ex_gst)).sum() - ((u0 - u) * (ev.old_ex_gst - ev.unit_cost)).sum())


def price_gain(i6: pd.DataFrame, st: dict) -> dict:
    p = st["price_increases"]
    lo, hi = p["elasticity_ci95"]
    # Break-even: the elasticity at which the lost units cancel the extra margin, on the same model as net_margin_at, and the
    # share of units that elasticity would have cost. The search stays where 1 + e dp > 0 for every event.
    from scipy.optimize import brentq
    e_min = -0.999 / float(i6.price_change.max())
    be = brentq(lambda e: net_margin_at(e, i6), e_min, 0.0)
    u = i6.realised_units_at_new_price
    be_loss = 1 - float(u.sum() / (u / (1 + be * i6.price_change)).sum())
    mde_e = -p["minimum_detectable_elasticity"]
    return {"increases": len(i6), "skus": int(i6.sku.nunique()), "avg_increase_pct": 100 * i6.price_change.mean(),
            "units_at_new_price": float(i6.realised_units_at_new_price.sum()),
            "extra_margin_no_response": float(i6.extra_margin_rs.sum()), "elasticity": p["elasticity"],
            "elasticity_ci95": [lo, hi], "breakeven_unit_loss_pct": 100 * be_loss, "breakeven_elasticity": be,
            "net_at_mde_elasticity": net_margin_at(mde_e, i6), "mde_elasticity": mde_e,
            "net_at_minus_1": net_margin_at(-1.0, i6),
            "cases": {"low": net_margin_at(lo, i6), "base": net_margin_at(p["elasticity"], i6), "high": net_margin_at(hi, i6)}}


# ---------------------------------------------------------------------------------------------------- L6 receivables
def receivables(q23: pd.DataFrame, q24: pd.DataFrame) -> dict:
    out_cols = ["outstanding_cod", "outstanding_marketplace", "outstanding_other"]
    avg_month_end = float(q23[out_cols].sum(axis=1).mean())
    in_transit = float(q24[q24.delivery_quarter == "All"].avg_cash_in_transit_rs.iloc[0])
    return {"avg_month_end_outstanding": avg_month_end, "avg_marketplace_in_transit": in_transit,
            "cases": {c: avg_month_end * A["cost_of_capital"][c] for c in ("low", "base", "high")},
            "settle_one_week_faster": in_transit * 7 / float(q24[q24.delivery_quarter == "All"].avg_lag_days.iloc[0])
                                       * A["cost_of_capital"]["base"]}


# ---------------------------------------------------------------------------------------------------- L7 Jaipur closure
def jaipur(i7: pd.DataFrame, i8: pd.DataFrame) -> dict:
    v = i7.set_index(["grp", "period"])
    jc25, jc26 = v.loc[("Jaipur customers", "Jan-Mar 2025"), "realised_ex_gst"], v.loc[("Jaipur customers", "Jan-Mar 2026"), "realised_ex_gst"]
    cc25, cc26 = (v.loc[("Comparison-city customers", p), "realised_ex_gst"] for p in ("Jan-Mar 2025", "Jan-Mar 2026"))
    ratio = (jc26 / jc25) / (cc26 / cc25)
    jc_year = v.loc[("Jaipur customers", "Jan-Dec 2025"), "realised_ex_gst"]
    jc_margin_rate = v.loc[("Jaipur customers", "Jan-Dec 2025"), "margin_ex_gst"] / jc_year
    guests_year = v.loc[("JAI01 walk-in guests", "Jan-Dec 2025"), "realised_ex_gst"]
    guests_margin = v.loc[("JAI01 walk-in guests", "Jan-Dec 2025"), "margin_ex_gst"]
    shortfall_sales = jc_year * (1 - ratio)
    stable = i8[i8.city_type == "Stable store city"].gap_vs_other_stable_cities_pct
    nostore = i8[i8.city_type == "No store"].gap_vs_other_stable_cities_pct
    jg = float(i8[i8.city == "Jaipur"].gap_vs_other_stable_cities_pct.iloc[0])
    allg = i8[i8.city_type.isin(["Stable store city", "No store"])].gap_vs_other_stable_cities_pct
    return {"jaipur_growth_pct": 100 * (jc26 / jc25 - 1), "comparison_growth_pct": 100 * (cc26 / cc25 - 1),
            "relative_pct": 100 * (ratio - 1), "retained_share": ratio,
            "jaipur_customer_sales_2025": float(jc_year), "guest_sales_2025": float(guests_year),
            "guest_margin_2025": float(guests_margin), "customer_shortfall_sales": float(shortfall_sales),
            "customer_shortfall_margin": float(shortfall_sales * jc_margin_rate),
            "jai01_store_share_2025": float(v.loc[("Jaipur customers", "Jan-Dec 2025"), "store_share_pct"]),
            "placebo_stable_range_pct": [float(stable.min()), float(stable.max())],
            "placebo_nostore_range_pct": [float(nostore.min()), float(nostore.max())],
            "cities_below_jaipur": int((allg < jg).sum()), "cities_compared": int(len(allg)),
            "cases": {"low": -float(guests_margin), "base": -float(guests_margin + 0.5 * shortfall_sales * jc_margin_rate),
                      "high": -float(guests_margin + shortfall_sales * jc_margin_rate)}}


# ---------------------------------------------------------------------------------------------------- tie-outs
def tie_outs(con, r: dict) -> list[dict]:
    res = []

    def add(name, expected, got, tol=0.0):
        res.append({"check": name, "expected": float(expected), "got": float(got), "pass": bool(abs(expected - got) <= tol)})

    q19, q20, q15, q17, q11 = ans("q19"), ans("q20"), ans("q15"), ans("q17"), ans("q11")
    cod = q20[(q20.pay_type == "COD") & (q20.channel == "All online")].iloc[0]
    i1c = r["i1"][r["i1"].pay_type == "COD"]
    add("I1 COD dispatched FY25+FY26 = Q20", cod.dispatched, i1c.dispatched.sum())
    add("I1 COD RTO orders FY25+FY26 = Q20", cod.rto_orders, i1c.rto_orders.sum())
    add("I1 COD RTO value incl. GST = Q20 (Re 1 rounding per year)", cod.rto_value_rs, i1c.rto_value_incl_gst.sum(), tol=2)
    i2 = r["i2"]
    for cou in ("Courier A", "Courier B", "Courier C"):
        a = q19[(q19.courier == cou) & (q19.region == "All regions")].iloc[0]
        add(f"I2 {cou} delivered with valid time = Q19 shipments", a.shipments,
            i2[(i2.region == "All") & (i2.courier == cou)].delivered_orders.sum())
    add("I3 upgrades in the Q11 window = Q11 customers", q11.customers.iloc[0],
        r["i3"][r["i3"].fy_of_upgrade == "All"].upgrades_as_in_q11.iloc[0])
    for bt in ("National brand", "Private label"):
        add(f"I4 {bt} SKUs = Q15", q15[(q15.brand_type == bt) & (q15.category == "All four categories")].skus.iloc[0],
            r["i4"][(r["i4"].brand_type == bt) & (r["i4"].category == "All four categories")].skus.iloc[0])
    s2 = con.sql((ROOT / "sql/stats/s2_gst_did_daily.sql").read_text()).df()
    add("I5 treated units (private + national) = S2 treated units", s2[s2.grp.str.startswith("Treated")].units.sum(),
        r["i5"][r["i5"].grp.str.startswith("Cut")].units.sum())
    add("I5 control units = S2 control units", s2[s2.grp.str.startswith("Control")].units.sum(),
        r["i5"][r["i5"].grp.str.startswith("Control")].units.sum())
    s3 = con.sql((ROOT / "sql/stats/s3_price_increase_events.sql").read_text()).df()
    keys = set(zip(r["i6"].sku, pd.to_datetime(r["i6"].change_date)))
    add("I6 the 343 Q17 events are all among the increases", q17[q17.price_increase.str.startswith("4")].events.iloc[0],
        sum((s, pd.Timestamp(d)) in keys for s, d in zip(s3.sku, s3.change_date)))
    jai = con.sql("""SELECT round(sum(s.realised_ex_gst)) FROM fact_sales s JOIN dim_date d USING (date_key)
                     JOIN dim_store st USING (store_key) WHERE st.store_id = 'JAI01'
                     AND d.date BETWEEN DATE '2025-01-01' AND DATE '2025-03-31'""").fetchall()[0][0]
    v = r["i7"].set_index(["grp", "period"])
    add("I7 JAI01 sales Jan-Mar 2025 = fact_sales (customers + guests)", jai,
        v.loc[("Jaipur customers", "Jan-Mar 2025"), "jai01_realised"] + v.loc[("JAI01 walk-in guests", "Jan-Mar 2025"), "jai01_realised"], tol=1)
    i8 = r["i8"]
    add("I8 Jaipur gap = I7 relative change (rounded)", round(100 * (r["levers"]["jaipur"]["retained_share"] - 1), 1),
        i8[i8.city == "Jaipur"].gap_vs_other_stable_cities_pct.iloc[0])
    return res


def summary_table(L: dict) -> pd.DataFrame:
    """One row per lever: annual gross-margin effect (Rs) low / base / high, and what drives the range."""
    c = L["cod"]["cases"]
    rows = [
        {"lever": "Prepaid nudge for COD orders (Rs 50 instant discount)", "kind": "action",
         "low": c["low"]["net_annual_value_at_incentive"], "base": c["base"]["net_annual_value_at_incentive"],
         "high": c["high"]["net_annual_value_at_incentive"],
         "range_from": "assumptions: RTO logistics cost, conversion, risk of converted orders"},
        {"lever": "List-price increases already taken (to 31 Mar 2026)", "kind": "realised",
         "low": L["price"]["cases"]["low"], "base": L["price"]["cases"]["base"], "high": L["price"]["cases"]["high"],
         "range_from": "measured: Day 4 elasticity interval"},
        {"lever": "GST cut kept on national brands (22 Sep 2025 - 31 Mar 2026)", "kind": "realised",
         "low": L["gst"]["national_kept_rs"], "base": L["gst"]["national_kept_rs"], "high": L["gst"]["national_kept_rs"],
         "range_from": "measured (no volume difference found; see interval)"},
        {"lever": "JAI01 closure: margin no longer earned", "kind": "decision taken",
         "low": L["jaipur"]["cases"]["high"], "base": L["jaipur"]["cases"]["base"], "high": L["jaipur"]["cases"]["low"],
         "range_from": "guests certain; customer shortfall within city-to-city noise"},
        {"lever": "Gold tier: extra spend it causes (new FY26 members, first 180 days)", "kind": "programme",
         "low": L["gold"]["cases"]["low"], "base": L["gold"]["cases"]["base"], "high": L["gold"]["cases"]["high"],
         "range_from": "measured: Day 4 placebo-calibrated interval"},
        {"lever": "Move Courier C volume to A/B: customer behaviour value (ceiling)", "kind": "action",
         "low": 0.0, "base": 0.0, "high": L["late"]["ceiling_margin_per_year"],
         "range_from": "measured: no return or reorder gap; high = worst end of both intervals"},
        {"lever": "Receivables: carrying cost of cash outstanding at month-end", "kind": "cost",
         "low": -L["recv"]["cases"]["high"], "base": -L["recv"]["cases"]["base"], "high": -L["recv"]["cases"]["low"],
         "range_from": "assumption: cost of capital 9-12%"},
    ]
    t = pd.DataFrame(rows)
    for col in ("low", "base", "high"):
        t[col + "_lakh"] = (t[col] / LAKH).round(2)
    return t


def run(con=None) -> dict:
    con = con or connect()
    r = {n: q(con, f) for n, f in (("i1", "i1_cod_rto_economics"), ("i2", "i2_late_delivery_consequences"),
                                     ("i3", "i3_gold_value_ceiling"), ("i4", "i4_gst_cut_retained"),
                                     ("i5", "i5_gst_volume_by_brand_type"), ("i6", "i6_price_increase_gain"),
                                     ("i7", "i7_jaipur_closure"), ("i8", "i8_city_growth_placebo"))}
    st = json.loads((VAL / "stats.json").read_text())
    r["levers"] = {"cod": cod_rto(r["i1"]), "late": late_delivery(r["i2"], r["i1"].query("fy == 'FY26' and pay_type == 'COD'").rto_margin_rate_pct.iloc[0] / 100), "gold": gold(r["i3"], st),
                   "gst": gst_kept(r["i4"], r["i5"]), "price": price_gain(r["i6"], st),
                   "recv": receivables(ans("q23"), ans("q24")), "jaipur": jaipur(r["i7"], r["i8"])}
    r["checks"] = tie_outs(con, r)
    r["summary"] = summary_table(r["levers"])
    return r


def jsonable(x):
    if isinstance(x, dict):
        return {k: jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    return x


def main() -> None:
    r = run()
    for c in r["checks"]:
        print(("PASS " if c["pass"] else "FAIL ") + c["check"], f"(expected {c['expected']:,.0f}, got {c['got']:,.0f})")
    failed = [c for c in r["checks"] if not c["pass"]]
    print(f"{len(r['checks']) - len(failed)}/{len(r['checks'])} impact tie-outs passed\n")
    if failed:
        sys.exit(1)
    OUT.mkdir(parents=True, exist_ok=True)
    for n in ("i1", "i2", "i3", "i4", "i6", "i7", "i8"):
        r[n].to_csv(OUT / f"{n}.csv", index=False)
    r["summary"].round(2).to_csv(OUT / "impact_summary.csv", index=False)
    (OUT / "impact.json").write_text(json.dumps(jsonable({"levers": r["levers"], "checks": r["checks"],
                                                          "assumptions": ASSUMPTIONS, "seed": SEED}), indent=1))
    print(r["summary"][["lever", "low_lakh", "base_lakh", "high_lakh"]].to_string(index=False))


if __name__ == "__main__":
    main()
