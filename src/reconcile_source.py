"""Reconcile headline answers back to the raw source extracts with an independent implementation (pandas, not SQL).

The warehouse tests tie facts to the clean tables, and run_queries.py ties answers to the facts. Both run inside the same
DuckDB pipeline, so a wrong rule in clean.py would pass all of them. This script closes the loop from the other end: it
reads the raw CSV extracts with pandas, applies the documented business rules in its own code (no import from clean.py,
no SQL), and requires the same numbers the answers publish.

Rules re-implemented here (from docs/data_dictionary.md, not from the cleaning code):
  orders    drop exact duplicate rows; keep the latest version per order_id (updated_at, then final status over SHIPPED
            over PLACED); drop test orders (store not in the store master, or a customer with an @homeco-test.in email);
            parse order_ts by its format (epoch ms = UTC; marketplace text = UTC; ISO with +05:30, other text and
            DD-MM-YYYY = IST); financial year runs April to March. Emails are trimmed and lower-cased before the test.
  payments  drop duplicate gateway callbacks (same gateway_ref: keep the earliest); drop payments for test orders.

Run:  python src/reconcile_source.py      -> data/validation/source_reconciliation.csv (exits 1 on any difference)
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW, WH, ANS, OUT = ROOT / "data/raw", ROOT / "data/warehouse", ROOT / "data/answers", ROOT / "data/validation"


def raw(name: str) -> pd.DataFrame:
    return pd.read_csv(RAW / f"{name}.csv", dtype=str, keep_default_na=False, na_values=[""])


def parse_order_ts(ts: pd.Series, store: pd.Series) -> pd.Series:
    """One rule per format, everything to IST (naive)."""
    out = pd.Series(pd.NaT, index=ts.index, dtype="datetime64[ns]")
    epoch = ts.str.fullmatch(r"\d{13}")
    out[epoch] = pd.to_datetime(ts[epoch].astype("int64"), unit="ms") + pd.Timedelta(minutes=330)
    iso = ts.str.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+05:30")
    out[iso] = pd.to_datetime(ts[iso].str[:19], format="%Y-%m-%dT%H:%M:%S")
    dmy = ts.str.fullmatch(r"\d{2}-\d{2}-\d{4} \d{2}:\d{2}")
    out[dmy] = pd.to_datetime(ts[dmy], format="%d-%m-%Y %H:%M")
    text = ts.str.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
    out[text] = pd.to_datetime(ts[text], format="%Y-%m-%d %H:%M:%S")
    utc_text = text & (store == "MKT")
    out[utc_text] += pd.Timedelta(minutes=330)
    unparsed = int(out.isna().sum())
    if unparsed:
        raise ValueError(f"{unparsed} order timestamps in no known format")
    return out


def fy(ts: pd.Series) -> pd.Series:
    return "FY" + (ts.dt.year + (ts.dt.month >= 4)).astype(str).str[-2:]


def source_orders() -> tuple[pd.DataFrame, dict]:
    o = raw("orders")
    steps = {"raw rows": len(o)}
    o = o.drop_duplicates()
    steps["after exact duplicates"] = len(o)
    o["_rank"] = o.status.map({"PLACED": 3, "SHIPPED": 2}).fillna(1)
    o["_upd"] = pd.to_datetime(o.updated_at)
    o = o.sort_values(["order_id", "_upd", "_rank"], ascending=[True, False, True]).drop_duplicates("order_id")
    steps["after latest version"] = len(o)
    stores = set(raw("stores").store_id)
    cust = raw("customers")
    email = cust.email.str.strip().str.lower()        # first run missed "  Qa4@Homeco-Test.In ": 3 QA orders counted as sales
    test_cust = set(cust.loc[email.str.endswith("@homeco-test.in", na=False), "customer_id"])
    test = ~o.store_id.isin(stores) | o.customer_id.isin(test_cust)
    steps["test orders removed"] = int(test.sum())
    o = o[~test].copy()
    o["ts"] = parse_order_ts(o.order_ts, o.store_id)
    o["fy"] = fy(o.ts)
    o["order_total"] = o.order_total.astype(float)
    o["cancelled"] = o.status.isin(["CANCELLED", "VOIDED"])
    return o, steps


def source_payments(test_order_ids: set) -> tuple[pd.DataFrame, dict]:
    p = raw("payments")
    steps = {"raw rows": len(p)}
    p["paid_at"] = pd.to_datetime(p.paid_at)
    p = p.sort_values(["paid_at", "payment_id"])
    dup = p.gateway_ref.notna() & p.duplicated("gateway_ref", keep="first")
    steps["duplicate callbacks removed"] = int(dup.sum())
    p = p[~dup]
    t = p.order_id.isin(test_order_ids)
    steps["test-order payments removed"] = int(t.sum())
    p = p[~t].copy()
    p["amount"] = p.amount.astype(float)
    return p, steps


def main() -> None:
    o, o_steps = source_orders()
    all_ids = set(raw("orders").order_id)
    p, p_steps = source_payments(all_ids - set(o.order_id))
    con = duckdb.connect()
    wh = lambda s: con.execute(s.replace("{WH}", WH.as_posix())).fetchall()
    q01, q22, q23 = (pd.read_csv(ANS / f"{q}.csv") for q in ("q01", "q22", "q23"))
    in_period = p.paid_at.dt.date <= pd.Timestamp("2026-03-31").date()

    rows = []

    def add(metric, source, warehouse, answer=None, answer_file="", tol=0.0):
        vals = [warehouse] + ([answer] if answer is not None else [])
        ok = all(abs(float(source) - float(v)) <= tol for v in vals)
        rows.append({"metric": metric, "source_pandas": round(float(source), 2), "warehouse": round(float(warehouse), 2),
                     "answer": None if answer is None else round(float(answer), 2), "answer_file": answer_file,
                     "difference": round(float(source) - float(warehouse), 2), "pass": ok})

    add("Orders (all statuses)", len(o), wh("SELECT count(*) FROM '{WH}/fact_orders.parquet'")[0][0])
    for f in ("FY25", "FY26"):
        n = int((~o.cancelled & (o.fy == f)).sum())
        w = wh(f"SELECT count(*) FROM '{{WH}}/fact_orders.parquet' o JOIN '{{WH}}/dim_date.parquet' d USING (date_key) "
               f"WHERE NOT is_cancelled AND d.fy = '{f}'")[0][0]
        add(f"Orders not cancelled, {f}", n, w, q01.loc[q01.fy == f, "orders"].sum(), "q01.csv")
    add("Cancelled orders (CANCELLED + VOIDED)", int(o.cancelled.sum()),
        wh("SELECT count(*) FROM '{WH}/fact_orders.parquet' WHERE is_cancelled")[0][0], q22.cancelled.sum(), "q22.csv")
    add("RTO orders", int((o.status == "RTO").sum()), wh("SELECT count(*) FROM '{WH}/fact_orders.parquet' WHERE is_rto")[0][0])
    for f in ("FY25", "FY26"):
        add(f"Order value incl. GST and shipping (not cancelled), {f}", o.loc[~o.cancelled & (o.fy == f), "order_total"].sum(),
            wh(f"SELECT sum(order_total) FROM '{{WH}}/fact_orders.parquet' o JOIN '{{WH}}/dim_date.parquet' d USING (date_key) "
               f"WHERE NOT is_cancelled AND d.fy = '{f}'")[0][0], tol=0.5)
    add("Booked order value, Apr 2024 - Mar 2026", o.loc[~o.cancelled, "order_total"].sum(),
        wh("SELECT sum(order_total) FROM '{WH}/fact_orders.parquet' WHERE NOT is_cancelled")[0][0], q23.booked.sum(), "q23.csv",
        tol=len(q23))
    add("Payment rows", len(p), wh("SELECT count(*) FROM '{WH}/fact_payments.parquet'")[0][0])
    add("Cash captured to 31 Mar 2026", p.loc[(p.status == "SUCCESS") & in_period, "amount"].sum(),
        wh("SELECT sum(amount) FROM '{WH}/fact_payments.parquet' WHERE status = 'SUCCESS' AND CAST(paid_at AS DATE) <= DATE '2026-03-31'")[0][0],
        q23.cash_captured.sum(), "q23.csv", tol=len(q23))
    add("Refunds paid to 31 Mar 2026", p.loc[(p.status == "REFUNDED") & in_period, "amount"].sum(),
        wh("SELECT sum(amount) FROM '{WH}/fact_payments.parquet' WHERE status = 'REFUNDED' AND CAST(paid_at AS DATE) <= DATE '2026-03-31'")[0][0],
        q23.refunds_paid.sum(), "q23.csv", tol=len(q23))
    add("Cash collected after 31 Mar 2026 (= receivable at 31 Mar)", p.loc[(p.status == "SUCCESS") & ~in_period, "amount"].sum(),
        wh("SELECT sum(amount) FROM '{WH}/fact_payments.parquet' WHERE status = 'SUCCESS' AND CAST(paid_at AS DATE) > DATE '2026-03-31'")[0][0],
        q23.iloc[-1][["outstanding_cod", "outstanding_marketplace", "outstanding_other"]].sum(), "q23.csv", tol=3)

    res = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    res.to_csv(OUT / "source_reconciliation.csv", index=False)
    steps = pd.DataFrame([{"table": "orders", "step": k, "rows": v} for k, v in o_steps.items()]
                         + [{"table": "payments", "step": k, "rows": v} for k, v in p_steps.items()])
    steps.to_csv(OUT / "source_steps.csv", index=False)
    print(steps.to_string(index=False), "\n")
    for r in rows:
        print(("PASS " if r["pass"] else "FAIL ") + r["metric"],
              f"source {r['source_pandas']:,.2f} | warehouse {r['warehouse']:,.2f}"
              + ("" if r["answer"] is None else f" | {r['answer_file']} {r['answer']:,.2f}"))
    failed = int((~res["pass"]).sum())
    print(f"\n{len(res) - failed}/{len(res)} source reconciliations passed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
