"""Interval estimates and comparison groups for the three causal questions (Q11, Q16, Q17).

Wednesday's SQL gave point estimates. This script asks how sure we can be, with the data each query already uses:

  Q16  GST cut -> units (difference-in-differences with a placebo year). Daily units from sql/stats/s2_gst_did_daily.sql.
       95% interval two ways: a week-block bootstrap of the exact Q16 estimator, and a regression on weekly log ratios
       (treated / control) with a t interval.
  Q17  List-price increases -> units (pooled actual vs expected). Events from sql/stats/s3_price_increase_events.sql.
       95% interval from a bootstrap that resamples SKUs (a SKU's events move together), per size band and overall, plus the
       smallest elasticity the 343 events could have detected.
  Q11  Gold upgrade -> spend. Spend windows around 13 cumulative-spend thresholds from sql/stats/s1_threshold_windows.sql.
       Only Rs 20,000 changes anything (Gold); the other twelve are placebos earned the same way. The Gold effect is the gap
       between the Rs 20,000 ratio and a line through its placebo neighbours, with a customer bootstrap. The same gap is
       measured at six placebo centres; their average is the bias of the line itself, and the calibrated estimate removes it.

Every input is tied back to the published answer (q11.csv, q16.csv, q17.csv) before any statistics are run; the script exits
with an error if a tie-out fails. Because the data are generated, the true effects are known (see TRUE_EFFECTS) and the
script reports whether each interval covers the truth. That is a test of the method, not a finding about HomeCo.

Run:  python src/validate_stats.py        -> data/validation/stats.json, gold_thresholds.csv, price_bands.csv
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_queries import connect  # noqa: E402  (same warehouse views as the 24 answers)

ROOT = Path(__file__).resolve().parents[1]
STATS_SQL, ANS, OUT = ROOT / "sql/stats", ROOT / "data/answers", ROOT / "data/validation"
SEED, B = 2026, 10_000

# What the generator does (src/generate_data.py), used only to score the methods:
TRUE_EFFECTS = {
    "gst_cut_units_pct": 12.0,   # w_mat[after_cut, cut_cats] *= 1.12: the cut categories' share of lines rises 12% relative to the rest
    "gold_spend_pct": 0.0,       # tiers are labels computed from spend after the fact; nothing in ordering behaviour reads them
    "price_increase_units_pct": 0.0,  # the SKU on a line is drawn by popularity only; price never enters demand
}


def run_sql(con, name: str) -> pd.DataFrame:
    return con.sql((STATS_SQL / f"{name}.sql").read_text()).df()


def pct(log_effect):
    return 100 * (np.exp(log_effect) - 1)


def ci(draws, level=0.95):
    a = (1 - level) / 2
    return [float(np.quantile(draws, a)), float(np.quantile(draws, 1 - a))]


# ---------------------------------------------------------------------------------------------------- Q16 GST cut
def gst_weekly(daily: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Weekly units per group, one frame per year with columns T, C indexed by week 0-15 (0-7 before, 8-15 after)."""
    w = daily.pivot_table(index=["yr", "week_idx"], columns="grp", values="units", aggfunc="sum")
    w.columns = ["C" if c.startswith("Control") else "T" for c in w.columns]
    return {yr: w.loc[yr] for yr in w.index.get_level_values(0).unique()}


def did_log(wk: pd.DataFrame, before_idx, after_idx) -> np.ndarray:
    """Q16's estimator on (possibly resampled) weeks: ln(T_after/T_before) - ln(C_after/C_before). Vectorised over rows."""
    T, C = wk["T"].to_numpy(), wk["C"].to_numpy()
    return (np.log(T[after_idx].sum(-1) / T[before_idx].sum(-1)) - np.log(C[after_idx].sum(-1) / C[before_idx].sum(-1)))


def gst_cut(daily: pd.DataFrame, rng) -> dict:
    wk = gst_weekly(daily)
    cut, plac = wk["FY26 (tax cut)"], wk["FY25 (placebo)"]
    before, after = np.arange(8), np.arange(8, 16)
    point = {k: float(did_log(v, before, after)) for k, v in (("cut", cut), ("placebo", plac))}
    net = point["cut"] - point["placebo"]
    # Week-block bootstrap: resample 8 of the 8 weeks in each window, treated and control together, each year independently.
    draws = {}
    for k, v in (("cut", cut), ("placebo", plac)):
        bi = rng.integers(0, 8, size=(B, 8))
        ai = 8 + rng.integers(0, 8, size=(B, 8))
        draws[k] = did_log(v, bi, ai)
    net_draws = draws["cut"] - draws["placebo"]
    # Regression on weekly log ratios: y = ln(T/C) per week; net DiD = (mean y_after - mean y_before) in FY26 minus the same in FY25.
    cells = {(yr, win): np.log(v["T"].to_numpy()[idx] / v["C"].to_numpy()[idx])
             for yr, v in (("cut", cut), ("placebo", plac)) for win, idx in (("b", before), ("a", after))}
    reg = (cells["cut", "a"].mean() - cells["cut", "b"].mean()) - (cells["placebo", "a"].mean() - cells["placebo", "b"].mean())
    se = np.sqrt(sum(c.var(ddof=1) / len(c) for c in cells.values()))
    dof = sum(len(c) for c in cells.values()) - 4
    tcrit = stats.t.ppf(0.975, dof)
    return {
        "did_pct": pct(point["cut"]), "placebo_did_pct": pct(point["placebo"]), "net_pct": pct(net),
        "net_ci95_bootstrap_pct": [pct(x) for x in ci(net_draws)],
        "share_of_draws_above_zero": float((net_draws > 0).mean()),
        "placebo_ci95_bootstrap_pct": [pct(x) for x in ci(draws["placebo"])],
        "weekly_regression": {"net_pct": pct(reg), "se_log": float(se), "dof": int(dof),
                              "ci95_pct": [pct(reg - tcrit * se), pct(reg + tcrit * se)],
                              "p_value_two_sided": float(2 * stats.t.sf(abs(reg / se), dof))},
        "true_pct": TRUE_EFFECTS["gst_cut_units_pct"],
        "_draws": net_draws, "_weekly": wk,
    }


# ---------------------------------------------------------------------------------------------------- Q17 price increases
def pooled_net(after, expected):
    return after.sum(-1) / expected.sum(-1) - 1


def price_increases(ev: pd.DataFrame, rng) -> tuple[dict, pd.DataFrame]:
    rows, all_draws = [], None
    for band, g in [("4 All increases", ev)] + sorted(ev.groupby("band")):
        sku = g.groupby("sku").agg(after=("after_units", "sum"), expected=("expected_after", "sum"),
                                   dp=("price_change", "sum"), n=("price_change", "size"))
        k = len(sku)
        counts = rng.multinomial(k, np.full(k, 1 / k), size=B)            # SKU-cluster bootstrap
        a, e = counts @ sku.after.to_numpy(), counts @ sku.expected.to_numpy()
        dp = (counts @ sku.dp.to_numpy()) / (counts @ sku.n.to_numpy())   # average increase in the resample
        net_d = a / e - 1
        net = g.after_units.sum() / g.expected_after.sum() - 1
        lo, hi = ci(net_d)
        rows.append({"band": band, "events": len(g), "skus": k, "avg_increase_pct": 100 * g.price_change.mean(),
                     "net_change_pct": 100 * net, "ci_low_pct": 100 * lo, "ci_high_pct": 100 * hi,
                     "elasticity": net / g.price_change.mean(),
                     "elasticity_ci_low": float(np.quantile(net_d / dp, 0.025)),
                     "elasticity_ci_high": float(np.quantile(net_d / dp, 0.975))})
        if band.startswith("4"):
            all_draws = net_d
    bands = pd.DataFrame(rows).sort_values("band").reset_index(drop=True)
    allrow = bands[bands.band.str.startswith("4")].iloc[0]
    se = float(all_draws.std(ddof=1))
    mde = (1.96 + 0.84) * se                                              # 80% power, two-sided 5%
    out = {"net_change_pct": float(allrow.net_change_pct),
           "net_ci95_pct": [float(allrow.ci_low_pct), float(allrow.ci_high_pct)],
           "elasticity": float(allrow.elasticity),
           "elasticity_ci95": [float(allrow.elasticity_ci_low), float(allrow.elasticity_ci_high)],
           "bootstrap_se_pct": 100 * se,
           "minimum_detectable_change_pct": 100 * mde,
           "minimum_detectable_elasticity": float(mde / ev.price_change.mean()),
           "true_pct": TRUE_EFFECTS["price_increase_units_pct"], "_draws": all_draws}
    return out, bands


# ---------------------------------------------------------------------------------------------------- Q11 Gold upgrade
NEIGHBOURS = 6000   # the line through the placebo thresholds uses those within Rs 6,000 of the centre, the centre left out


def threshold_curve(sums: pd.DataFrame, measure: str) -> pd.Series:
    """ln(after / before) per threshold, from summed spend. measure: 'before_180' or 'before_180_ex_qual'."""
    return np.log(sums["after_180"] / sums[measure])


def rd_gap(logr: np.ndarray, thr: np.ndarray, centre: int) -> np.ndarray:
    """Log ratio at `centre` minus the value a straight line through its neighbours predicts there. logr: (..., n_thr)."""
    nb = (np.abs(thr - centre) <= NEIGHBOURS) & (thr != centre)
    x = (thr[nb] - centre) / 1000.0
    X = np.column_stack([np.ones_like(x), x])
    coef = np.linalg.lstsq(X, logr[..., nb].T, rcond=None)[0]           # intercept = prediction at the centre
    return logr[..., thr == centre][..., 0] - coef[0]


def gold_upgrade(win: pd.DataFrame, rng) -> tuple[dict, pd.DataFrame]:
    thr = np.sort(win.threshold.unique())
    cust = np.sort(win.customer_id.unique())
    ci_idx = np.searchsorted(cust, win.customer_id.to_numpy())
    ti_idx = np.searchsorted(thr, win.threshold.to_numpy())
    mats = {}
    for col in ["before_180", "before_180_ex_qual", "after_180"]:
        m = np.zeros((len(cust), len(thr)))
        m[ci_idx, ti_idx] = win[col].to_numpy()
        mats[col] = m
    sums = win.groupby("threshold").agg(customers=("customer_id", "size"), before_180=("before_180", "sum"),
                                        before_180_ex_qual=("before_180_ex_qual", "sum"), after_180=("after_180", "sum"))
    # Customer bootstrap: one draw reweights every customer in all thresholds at once (a customer crosses several).
    n = len(cust)
    sums_d = {}
    for start in range(0, B, 1000):                                      # chunks keep memory small
        w = rng.multinomial(n, np.full(n, 1 / n), size=1000).astype(float)
        for col, m in mats.items():
            sums_d.setdefault(col, []).append(w @ m)
    sums_d = {k: np.vstack(v) for k, v in sums_d.items()}

    curve = sums.copy()
    res = {}
    for label, measure in (("all_spend", "before_180"), ("ex_qualifying_order", "before_180_ex_qual")):
        logr = threshold_curve(sums, measure).to_numpy()
        logr_d = np.log(sums_d["after_180"] / sums_d[measure])
        lo, hi = np.quantile(logr_d, [0.025, 0.975], axis=0)
        curve[f"ratio_{label}"] = np.exp(logr)
        curve[f"ratio_{label}_ci_low"], curve[f"ratio_{label}_ci_high"] = np.exp(lo), np.exp(hi)
        centres = [t for t in thr if (thr[(thr != t) & (np.abs(thr - t) <= NEIGHBOURS)]).size == 6]
        gaps = []
        for c in centres:
            g, g_d = float(rd_gap(logr, thr, c)), rd_gap(logr_d, thr, c)
            gaps.append({"threshold": int(c), "is_gold": bool(c == 20000), "effect_pct": pct(g),
                         "ci95_pct": [pct(x) for x in ci(g_d)], "_draws": g_d})
        gold = next(g for g in gaps if g["is_gold"])
        # Placebo calibration: a straight line through a curved ratio curve leaves a gap even where nothing happens. The six
        # placebo centres measure that gap; subtracting their average from the Gold gap removes it (same bootstrap draws).
        others = np.mean([g["_draws"] for g in gaps if not g["is_gold"]], axis=0)
        others_pt = np.mean([np.log(1 + g["effect_pct"] / 100) for g in gaps if not g["is_gold"]])
        cal_pt = np.log(1 + gold["effect_pct"] / 100) - others_pt
        res[label] = {"effect_pct": gold["effect_pct"], "ci95_pct": gold["ci95_pct"],
                      "placebo_calibrated_pct": pct(cal_pt), "placebo_calibrated_ci95_pct": [pct(x) for x in ci(gold["_draws"] - others)],
                      "mean_placebo_gap_pct": pct(others_pt),
                      "naive_before_after_pct": 100 * (float(np.exp(logr[thr == 20000][0])) - 1),
                      "placebo_centres": [{k: v for k, v in g.items() if k != "_draws"} for g in gaps],
                      "_gold_draws": gold["_draws"]}
    res["customers"] = int(n)
    res["true_pct"] = TRUE_EFFECTS["gold_spend_pct"]
    return res, curve.reset_index()


# ---------------------------------------------------------------------------------------------------- tie-outs
def tie_outs(s1: pd.DataFrame, s2: pd.DataFrame, s3: pd.DataFrame) -> list[dict]:
    q11, q16, q17 = (pd.read_csv(ANS / f"{q}.csv") for q in ("q11", "q16", "q17"))
    res = []

    def add(name, expected, got, tol=0.0):
        res.append({"check": name, "expected": float(expected), "got": float(got), "pass": bool(abs(expected - got) <= tol)})

    g = s1[s1.threshold == 20000]
    add("S1 at Rs 20,000: customers = Q11 (the threshold rule finds the same Gold upgrades)", q11.customers.iloc[0], len(g))
    add("S1 at Rs 20,000: average spend before = Q11", q11.avg_spend.iloc[0], round(g.before_180.mean()))
    add("S1 at Rs 20,000: average spend after = Q11", q11.avg_spend.iloc[1], round(g.after_180.mean()))
    add("S1 at Rs 20,000: average before without the qualifying order = Q11", q11.avg_spend.iloc[2], round(g.before_180_ex_qual.mean()))
    for _, r in q16.iterrows():
        sub = s2[(s2.yr == r.yr) & (s2.grp == r.grp)]
        add(f"S2 {r.yr} {r.grp}: units before = Q16", r.units_before, sub[sub.win == "before"].units.sum())
        add(f"S2 {r.yr} {r.grp}: units after = Q16", r.units_after, sub[sub.win == "after"].units.sum())
    allr = q17[q17.price_increase.str.startswith("4")].iloc[0]
    add("S3 events = Q17", allr.events, len(s3))
    add("S3 units before = Q17", allr.units_before, s3.before_units.sum())
    add("S3 units after = Q17", allr.units_after, s3.after_units.sum())
    add("S3 expected units after = Q17 (rounded)", allr.expected_after, round(s3.expected_after.sum()), tol=0.5)
    return res


def public(d):
    """Drop the bootstrap draws (keys starting with _) before writing JSON."""
    if isinstance(d, dict):
        return {k: public(v) for k, v in d.items() if not k.startswith("_")}
    if isinstance(d, list):
        return [public(v) for v in d]
    if isinstance(d, (np.floating, np.integer)):
        return d.item()
    return d


def run(con=None) -> dict:
    con = con or connect()
    s1, s2, s3 = (run_sql(con, n) for n in ("s1_threshold_windows", "s2_gst_did_daily", "s3_price_increase_events"))
    checks = tie_outs(s1, s2, s3)
    rng = np.random.default_rng(SEED)
    gst = gst_cut(s2, rng)
    price, bands = price_increases(s3, rng)
    gold, curve = gold_upgrade(s1, rng)
    return {"checks": checks, "gst_cut": gst, "price_increases": price, "gold_upgrade": gold,
            "_bands": bands, "_curve": curve, "_inputs": {"s1": s1, "s2": s2, "s3": s3}}


def covers(ci95, truth):
    return bool(ci95[0] <= truth <= ci95[1])


def main() -> None:
    r = run()
    OUT.mkdir(parents=True, exist_ok=True)
    for c in r["checks"]:
        print(("PASS " if c["pass"] else "FAIL ") + c["check"], f"(expected {c['expected']:,.0f}, got {c['got']:,.0f})")
    failed = [c for c in r["checks"] if not c["pass"]]
    print(f"{len(r['checks']) - len(failed)}/{len(r['checks'])} tie-outs to the published answers passed\n")
    if failed:
        sys.exit(1)
    g, p, gold = r["gst_cut"], r["price_increases"], r["gold_upgrade"]
    summary = {
        "Q16 GST cut, net of placebo (bootstrap)": (g["net_pct"], g["net_ci95_bootstrap_pct"], g["true_pct"]),
        "Q16 GST cut, net of placebo (weekly regression)": (g["weekly_regression"]["net_pct"], g["weekly_regression"]["ci95_pct"], g["true_pct"]),
        "Q17 units vs expected after a price increase": (p["net_change_pct"], p["net_ci95_pct"], p["true_pct"]),
        "Q11 Gold effect on 180-day spend (all spend)": (gold["all_spend"]["effect_pct"], gold["all_spend"]["ci95_pct"], gold["true_pct"]),
        "Q11 Gold effect on 180-day spend (ex qualifying order)": (gold["ex_qualifying_order"]["effect_pct"],
                                                                   gold["ex_qualifying_order"]["ci95_pct"], gold["true_pct"]),
        "Q11 Gold effect (all spend), placebo-calibrated": (gold["all_spend"]["placebo_calibrated_pct"],
                                                            gold["all_spend"]["placebo_calibrated_ci95_pct"], gold["true_pct"]),
        "Q11 Gold effect (ex qualifying order), placebo-calibrated": (gold["ex_qualifying_order"]["placebo_calibrated_pct"],
                                                                      gold["ex_qualifying_order"]["placebo_calibrated_ci95_pct"], gold["true_pct"]),
    }
    rows = []
    for name, (est, c, truth) in summary.items():
        rows.append({"estimate": name, "point_pct": round(est, 1), "ci95_low_pct": round(c[0], 1), "ci95_high_pct": round(c[1], 1),
                     "true_pct": truth, "covers_truth": covers(c, truth)})
        print(f"{name:58s} {est:+6.1f}%  95% CI [{c[0]:+6.1f}%, {c[1]:+6.1f}%]  true {truth:+.1f}%  "
              + ("covers" if covers(c, truth) else "MISSES"))
    print(f"\nQ17 minimum detectable change (80% power): {p['minimum_detectable_change_pct']:.1f}% "
          f"(elasticity {p['minimum_detectable_elasticity']:.2f})")
    out = public({k: v for k, v in r.items() if not k.startswith("_")})
    out["summary"] = rows
    out["settings"] = {"bootstrap_draws": B, "seed": SEED, "neighbours_rs": NEIGHBOURS}
    (OUT / "stats.json").write_text(json.dumps(out, indent=1))
    pd.DataFrame(rows).to_csv(OUT / "stats_summary.csv", index=False)
    r["_curve"].round(4).to_csv(OUT / "gold_thresholds.csv", index=False)
    r["_bands"].round(4).to_csv(OUT / "price_bands.csv", index=False)


if __name__ == "__main__":
    main()
