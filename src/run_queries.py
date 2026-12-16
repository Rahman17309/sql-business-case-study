"""Run the 24 business questions (sql/qNN_*.sql) against the warehouse, save each answer and tie the answers out.

Each query is a standalone DuckDB SQL file with a header that states its grain, techniques and tie-out. This script
registers the warehouse Parquet files as views, runs every file, writes the result to data/answers/qNN.csv and then
runs the tie-out checks below. It stops with a non-zero exit code if any check fails, so a wrong answer never ships.

Run:  python src/run_queries.py            (all questions)
      python src/run_queries.py q05        (one question, printed)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
WH, SQL_DIR, OUT = ROOT / "data/warehouse", ROOT / "sql", ROOT / "data/answers"


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET threads = 1")             # deterministic float sums, identical output on every run
    for f in sorted(WH.glob("*.parquet")):
        con.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_parquet('{f.as_posix()}')")
    for t in ["campaigns", "tax_rates", "price_history"]:
        con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{(ROOT / 'data/clean' / t).as_posix()}.parquet')")
    return con


def header(path: Path) -> dict:
    """Title, grain and techniques from the comment block at the top of a query file."""
    lines = [l[3:].rstrip() for l in path.read_text().splitlines() if l.startswith("--")]
    title = lines[0].split("·", 1)[1].strip()
    meta, key = {"id": path.stem[:3].upper(), "file": f"sql/{path.name}", "title": title}, None
    for l in lines[1:]:
        if ":" in l.split(" ")[0] or l.split(":")[0] in ("Grain", "Techniques", "Tie-out", "Baseline", "Measures"):
            key, val = l.split(":", 1)
            meta[key.strip().lower()] = val.strip()
        elif key:
            meta[key.strip().lower()] += " " + l.strip()
    return meta


def run_all(con) -> dict[str, pd.DataFrame]:
    OUT.mkdir(parents=True, exist_ok=True)
    answers, index = {}, []
    for path in sorted(SQL_DIR.glob("q*.sql")):
        t0 = time.perf_counter()
        df = con.sql(path.read_text()).df()
        ms = (time.perf_counter() - t0) * 1000
        qid = path.stem[:3]
        answers[qid] = df
        df.to_csv(OUT / f"{qid}.csv", index=False)
        meta = header(path)
        meta.update(rows=len(df), columns=list(df.columns))
        index.append(meta)
        print(f"{qid}  {len(df):>4} rows  {ms:7.0f} ms  {meta['title']}")
    (OUT / "index.json").write_text(json.dumps(index, indent=1))
    return answers


def checks(con, a: dict[str, pd.DataFrame]) -> list[dict]:
    """Every answer that can be tied to an independent total is tied to it. Tolerance: Rs 1 on rounded sums."""
    one = lambda s: con.execute(s).fetchall()[0][0]
    total_realised = one("SELECT sum(realised_ex_gst) FROM fact_sales")
    fy = con.execute("SELECT d.fy, sum(realised_ex_gst) FROM fact_sales s JOIN dim_date d USING (date_key) GROUP BY 1").fetchall()
    fy = dict(fy)
    res = []

    def add(name, expected, got, tol=1.0):
        ok = abs(float(expected) - float(got)) <= tol
        res.append({"check": name, "expected": round(float(expected), 2), "got": round(float(got), 2), "pass": bool(ok)})

    n_rows = len(a["q01"])
    add("Q01 realised sales = fact_sales total", total_realised, a["q01"].realised_ex_gst.sum(), tol=n_rows)
    add("Q01 orders = non-cancelled orders", one("SELECT count(*) FROM fact_orders WHERE NOT is_cancelled"), a["q01"].orders.sum(), 0)
    add("Q02 channel shares add to 100% in every quarter", 0,
        (a["q02"].groupby("fiscal_quarter").share_pct.sum() - 100).abs().max(), tol=0.05)
    add("Q02 realised sales = Q01", a["q01"].realised_ex_gst.sum(), a["q02"].realised_ex_gst.sum(), tol=60)
    tot = a["q03"].set_index("store_group").loc["5 Total"]
    add("Q03 FY25 total = fact_sales FY25", fy["FY25"], tot.fy25_realised)
    add("Q03 FY26 total = fact_sales FY26", fy["FY26"], tot.fy26_realised)
    add("Q03 store groups add to the total (FY26)", tot.fy26_realised,
        a["q03"][a["q03"].store_group != "5 Total"].fy26_realised.sum(), tol=4)
    add("Q04 store sales = FY26 store sales in fact_sales",
        one("SELECT sum(realised_ex_gst) FROM fact_sales s JOIN dim_date d USING (date_key) WHERE d.fy = 'FY26' AND s.channel = 'Store'"),
        a["q04"].fy26_realised.sum(), tol=len(a["q04"]))
    add("Q05 category margins = total realised margin", one("SELECT sum(realised_margin_ex_gst) FROM fact_sales"),
        a["q05"].category_margin.sum(), tol=len(a["q05"]))
    if "q09" in a:
        add("Q09 deciles add to customer sales",
            one("SELECT sum(realised_ex_gst) FROM fact_sales WHERE customer_sk > 0"), a["q09"].realised_ex_gst.sum(), tol=10)
        add("Q09 decile shares add to 100% (each rounded to 0.1)", 100, a["q09"].share_pct.sum(), tol=0.5)
    if "q12" in a:
        add("Q12 moved sales: sales by order-time city = sales by current city", a["q12"].sales_order_time_city.sum(),
            a["q12"].sales_current_city.sum(), tol=len(a["q12"]))
    if "q18" in a:
        add("Q18 refunds = fact_returns refunds (incl. GST)", one("SELECT sum(refund_amount) FROM fact_returns"),
            a["q18"].refunds_rs.sum(), tol=len(a["q18"]))
    if "q23" in a:
        in_period = "CAST(paid_at AS DATE) <= DATE '2026-03-31'"
        add("Q23 cash captured = successful payments to 31 Mar 2026",
            one(f"SELECT sum(amount) FROM fact_payments WHERE status = 'SUCCESS' AND {in_period}"), a["q23"].cash_captured.sum(), tol=len(a["q23"]))
        add("Q23 refunds paid = refund payments to 31 Mar 2026",
            one(f"SELECT sum(amount) FROM fact_payments WHERE status = 'REFUNDED' AND {in_period}"), a["q23"].refunds_paid.sum(), tol=len(a["q23"]))
        last = a["q23"].iloc[-1]
        add("Q23 outstanding at 31 Mar 2026 = cash captured after it (COD and marketplace collected in April)",
            one("SELECT sum(amount) FROM fact_payments WHERE status = 'SUCCESS' AND CAST(paid_at AS DATE) > DATE '2026-03-31'"),
            last.outstanding_cod + last.outstanding_marketplace + last.outstanding_other, tol=3)
    if "q22" in a:
        add("Q22 cancelled orders = fact_orders cancelled", one("SELECT count(*) FROM fact_orders WHERE is_cancelled"),
            a["q22"].cancelled.sum(), 0)
    return res


def main(filt: str = "") -> None:
    con = connect()
    if filt:
        path = next(SQL_DIR.glob(f"{filt}*.sql"))
        print(con.sql(path.read_text()).df().to_string())
        return
    answers = run_all(con)
    res = checks(con, answers)
    (OUT / "checks.json").write_text(json.dumps(res, indent=1))
    for r in res:
        print(("PASS " if r["pass"] else "FAIL ") + r["check"], f"(expected {r['expected']:,}, got {r['got']:,})")
    failed = [r for r in res if not r["pass"]]
    print(f"\n{len(res) - len(failed)}/{len(res)} tie-out checks passed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
