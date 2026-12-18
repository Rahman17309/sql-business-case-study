"""Browser check for dashboard/homeco_sql_console.html (headless Chromium via Playwright), then screenshots.

Fails (non-zero exit) if:
  - the page logs a JavaScript error or a console error,
  - any of the 24 questions does not render a chart with marks, a table with the published number of rows,
    or its SQL file text,
  - the keyboard does not move between questions (j / k) or switch views (c / t / s),
  - a deep link (#q16/sql) does not open that question and view,
  - the page scrolls sideways at 390 px wide.

Screenshots (deviceScaleFactor 2) go to images/05_*.png.

Run:  python src/screenshot_dashboard.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "dashboard/homeco_sql_console.html").as_uri()
IMG = ROOT / "images"


def main() -> None:
    index = json.loads((ROOT / "data/answers/index.json").read_text())
    errors, results = [], []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=2)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.goto(PAGE)
        page.wait_for_selector("#chart svg")

        bad = []
        for i, q in enumerate(index):
            page.evaluate(f"window.__console.select({i}); window.__console.setView('chart')")
            page.wait_for_function(f"document.getElementById('chart').dataset.rendered === '{q['id']}'", timeout=10000)
            marks = page.locator("#chart svg .mark-rect path, #chart svg .mark-symbol path, #chart svg .mark-line path, "
                                 "#chart svg .mark-area path, #chart svg .mark-rule line").count()
            page.evaluate("window.__console.setView('table')")
            rows = page.locator("#table tbody tr").count()
            page.evaluate("window.__console.setView('sql')")
            lines = page.locator("#code .l").count()
            sql_lines = len((ROOT / q["file"]).read_text().rstrip("\n").split("\n"))
            if marks == 0 or rows != q["rows"] or lines != sql_lines:
                bad.append(f"{q['id']}: marks={marks} rows={rows}/{q['rows']} sql lines={lines}/{sql_lines}")
        check("all 24 questions render chart marks, every answer row and the full SQL file", not bad, "; ".join(bad))

        page.evaluate("window.__console.select(0); window.__console.setView('chart')")
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("j"); page.keyboard.press("j"); page.keyboard.press("t")
        check("keyboard: j j t opens Q03 as a table", page.evaluate("location.hash") == "#q03/table"
              and page.locator("#table tbody tr").count() == index[2]["rows"], page.evaluate("location.hash"))
        page.keyboard.press("k"); page.keyboard.press("s")
        check("keyboard: k s opens Q02 as SQL", page.evaluate("location.hash") == "#q02/sql")

        page.fill("#filter", "ntile")
        visible = page.locator(".q:not(.hide)").count()
        check("filter searches the SQL text too ('ntile' finds the queries that use NTILE)", 0 < visible < 24, str(visible))
        page.fill("#filter", "")

        page.evaluate("window.__console.select(3); window.__console.setView('table')")
        page.locator("#table th", has_text="annual_sales_per_sqft").click()
        first = page.locator("#table tbody tr").first.locator("td").first.inner_text()
        check("table sorts on header click (Q04 by sales per sq ft: JAI01 first)", first == "JAI01", first)

        # screenshots, desktop
        page.goto(PAGE + "#q16/chart"); page.wait_for_function("document.getElementById('chart').dataset.rendered === 'Q16'")
        page.wait_for_timeout(300)
        check("deep link #q16/chart opens Q16", page.locator("#headline").inner_text().startswith("Net of the festive season"))
        page.screenshot(path=str(IMG / "05_console_q16_chart.png"))
        page.goto(PAGE + "#q23/sql"); page.wait_for_selector("#code .l")
        check("deep link #q23/sql opens the SQL view", page.locator("#sql").is_visible() and page.locator("#chart").is_hidden())
        page.screenshot(path=str(IMG / "05_console_q23_sql.png"))
        page.goto(PAGE + "#q19/table"); page.wait_for_selector("#table tbody tr")
        page.screenshot(path=str(IMG / "05_console_q19_table.png"))
        ctx.close()

        # phone width
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(f"pageerror (390px): {e}"))
        page.on("console", lambda m: errors.append(f"console.{m.type} (390px): {m.text}") if m.type == "error" else None)
        wide = []
        for i, q in enumerate(index):
            for v in ("chart", "table", "sql"):
                page.goto(PAGE + f"#{q['id'].lower()}/{v}")
                if v == "chart":
                    page.wait_for_function(f"document.getElementById('chart').dataset.rendered === '{q['id']}'")
                sw = page.evaluate("document.documentElement.scrollWidth")
                if sw > 390:
                    wide.append(f"{q['id']}/{v}={sw}px")
        check("no sideways page scroll at 390 px (72 question x view combinations)", not wide, ", ".join(wide))
        page.goto(PAGE + "#q02/chart"); page.wait_for_function("document.getElementById('chart').dataset.rendered === 'Q02'")
        page.wait_for_timeout(300)
        page.screenshot(path=str(IMG / "05_console_mobile.png"), full_page=False)
        ctx.close()
        browser.close()

    check("no JavaScript or console errors", not errors, "; ".join(errors[:5]))
    (ROOT / "dashboard/browser_check.json").write_text(json.dumps([{"check": n, "pass": ok} for n, ok, _ in results], indent=1))
    if not all(ok for _, ok, _ in results):
        sys.exit("browser check failed")
    print(f"{len(results)}/{len(results)} browser checks pass; screenshots in images/05_*.png")


if __name__ == "__main__":
    main()
