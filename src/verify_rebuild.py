"""Check that a rebuild reproduces the committed results.

    bash run_all.sh && python src/verify_rebuild.py

Compares every committed data file under data/ (cleaned tables, warehouse, the 24 answers,
validation, statistics and impact outputs) and every executed notebook in the working tree with
the version committed at HEAD. data/raw is not committed: src/generate_data.py rebuilds it from
seed 2026, so a match downstream is also a check on the generator.

  * CSV and Parquet: same columns, same rows in the same order, text identical, numbers equal to
    12 significant digits (a library upgrade can move the last binary digit of a float), and never
    more than half a paisa apart whatever the scale;
  * JSON: same keys and values under the same numeric rule;
  * notebooks: every printed / displayed text output identical, and no cell raised an error.

Query timings are measurements of this machine, not results, so they are left out: columns named
ms / ms_median, JSON keys of the same names, and "<n> ms" in printed text. Charts, the dashboard
HTML and notebook metadata are presentation and are not compared byte by byte.

Exits non-zero if anything differs, so it can gate a CI job.
"""
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import nbformat
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ATOL = 1e-9          # absolute, for values near zero
RTOL = 1e-12         # relative, for large rupee totals
HARD_LIMIT = 0.005   # half a paisa: never accepted, whatever the scale
TIMING = {"ms", "ms_median", "seconds", "elapsed_s"}
MS_TEXT = re.compile(r"[ \t]*\d[\d,.]*\s?ms\b")   # with its padding: a 3-digit time is printed one space narrower than a 2-digit one


def committed(path: str) -> bytes | None:
    try:
        return subprocess.check_output(["git", "show", f"HEAD:{path}"], cwd=ROOT, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        return None


def read(raw: bytes | Path, suffix: str) -> pd.DataFrame:
    src = io.BytesIO(raw) if isinstance(raw, bytes) else raw
    df = pd.read_parquet(src) if suffix == ".parquet" else pd.read_csv(src, keep_default_na=False, dtype=str)
    return df.drop(columns=[c for c in df.columns if c in TIMING])


def close(x: np.ndarray, y: np.ndarray) -> tuple[bool, float]:
    both = ~(np.isnan(x) | np.isnan(y))
    if not (np.isnan(x) == np.isnan(y)).all():
        return False, float("nan")
    diff = float(np.max(np.abs(x[both] - y[both]))) if both.any() else 0.0
    return bool(np.allclose(x, y, rtol=RTOL, atol=ATOL, equal_nan=True)) and diff <= HARD_LIMIT, diff


def compare_table(path: Path, rel: str, old_raw: bytes) -> tuple[str, str]:
    if path.suffix == ".csv" and old_raw == path.read_bytes():
        return "same", "byte-identical"
    old, new = read(old_raw, path.suffix), read(path, path.suffix)
    if list(old.columns) != list(new.columns) or len(old) != len(new):
        return "DIFF", f"shape {old.shape} -> {new.shape}"
    max_diff = 0.0
    for col in old.columns:
        a, b = old[col], new[col]
        if not (a.isna().to_numpy() == b.isna().to_numpy()).all():
            return "DIFF", f"missing values differ in column {col!r}"
        if a.dtype.kind in "biufM" and b.dtype.kind in "biufM" and a.dtype.kind != "M":
            ok, d = close(a.to_numpy(float, na_value=np.nan), b.to_numpy(float, na_value=np.nan))
            if not ok:
                return "DIFF", f"numbers differ in column {col!r} by up to {d:.3g}"
            max_diff = max(max_diff, d)
            continue
        an, bn = pd.to_numeric(a, errors="coerce"), pd.to_numeric(b, errors="coerce")
        numeric = an.notna() & bn.notna()
        text = ~numeric & a.notna()
        if not (a[text].astype(str).to_numpy() == b[text].astype(str).to_numpy()).all():
            return "DIFF", f"text differs in column {col!r}"
        if numeric.any():
            ok, d = close(an[numeric].to_numpy(float), bn[numeric].to_numpy(float))
            if not ok:
                return "DIFF", f"numbers differ in column {col!r} by up to {d:.3g}"
            max_diff = max(max_diff, d)
    return "same", f"content equal (max float diff {max_diff:.1e})"


def json_diff(a, b, where: str = "$") -> str | None:
    if isinstance(a, dict) and isinstance(b, dict):
        ka, kb = set(a) - TIMING, set(b) - TIMING
        if ka != kb:
            return f"keys differ at {where}: {sorted(ka ^ kb)[:5]}"
        for k in sorted(ka):
            d = json_diff(a[k], b[k], f"{where}.{k}")
            if d:
                return d
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"length differs at {where}: {len(a)} -> {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = json_diff(x, y, f"{where}[{i}]")
            if d:
                return d
        return None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        ok, d = close(np.array([a], float), np.array([b], float))
        return None if ok else f"{where}: {a} -> {b}"
    return None if a == b else f"{where}: {str(a)[:40]!r} -> {str(b)[:40]!r}"


def compare_json(path: Path, rel: str, old_raw: bytes) -> tuple[str, str]:
    if old_raw == path.read_bytes():
        return "same", "byte-identical"
    d = json_diff(json.loads(old_raw), json.loads(path.read_text()))
    return ("DIFF", d) if d else ("same", "content equal (timings ignored)")


def notebook_texts(nb) -> list[str]:
    """One entry per code cell: printed text then displayed results, with timings masked.

    Consecutive print() calls are joined, because Jupyter can split the same printed text into a
    different number of stream chunks depending on timing."""
    out = []
    for cell in nb.cells:
        if cell.cell_type != "code":
            continue
        parts: list[str] = []
        for o in cell.get("outputs", []):
            if o.output_type == "stream":
                if parts and parts[-1].startswith("STREAM "):
                    parts[-1] += o.text
                else:
                    parts.append("STREAM " + o.text)
            elif o.output_type == "error":
                parts.append(f"\x00ERROR {o.ename}")
            elif "text/plain" in o.get("data", {}):
                parts.append(o["data"]["text/plain"])
        out.append(MS_TEXT.sub(" <t> ms", "\n".join(parts)))
    return out


def compare_notebook(path: Path, rel: str, old_raw: bytes) -> tuple[str, str]:
    new = notebook_texts(nbformat.read(path, as_version=4))
    if any("\x00ERROR " in t for t in new):
        return "DIFF", "a cell raised an error"
    old = notebook_texts(nbformat.reads(old_raw.decode(), as_version=4))
    if old == new:
        return "same", f"{len(new)} text outputs identical"
    changed = [i for i, (a, b) in enumerate(zip(old, new)) if a != b]
    return "DIFF", f"{len(changed) + abs(len(old) - len(new))} of {max(len(old), len(new))} code cells differ (first: cell {changed[:1]})"


def main() -> int:
    tracked = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "HEAD", "data", "notebooks"],
                                      cwd=ROOT, text=True).split()
    files = [ROOT / f for f in tracked if Path(f).suffix in {".csv", ".parquet", ".json", ".ipynb"}]
    results = []
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        if not p.exists():
            results.append((rel, "DIFF", "committed but not rebuilt"))
            continue
        old_raw = committed(rel)
        fn = {".ipynb": compare_notebook, ".json": compare_json}.get(p.suffix, compare_table)
        results.append((rel, *fn(p, rel, old_raw)))
    width = max(len(r[0]) for r in results)
    for rel, status, detail in results:
        print(f"{status:>4}  {rel:<{width}}  {detail}")
    bad = [r for r in results if r[1] == "DIFF"]
    kinds = {k: sum(r[0].endswith(k) for r in results) for k in (".parquet", ".csv", ".json", ".ipynb")}
    print(f"\n{len(results) - len(bad)}/{len(results)} files reproduce ("
          + ", ".join(f"{n} {k[1:]}" for k, n in kinds.items()) + ")")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
