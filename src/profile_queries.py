"""Query plans for the 24 answers: which operators DuckDB chose, how many rows flow through them, and what one rewrite buys.

For every SQL file in sql/ and sql/stats/ this script runs the query with DuckDB's JSON profiler on, walks the plan tree and
records: wall time (median of 5 runs, one thread), the join operators used, the largest intermediate result, and whether any
join fell back to a nested loop (a missing or non-equi join condition that DuckDB could not turn into a hash, merge or IE join).

Then it tests one optimisation on Q23 (receivables at each month-end). Q23 range-joins every order to every later month-end;
sql/stats/q23_outstanding_running_sum.sql computes the same balance as a running sum of signed events. Both are also run on a
daily spine (730 days instead of 24 month-ends), which is what a dashboard with a daily receivable line would need. The script
requires the same outputs (open-order counts exact, rupees within Re 1 of float rounding) before it reports any timing.

Run:  python src/profile_queries.py     -> data/validation/query_profile.csv, q23_rewrite.csv
"""
from __future__ import annotations

import json
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_queries import connect  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/validation"
RUNS = 5


def walk(node: dict, acc: list) -> None:
    acc.append({"op": node["name"].strip(), "rows": int(node.get("intermediate_rows", 0) or 0),
                "seconds": float(node.get("timing", 0) or 0)})
    for c in node.get("children", []):
        walk(c, acc)


def profile(con, sql: str, prof_path: Path) -> dict:
    con.execute("PRAGMA enable_profiling = 'json'")
    con.execute(f"PRAGMA profiling_output = '{prof_path.as_posix()}'")
    con.sql(sql).fetchall()
    con.execute("PRAGMA disable_profiling")
    plan = json.loads(prof_path.read_text())
    ops: list = []
    for c in plan["operator"]:
        walk(c, ops)
    times = []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        con.sql(sql).fetchall()
        times.append(time.perf_counter() - t0)
    joins = Counter(o["op"] for o in ops if "JOIN" in o["op"])
    biggest = max(ops, key=lambda o: o["rows"])
    return {"ms_median": round(1000 * statistics.median(times), 1),
            "operators": len(ops),
            "joins": "; ".join(f"{k} x{v}" for k, v in sorted(joins.items())) or "none",
            "nested_loop_joins": sum(v for k, v in joins.items() if "NESTED_LOOP" in k or "BLOCKWISE_NL" in k or k == "CROSS_PRODUCT"),
            "max_intermediate_rows": biggest["rows"], "max_rows_operator": biggest["op"],
            "rows_through_plan": sum(o["rows"] for o in ops)}


def q23_variants() -> dict[str, str]:
    """Q23 outstanding part, range-join form (from sql/q23) and running-sum form, on month-end and daily spines."""
    q23 = (ROOT / "sql/q23_order_to_cash.sql").read_text()
    head = q23[q23.index("WITH months AS"):q23.index("SELECT strftime(m.month_start")]
    head = head.replace("""booked AS (
    SELECT d.month_start, sum(o.order_total) AS booked
    FROM fact_orders o JOIN dim_date d USING (date_key) WHERE NOT o.is_cancelled GROUP BY 1),
cash AS (
    SELECT d.month_start,
           sum(p.amount) FILTER (WHERE p.status = 'SUCCESS') AS cash_captured,
           sum(p.amount) FILTER (WHERE p.status = 'REFUNDED') AS refunds_paid
    FROM fact_payments p JOIN dim_date d ON d.date = CAST(p.paid_at AS DATE) GROUP BY 1),
""", "")
    range_month = head + """SELECT strftime(m.month_start, '%Y-%m-%d') AS period,
       round(coalesce(o.outstanding_cod, 0)) AS cod, round(coalesce(o.outstanding_marketplace, 0)) AS mkt,
       round(coalesce(o.outstanding_other, 0)) AS other, coalesce(o.open_orders, 0) AS open_orders
FROM months m LEFT JOIN outstanding o USING (month_start) ORDER BY m.month_start"""
    rs = (ROOT / "sql/stats/q23_outstanding_running_sum.sql").read_text()
    rs = rs[rs.index("WITH months AS"):]
    running_month = rs.replace("SELECT strftime(month_start, '%b %Y') AS month,", "SELECT strftime(month_start, '%Y-%m-%d') AS period,") \
                      .replace("AS outstanding_cod", "AS cod").replace("AS outstanding_marketplace", "AS mkt") \
                      .replace("AS outstanding_other", "AS other")
    daily_spine = "SELECT DISTINCT date AS month_start, date AS month_end FROM dim_date"
    month_spine = "SELECT DISTINCT month_start, last_day(month_start) AS month_end FROM dim_date"
    assert month_spine in range_month and month_spine in running_month
    range_day = range_month.replace(month_spine, daily_spine)
    running_day = running_month.replace(month_spine, daily_spine) \
                               .replace("date_trunc('month', o.order_date)", "o.order_date") \
                               .replace("date_trunc('month', CAST(f.first_capture AS DATE))", "CAST(f.first_capture AS DATE)")
    return {"month-end, range join (Q23)": range_month, "month-end, running sum": running_month,
            "daily, range join": range_day, "daily, running sum": running_day}


def main() -> None:
    con = connect()
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        prof = Path(tmp) / "profile.json"
        for path in sorted((ROOT / "sql").glob("q*.sql")) + sorted((ROOT / "sql/stats").glob("s*.sql")):
            r = profile(con, path.read_text(), prof)
            r = {"query": path.stem, "file": path.relative_to(ROOT).as_posix(), **r}
            rows.append(r)
            print(f"{r['query'][:30]:30s} {r['ms_median']:7.1f} ms  max {r['max_intermediate_rows']:>10,} rows  {r['joins']}")
        prof_df = pd.DataFrame(rows)
        prof_df.to_csv(OUT / "query_profile.csv", index=False)
        nl = int(prof_df.nested_loop_joins.sum())
        print(f"\nnested-loop joins across {len(prof_df)} queries: {nl}")

        variants = q23_variants()
        results = {k: con.sql(v).df() for k, v in variants.items()}
        for grain in ("month-end", "daily"):
            a, b = results[f"{grain}, range join" + (" (Q23)" if grain == "month-end" else "")], results[f"{grain}, running sum"]
            a = a.set_index("period")
            b = b.set_index("period").reindex(a.index)
            d = (a.fillna(0) - b.fillna(0)).abs()
            # Rupee columns may differ by Re 1: a running total of ~250k signed float amounts can land a paisa away from a
            # direct sum, and rounding to whole rupees turns that into Re 1 on a few days. Order counts must match exactly.
            same = bool(d.open_orders.max() == 0 and d[["cod", "mkt", "other"]].to_numpy().max() <= 1)
            off = int((d[["cod", "mkt", "other"]] > 0).any(axis=1).sum())
            print(f"{grain}: running sum matches range join over {len(a)} periods: {same} "
                  f"(open orders exact; {off} periods differ by Re 1 from float rounding)")
            if not same:
                sys.exit(1)
        rw = []
        for k, v in variants.items():
            r = profile(con, v, prof)
            rw.append({"variant": k, "periods": len(results[k]), **{x: r[x] for x in
                       ("ms_median", "max_intermediate_rows", "max_rows_operator", "rows_through_plan", "joins")}})
        rw = pd.DataFrame(rw)
        rw.to_csv(OUT / "q23_rewrite.csv", index=False)
        print(rw.to_string(index=False))


if __name__ == "__main__":
    main()
