"""Generate the source-system extracts of HomeCo, a fictional Indian home-and-kitchen retailer.

HomeCo sells through 23 stores in 12 cities, its own website and app, and a marketplace. The
operational systems (POS, e-commerce, marketplace feed, payment gateway, courier feed, CRM) are
exported as CSV files, the way a new analytics team would receive them before a warehouse exists:

  data/raw/customers.csv          CRM customer master (current values only), extracted 30 Mar 2026 00:00 IST
  data/raw/customer_changes.csv   CRM change log: city moves and loyalty-tier upgrades
  data/raw/products.csv           product master (one row per SKU version loaded)
  data/raw/price_history.csv      effective-dated shelf prices (GST-inclusive)
  data/raw/stores.csv             store master, including the three online "stores"
  data/raw/campaigns.csv          coupon codes and their rules
  data/raw/tax_rates.csv          GST rate by category, effective-dated (finance reference table)
  data/raw/orders.csv             order headers, change-data-capture (CDC) export: one row per version
  data/raw/order_items.csv        order lines
  data/raw/payments.csv           payment-gateway / POS tender attempts, captures and refunds
  data/raw/shipments.csv          courier feed for online orders
  data/raw/returns.csv            returns and refunds per line

Period: 1 Apr 2024 - 31 Mar 2026 (Indian financial years FY25 and FY26).

Known data problems are injected at documented rates (see README "Data generation assumptions") and
written to data/truth/ so the cleaning pipeline can be scored. src/clean.py never reads data/truth/.

Run:  python src/generate_data.py      (deterministic, seed 2026)
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = int(os.environ.get("SEED", 2026))
ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("DATA_DIR", ROOT / "data"))
RAW, TRUTH = DATA / "raw", DATA / "truth"

START, END = date(2024, 4, 1), date(2026, 3, 31)
CRM_EXTRACT = datetime(2026, 3, 30, 0, 0)            # customers created after this are missing from customers.csv
GST_CUT = date(2025, 9, 22)                          # effective-dated tax change (modelled on India's 2025 GST rate cuts)
POS_UPGRADE = date(2025, 6, 1)                       # West-region POS exported DD-MM-YYYY before this date
MKT_BUG = (date(2025, 1, 1), date(2025, 3, 31))      # marketplace feed sent ex-GST unit prices in this window
DIWALI = [date(2024, 10, 31), date(2025, 10, 20)]
N_CUSTOMERS = 46_000

# ----------------------------------------------------------------------------------------------
# Reference data
# ----------------------------------------------------------------------------------------------
# store_id, name, city, state, region, format, sqft, open_date, close_date
STORES = [
    ("HYD01", "Banjara Hills", "Hyderabad", "Telangana", "South", "Flagship", 9000, "2019-11-01", None),
    ("HYD02", "Kukatpally", "Hyderabad", "Telangana", "South", "Standard", 5000, "2021-03-01", None),
    ("HYD03", "Gachibowli", "Hyderabad", "Telangana", "South", "Standard", 5200, "2025-10-01", None),
    ("BLR01", "Indiranagar", "Bengaluru", "Karnataka", "South", "Flagship", 8500, "2019-06-01", None),
    ("BLR02", "Jayanagar", "Bengaluru", "Karnataka", "South", "Standard", 4800, "2020-09-01", None),
    ("BLR03", "Whitefield", "Bengaluru", "Karnataka", "South", "Express", 2200, "2022-08-01", None),
    ("CHE01", "T Nagar", "Chennai", "Tamil Nadu", "South", "Standard", 5500, "2020-01-15", None),
    ("CHE02", "Velachery", "Chennai", "Tamil Nadu", "South", "Express", 2000, "2023-02-01", None),
    ("KOC01", "Edappally", "Kochi", "Kerala", "South", "Standard", 4500, "2025-01-15", None),
    ("MUM01", "Bandra West", "Mumbai", "Maharashtra", "West", "Flagship", 7800, "2019-04-01", None),
    ("MUM02", "Powai", "Mumbai", "Maharashtra", "West", "Standard", 4600, "2021-07-01", None),
    ("MUM03", "Thane", "Mumbai", "Maharashtra", "West", "Express", 2100, "2023-05-01", None),
    ("PUN01", "Koregaon Park", "Pune", "Maharashtra", "West", "Standard", 5000, "2020-11-01", None),
    ("PUN02", "Baner", "Pune", "Maharashtra", "West", "Express", 1900, "2022-12-01", None),
    ("AMD01", "SG Highway", "Ahmedabad", "Gujarat", "West", "Standard", 5200, "2021-10-01", None),
    ("DEL01", "Connaught Place", "Delhi", "Delhi", "North", "Flagship", 8200, "2019-08-01", None),
    ("DEL02", "Rajouri Garden", "Delhi", "Delhi", "North", "Standard", 4700, "2020-12-01", None),
    ("DEL03", "Saket", "Delhi", "Delhi", "North", "Express", 2000, "2023-09-01", None),
    ("GGN01", "Cyber Hub", "Gurugram", "Haryana", "North", "Standard", 4400, "2021-11-01", None),
    ("JAI01", "C Scheme", "Jaipur", "Rajasthan", "North", "Express", 1800, "2022-04-01", "2025-12-31"),
    ("LKO01", "Gomti Nagar", "Lucknow", "Uttar Pradesh", "North", "Standard", 4300, "2025-07-01", None),
    ("KOL01", "Park Street", "Kolkata", "West Bengal", "East", "Flagship", 7600, "2020-02-01", None),
    ("KOL02", "Salt Lake", "Kolkata", "West Bengal", "East", "Express", 2000, "2023-11-01", None),
]
ONLINE = [("WEB", "Website", "Web"), ("APP", "Mobile app", "App"), ("MKT", "Marketplace", "Marketplace")]
STORE_CITIES = sorted({s[2] for s in STORES})
CITY_STATE = {s[2]: (s[3], s[4]) for s in STORES}
ONLINE_ONLY_CITIES = {"Nagpur": ("Maharashtra", "West"), "Indore": ("Madhya Pradesh", "West"),
                      "Coimbatore": ("Tamil Nadu", "South"), "Visakhapatnam": ("Andhra Pradesh", "South"),
                      "Surat": ("Gujarat", "West"), "Chandigarh": ("Chandigarh", "North"),
                      "Bhubaneswar": ("Odisha", "East"), "Patna": ("Bihar", "East"),
                      "Mysuru": ("Karnataka", "South"), "Vijayawada": ("Andhra Pradesh", "South")}
CITY_STATE.update(ONLINE_ONLY_CITIES)
CITY_W = {"Hyderabad": 10, "Bengaluru": 11, "Chennai": 7, "Kochi": 3, "Mumbai": 11, "Pune": 6, "Ahmedabad": 4,
          "Delhi": 10, "Gurugram": 4, "Jaipur": 3, "Lucknow": 3, "Kolkata": 6}
CITY_W.update({c: 1.6 for c in ONLINE_ONLY_CITIES})
METROS = {"Hyderabad", "Bengaluru", "Chennai", "Mumbai", "Pune", "Delhi", "Gurugram", "Kolkata", "Ahmedabad"}

# category: (GST before, GST from 22 Sep 2025, price lognormal median, sigma, n_skus, demand weight, return rate online)
CATEGORIES = {
    "Cookware":            (0.12, 0.05, 1500, 0.55, 110, 1.30, 0.035),
    "Kitchen Appliances":  (0.18, 0.18, 4200, 0.55, 80, 0.80, 0.055),
    "Storage & Containers": (0.18, 0.18, 550, 0.60, 120, 1.40, 0.025),
    "Tableware":           (0.12, 0.05, 900, 0.60, 100, 1.00, 0.040),
    "Home Decor":          (0.12, 0.05, 1200, 0.70, 90, 0.70, 0.070),
    "Bedding & Bath":      (0.12, 0.05, 1700, 0.55, 90, 0.90, 0.080),
    "Cleaning":            (0.18, 0.18, 350, 0.55, 50, 0.90, 0.020),
}
SUBCATS = {
    "Cookware": ["Pressure Cookers", "Kadhai & Woks", "Tawa", "Saucepans", "Cookware Sets"],
    "Kitchen Appliances": ["Mixer Grinders", "Kettles", "Air Fryers", "Induction Cooktops", "Toasters"],
    "Storage & Containers": ["Steel Dabbas", "Glass Jars", "Lunch Boxes", "Bottles", "Spice Racks"],
    "Tableware": ["Dinner Sets", "Glassware", "Serveware", "Cutlery", "Mugs"],
    "Home Decor": ["Lamps & Diyas", "Wall Decor", "Planters", "Candles", "Showpieces"],
    "Bedding & Bath": ["Bedsheets", "Towels", "Quilts", "Cushion Covers", "Bath Mats"],
    "Cleaning": ["Mops", "Brooms", "Dish Racks", "Dustbins", "Cleaning Tools"],
}
BRANDS_NATIONAL = [f"BR-{i:02d}" for i in range(1, 19)]

CAMPAIGNS = [  # code, name, start, end, pct, cap, channels, first_order_only
    ("FREEDOM24", "Independence Day sale 2024", "2024-08-10", "2024-08-18", 0.10, 750, "Web|App|Store", 0),
    ("DIWALI24", "Diwali sale 2024", "2024-10-15", "2024-11-03", 0.15, 1500, "Web|App|Store", 0),
    ("REPUBLIC25", "Republic Day sale 2025", "2025-01-20", "2025-01-27", 0.10, 750, "Web|App|Store", 0),
    ("FREEDOM25", "Independence Day sale 2025", "2025-08-10", "2025-08-18", 0.10, 750, "Web|App|Store", 0),
    ("DIWALI25", "Diwali sale 2025", "2025-10-05", "2025-10-22", 0.15, 1500, "Web|App|Store", 0),
    ("REPUBLIC26", "Republic Day sale 2026", "2026-01-20", "2026-01-27", 0.10, 750, "Web|App|Store", 0),
    ("WELCOME10", "First online order", "2024-04-01", "2026-03-31", 0.10, 500, "Web|App", 1),
    ("APPFIRST", "First app order", "2025-04-01", "2026-03-31", 0.12, 600, "App", 1),
]


def day_weights(days: pd.DatetimeIndex) -> np.ndarray:
    """Relative daily demand: growth trend, weekends, festive season, sale events."""
    t = (days - days[0]).days.to_numpy() / 365.0
    w = 1.0 + 0.22 * t                                         # ~22% a year growth
    w *= np.where(days.dayofweek >= 5, 1.30, 1.0)               # weekends
    for d in DIWALI:                                            # festive build-up and Diwali peak
        dd = (days - pd.Timestamp(d)).days.to_numpy()
        w *= np.where((dd >= -25) & (dd <= 1), 1.0 + 1.1 * np.exp(-((dd + 3) ** 2) / 80.0), 1.0)
        w *= np.where((dd >= 2) & (dd <= 20), 0.80, 1.0)        # post-Diwali lull
    for c in CAMPAIGNS:
        if c[7] == 0:
            inside = (days >= pd.Timestamp(c[2])) & (days <= pd.Timestamp(c[3]))
            w *= np.where(inside, 1.25, 1.0)
    m = days.month.to_numpy()
    w *= np.select([m == 6, m == 7, m == 12, m == 3], [0.88, 0.85, 1.12, 1.05], 1.0)  # monsoon dip, wedding season
    return w


def round_price(x: np.ndarray) -> np.ndarray:
    """Retail price points: ..49 / ..99 style."""
    x = np.maximum(x, 99)
    base = np.where(x < 1000, np.round(x / 50) * 50 - 1, np.round(x / 100) * 100 - 1)
    return np.maximum(base, 49).astype(float)


def main() -> None:
    rng = np.random.default_rng(SEED)
    RAW.mkdir(parents=True, exist_ok=True)
    TRUTH.mkdir(parents=True, exist_ok=True)
    days = pd.date_range(START, END, freq="D")
    w_day = day_weights(days)
    truth: dict[str, int | float | str] = {}

    # ------------------------------------------------------------------ stores
    stores = pd.DataFrame(STORES, columns=["store_id", "store_name", "city", "state", "region", "format",
                                           "sqft", "open_date", "close_date"])
    stores["channel"] = "Store"
    online = pd.DataFrame([{"store_id": s, "store_name": n, "city": None, "state": None, "region": "Online",
                            "format": "Online", "sqft": None, "open_date": "2019-04-01", "close_date": None,
                            "channel": ch} for s, n, ch in ONLINE])
    stores_all = pd.concat([stores, online], ignore_index=True)

    # ------------------------------------------------------------------ products
    rows = []
    sku_n = 0
    for cat, (g0, g1, med, sig, n, _, _) in CATEGORIES.items():
        for i in range(n):
            sku_n += 1
            sub = SUBCATS[cat][i % len(SUBCATS[cat])]
            private = rng.random() < 0.30
            brand = "HomeCo Basics" if private else BRANDS_NATIONAL[rng.integers(len(BRANDS_NATIONAL))]
            price = float(round_price(np.array([med * np.exp(rng.normal(0, sig))]))[0])
            margin = rng.uniform(0.40, 0.52) if private else rng.uniform(0.24, 0.38)
            ex = price / (1 + g0)
            cost = round(ex * (1 - margin), 2)
            launch = START - timedelta(days=int(rng.integers(30, 1500))) if rng.random() < 0.80 \
                else START + timedelta(days=int(rng.integers(0, 640)))
            disc = None
            if rng.random() < 0.08:
                disc = max(launch + timedelta(days=120), START + timedelta(days=int(rng.integers(60, 700))))
                disc = disc if disc < END else None
            rows.append(dict(sku=f"HC-{sku_n:05d}", product_name=f"{sub[:-1] if sub.endswith('s') else sub} {i // 5 + 1:02d}",
                             category=cat, subcategory=sub, brand=brand, brand_type="Private label" if private else "National brand",
                             launch_price=price, unit_cost=cost, launch_date=launch, discontinued_date=disc,
                             popularity=rng.pareto(1.6) + 0.2))
    prod = pd.DataFrame(rows)
    prod["gst_before"] = prod.category.map(lambda c: CATEGORIES[c][0])
    prod["gst_after"] = prod.category.map(lambda c: CATEGORIES[c][1])

    # price history: launch price, 0-2 list-price changes, GST pass-through on 22 Sep 2025
    ph = []
    for r in prod.itertuples():
        eff = max(r.launch_date, START - timedelta(days=60))
        p = r.launch_price
        ph.append((r.sku, eff, p, "launch / opening price"))
        k = rng.choice([0, 1, 2], p=[0.35, 0.45, 0.20])
        events = [(START + timedelta(days=int(d)), "list") for d in rng.integers(30, 700, size=k)]
        cut_applies = r.gst_after < r.gst_before and eff < GST_CUT and (r.discontinued_date is None or r.discontinued_date > GST_CUT)
        if cut_applies:
            events.append((GST_CUT, "gst"))
            full = r.brand_type == "Private label" or rng.random() < 0.35
            share = 1.0 if full else rng.uniform(0.0, 0.7)       # how much of the tax cut reaches the shelf price
        for dt, kind in sorted(events):
            if dt <= eff or (r.discontinued_date and dt >= r.discontinued_date) or dt == ph[-1][1]:
                continue
            if kind == "list":
                p = float(round_price(np.array([p * rng.choice([1.06, 1.08, 1.10, 1.12, 0.90], p=[.3, .3, .2, .1, .1])]))[0])
                ph.append((r.sku, dt, p, "list price change"))
            else:
                target = p * (1 + r.gst_after) / (1 + r.gst_before)
                p = float(round(p - share * (p - target), 0))
                ph.append((r.sku, dt, p, "GST rate change"))
    price_hist = pd.DataFrame(ph, columns=["sku", "effective_from", "list_price", "reason"])
    price_hist = price_hist.sort_values(["sku", "effective_from"]).reset_index(drop=True)
    truth["price_rows_gst_rate_change"] = int(((price_hist.reason == "GST rate change")).sum())

    # ------------------------------------------------------------------ customers
    n = N_CUSTOMERS
    cities = np.array(list(CITY_W))
    cw = np.array(list(CITY_W.values()), float)
    home = rng.choice(cities, size=n, p=cw / cw.sum())
    pre = rng.random(n) < 0.30
    pre_start = pd.Timestamp("2021-06-01")
    signup = np.where(pre,
                      (pre_start + pd.to_timedelta(rng.integers(0, (pd.Timestamp(START) - pre_start).days, n), "D")).to_numpy(),
                      days[np.searchsorted(np.cumsum(w_day) / w_day.sum(), rng.random(n))].to_numpy())
    signup = pd.to_datetime(signup)
    lifetime = rng.exponential(620, n)
    rate = rng.gamma(0.9, 2.3, n)                                  # orders per year while active
    in_store_city = np.isin(home, STORE_CITIES)
    cust = pd.DataFrame({"cid": np.arange(n), "home_city": home, "signup": signup, "pre": pre,
                         "life": lifetime, "rate": rate, "store_city": in_store_city})
    cust["customer_id"] = [f"C{x:06d}" for x in rng.permutation(np.arange(100001, 100001 + n))]
    cust["phone"] = rng.integers(6_000_000_000, 9_999_999_999, n).astype(str)
    cust["email"] = [f"user{x}@example.com" for x in rng.permutation(np.arange(200000, 200000 + n))]

    # city moves (8% of customers, at a random date in the window)
    mover = rng.random(n) < 0.08
    cust["move_date"] = pd.NaT
    cust.loc[mover, "move_date"] = days[rng.integers(30, len(days) - 10, mover.sum())]
    cust["new_city"] = None
    others = {c: [x for x in cities if x != c] for c in cities}
    cust.loc[mover, "new_city"] = [others[c][rng.integers(len(others[c]))] for c in cust.loc[mover, "home_city"]]

    # ------------------------------------------------------------------ order dates per customer
    cdf = np.cumsum(w_day) / w_day.sum()
    win_start = np.maximum(cust.signup.values, np.datetime64(START))
    end_life = cust.signup.values + (cust.life.values * 86400e9).astype("timedelta64[ns]")
    win_end = np.minimum(end_life, np.datetime64(END) + np.timedelta64(1, "D"))
    active_years = np.clip((win_end - win_start) / np.timedelta64(365, "D"), 0, None)
    n_rep = rng.poisson(cust.rate.values * active_years)
    first_in = ~cust.pre.values                                      # in-window signups buy on signup day
    n_rep = np.where(cust.pre.values & (active_years <= 0), 0, n_rep)
    # first orders
    o_first = pd.DataFrame({"cid": cust.cid[first_in].values, "date": cust.signup[first_in].values, "first": True})
    # repeat orders, sampled with the daily weights inside each customer's active window
    idx = np.repeat(np.arange(n), n_rep)
    lo = np.searchsorted(days.values, win_start[idx])
    hi = np.searchsorted(days.values, win_end[idx]) - 1
    keep = hi >= lo
    idx, lo, hi = idx[keep], lo[keep], hi[keep]
    c_lo = np.where(lo > 0, cdf[lo - 1], 0.0)
    u = c_lo + rng.random(len(idx)) * (cdf[hi] - c_lo)
    d_idx = np.clip(np.searchsorted(cdf, u), lo, hi)
    o_rep = pd.DataFrame({"cid": idx, "date": days.values[d_idx], "first": False})
    o = pd.concat([o_first, o_rep], ignore_index=True)
    o = o[(o.date >= pd.Timestamp(START)) & (o.date <= pd.Timestamp(END))]
    o = o.merge(cust[["cid", "home_city", "move_date", "new_city", "store_city", "signup"]], on="cid")
    o = o[o.date >= o.signup.dt.normalize()]
    moved = o.move_date.notna() & (o.date >= o.move_date)
    o["city"] = np.where(moved, o.new_city, o.home_city)

    # channel: preferred channel per customer, app share grows over time
    t = ((o.date - pd.Timestamp(START)).dt.days / 730).to_numpy()
    sc = np.isin(o.city, STORE_CITIES)
    p_store = np.where(sc, 0.46 - 0.10 * t, 0.0)
    p_app = np.where(sc, 0.16 + 0.14 * t, 0.30 + 0.15 * t)
    p_mkt = np.where(sc, 0.14, 0.30)
    p_web = 1 - p_store - p_app - p_mkt
    cum = np.vstack([p_store, p_store + p_web, p_store + p_web + p_app]).T
    pref_u = rng.random(n)[o.cid.values]                             # stable per-customer preference
    u = np.where(rng.random(len(o)) < 0.65, pref_u, rng.random(len(o)))
    ch = np.select([u < cum[:, 0], u < cum[:, 1], u < cum[:, 2]], ["Store", "Web", "App"], "Marketplace")
    o["channel"] = ch

    # store choice: an open store in the customer's current city, else fall back to the app
    st = stores.copy()
    st["open"], st["close"] = pd.to_datetime(st.open_date), pd.to_datetime(st.close_date)
    o["store_id"] = np.select([o.channel == "Web", o.channel == "App", o.channel == "Marketplace"], ["WEB", "APP", "MKT"], None)
    is_store = (o.channel == "Store").to_numpy()
    pick = np.full(len(o), None, dtype=object)
    city_arr, date_arr = o.city.to_numpy(), o.date.to_numpy()
    for city, g in st.groupby("city"):
        m = is_store & (city_arr == city)
        if not m.any():
            continue
        ids = np.where(m)[0]
        dts = date_arr[ids]
        open_mask = (g.open.values[None, :] <= dts[:, None]) & (g.close.isna().values[None, :] | (g.close.values[None, :] >= dts[:, None]))
        wgt = open_mask * np.where(g.format.values == "Flagship", 1.6, np.where(g.format.values == "Express", 0.6, 1.0))[None, :]
        tot = wgt.sum(1)
        ok = tot > 0
        r = rng.random(len(ids)) * tot
        choice = (np.cumsum(wgt, 1) < r[:, None]).sum(1)
        pick[ids[ok]] = g.store_id.values[np.minimum(choice[ok], len(g) - 1)]
        pick[ids[~ok]] = "APP"
    o["store_id"] = np.where(is_store, pick, o.store_id)
    o.loc[o.store_id == "APP", "channel"] = "App"
    o["customer_cid"] = o.cid

    # guest (walk-in, no loyalty number) store orders
    g_rows = []
    fmt_rate = {"Flagship": 3.6, "Standard": 1.9, "Express": 1.1}
    for s in st.itertuples():
        open_days = (days >= s.open) & (pd.isna(s.close) | (days <= s.close)) if not pd.isna(s.close) else (days >= s.open)
        lam = fmt_rate[s.format] * w_day * open_days / w_day.mean()
        k = rng.poisson(lam)
        g_rows.append(pd.DataFrame({"date": np.repeat(days.values, k), "store_id": s.store_id}))
    guests = pd.concat(g_rows, ignore_index=True)
    guests["channel"], guests["customer_cid"], guests["first"] = "Store", -1, False
    guests = guests.merge(st[["store_id", "city"]], on="store_id")
    o = pd.concat([o[["customer_cid", "date", "channel", "store_id", "city", "first"]], guests], ignore_index=True)

    # time of day
    is_st = (o.channel == "Store").to_numpy()
    mins_store = rng.integers(10 * 60, 21 * 60 + 30, len(o))
    hw = np.array([2, 1, .6, .4, .4, .6, 1.2, 2, 3, 4, 4.5, 4.5, 5, 5, 4.5, 4.5, 5, 5.5, 6.5, 7.5, 8.5, 9, 7, 4])
    hour_online = rng.choice(np.arange(24), len(o), p=hw / hw.sum())
    mins_online = hour_online * 60 + rng.integers(0, 60, len(o))
    mins = np.where(is_st, mins_store, mins_online)
    o["order_ts"] = o.date + pd.to_timedelta(mins, "m") + pd.to_timedelta(rng.integers(0, 60, len(o)), "s")
    o = o.sort_values("order_ts").reset_index(drop=True)
    o["order_id"] = [f"HC{i:07d}" for i in range(1, len(o) + 1)]

    # ------------------------------------------------------------------ order lines
    n_lines = np.where((o.channel == "Store").to_numpy(),
                       1 + rng.poisson(0.9, len(o)), 1 + rng.poisson(0.6, len(o)))
    n_lines = np.minimum(n_lines, 6)
    li = pd.DataFrame({"oi": np.repeat(o.index.values, n_lines)})
    li["line_no"] = li.groupby("oi").cumcount() + 1
    li["date"] = o.date.values[li.oi]
    cats = list(CATEGORIES)
    cat_w = np.array([CATEGORIES[c][5] for c in cats])
    after_cut = (li.date >= pd.Timestamp(GST_CUT)).to_numpy()
    w_mat = np.tile(cat_w, (len(li), 1))
    cut_cats = np.array([CATEGORIES[c][1] < CATEGORIES[c][0] for c in cats])
    w_mat[np.ix_(after_cut, cut_cats)] *= 1.12                       # demand response to lower prices
    festive = np.zeros(len(li), bool)
    for d in DIWALI:
        dd = (li.date - pd.Timestamp(d)).dt.days.to_numpy()
        festive |= (dd >= -25) & (dd <= 1)
    w_mat[np.ix_(festive, [cats.index("Home Decor"), cats.index("Tableware"), cats.index("Kitchen Appliances")])] *= 1.6
    w_mat /= w_mat.sum(1, keepdims=True)
    r = rng.random(len(li))[:, None]
    li["category"] = np.array(cats)[(np.cumsum(w_mat, 1) < r).sum(1)]
    li["sku"] = None
    lnc = pd.to_datetime(prod.launch_date).values
    dsc = pd.to_datetime(prod.discontinued_date).values
    for cat in cats:
        pc = prod.index[prod.category == cat].values
        pw = prod.popularity.values[pc] / prod.popularity.values[pc].sum()
        m = (li.category == cat).to_numpy()
        ids = np.where(m)[0]
        chosen = rng.choice(pc, size=len(ids), p=pw)
        for _ in range(8):
            dts = li.date.values[ids]
            bad = (lnc[chosen] > dts) | (~pd.isna(dsc[chosen]) & (dsc[chosen] <= dts))
            if not bad.any():
                break
            chosen[bad] = rng.choice(pc, size=bad.sum(), p=pw)
        always = pc[(lnc[pc] <= np.datetime64(START)) & pd.isna(dsc[pc])]
        dts = li.date.values[ids]
        bad = (lnc[chosen] > dts) | (~pd.isna(dsc[chosen]) & (dsc[chosen] <= dts))
        chosen[bad] = rng.choice(always, size=bad.sum())
        li.loc[ids, "sku"] = prod.sku.values[chosen]
    li["sku"] = li.sku.astype("str")
    li["qty"] = np.where(np.isin(li.category, ["Storage & Containers", "Cleaning"]),
                         rng.choice([1, 2, 3, 4], len(li), p=[.55, .28, .1, .07]),
                         rng.choice([1, 2, 3], len(li), p=[.88, .1, .02]))
    li = li.drop_duplicates(["oi", "sku"]).copy()
    li["line_no"] = li.groupby("oi").cumcount() + 1
    # shelf price on the order date
    ph_sorted = price_hist.assign(effective_from=pd.to_datetime(price_hist.effective_from)).sort_values("effective_from")
    li["date"] = li.date.astype("datetime64[ns]")
    ph_sorted["effective_from"] = ph_sorted.effective_from.astype("datetime64[ns]")
    li = li.sort_values("date")
    li = pd.merge_asof(li, ph_sorted[["sku", "effective_from", "list_price"]], left_on="date", right_on="effective_from",
                       by="sku", direction="backward")
    li = li.sort_values(["oi", "line_no"]).reset_index(drop=True)
    li["unit_price"] = li.list_price
    li["gross"] = li.qty * li.unit_price

    # coupons
    o["coupon_code"] = None
    camp = pd.DataFrame(CAMPAIGNS, columns=["coupon_code", "campaign_name", "start_date", "end_date", "discount_pct",
                                            "max_discount", "channels", "first_order_only"])
    for c in camp.itertuples():
        if c.first_order_only:
            continue
        m = (o.date >= pd.Timestamp(c.start_date)) & (o.date <= pd.Timestamp(c.end_date)) & o.channel.isin(c.channels.split("|"))
        p = np.where(o.channel[m] == "Store", 0.25, 0.45)
        o.loc[m[m].index[rng.random(m.sum()) < p], "coupon_code"] = c.coupon_code
    first_online = o["first"] & o.channel.isin(["Web", "App"]) & o.coupon_code.isna()
    app_first = first_online & (o.channel == "App") & (o.date >= pd.Timestamp("2025-04-01"))
    o.loc[app_first[app_first].index[rng.random(app_first.sum()) < 0.45], "coupon_code"] = "APPFIRST"
    first_online &= o.coupon_code.isna()
    o.loc[first_online[first_online].index[rng.random(first_online.sum()) < 0.30], "coupon_code"] = "WELCOME10"
    cmap = camp.set_index("coupon_code")
    li["coupon_code"] = o.coupon_code.values[li.oi]
    pct = li.coupon_code.map(cmap.discount_pct).fillna(0).to_numpy()
    raw_disc = li.gross * pct
    order_raw = raw_disc.groupby(li.oi).transform("sum")
    cap = li.coupon_code.map(cmap.max_discount).fillna(0)
    scale = np.where(order_raw > cap, cap / order_raw.replace(0, np.nan), 1.0)
    li["discount"] = np.round(raw_disc * np.nan_to_num(scale, nan=1.0), 2)
    li["net"] = li.gross - li.discount

    # order totals, fees, payment method, status
    tot = li.groupby("oi").net.sum()
    o["items_total"] = tot.reindex(o.index).fillna(0).values
    o["shipping_fee"] = np.where(o.channel.isin(["Web", "App"]) & (o.items_total < 499), 49.0, 0.0)
    o["order_total"] = (o.items_total + o.shipping_fee).round(2)
    tt = ((o.date - pd.Timestamp(START)).dt.days / 730).to_numpy()
    u = rng.random(len(o))
    st_pm = np.select([u < 0.50, u < 0.83, u < 0.96], ["UPI", "Card", "Cash"], "GiftCard+Card")
    cod_share = 0.22 - 0.08 * tt
    on_pm = np.select([u < cod_share, u < cod_share + 0.50, u < cod_share + 0.75, u < cod_share + 0.82],
                      ["COD", "UPI", "Card", "Wallet"], "NetBanking")
    o["payment_method"] = np.select([o.channel == "Store", o.channel == "Marketplace"], [st_pm, "Marketplace"], on_pm)
    u = rng.random(len(o))
    is_store_o = (o.channel == "Store").to_numpy()
    cod = (o.payment_method == "COD").to_numpy()
    cancel = np.where(is_store_o, u < 0.004, np.where(cod, u < 0.06, u < 0.035))
    u2 = rng.random(len(o))
    rto = ~is_store_o & ~cancel & np.where(cod, u2 < 0.10, (o.channel == "Marketplace").to_numpy() & (u2 < 0.02))
    o["status"] = np.select([is_store_o & cancel, cancel, rto, is_store_o], ["VOIDED", "CANCELLED", "RTO", "COMPLETED"], "DELIVERED")

    # shipments for online orders
    ship = o[~is_store_o & (o.status != "CANCELLED")].copy()
    metro = ship.city.isin(METROS).to_numpy()
    ship["courier"] = rng.choice(["Courier A", "Courier B", "Courier C"], len(ship), p=[.45, .35, .20])
    ship["shipped_at"] = ship.order_ts + pd.to_timedelta(rng.gamma(2.0, 14, len(ship)) + 4, "h")
    transit = rng.gamma(np.where(metro, 3.0, 4.5), 0.8, len(ship)) + np.where(ship.courier == "Courier C", 1.2, 0) \
        + np.where(ship.date.between(pd.Timestamp(DIWALI[0]) - pd.Timedelta(days=20), pd.Timestamp(DIWALI[0])) |
                   ship.date.between(pd.Timestamp(DIWALI[1]) - pd.Timedelta(days=20), pd.Timestamp(DIWALI[1])), 1.0, 0)
    ship["delivered_at"] = ship.shipped_at + pd.to_timedelta(transit * 24, "h")
    ship["shipped_at"], ship["delivered_at"] = ship.shipped_at.dt.floor("s"), ship.delivered_at.dt.floor("s")
    ship["promised_date"] = (ship.date + pd.to_timedelta(np.where(metro, 4, 6), "D")).dt.date
    ship.loc[ship.status == "RTO", "delivered_at"] = pd.NaT
    ship["rto_at"] = np.where(ship.status == "RTO", ship.shipped_at + pd.to_timedelta(transit * 24 + 96, "h"), pd.NaT)
    ship["shipment_status"] = np.where(ship.status == "RTO", "RTO", "DELIVERED")
    ship["awb"] = [f"AWB{x:09d}" for x in rng.permutation(np.arange(len(ship))) + 300000000]

    # returns
    li["order_id"] = o.order_id.values[li.oi]
    li["status"] = o.status.values[li.oi]
    li["channel"] = o.channel.values[li.oi]
    deliv = ship.set_index("order_id").delivered_at
    ret_rate = li.category.map(lambda c: CATEGORIES[c][6]).to_numpy()
    ret_rate = np.where(li.channel == "Store", ret_rate * 0.35, ret_rate)
    eligible = li.status.isin(["DELIVERED", "COMPLETED"]).to_numpy()
    is_ret = eligible & (rng.random(len(li)) < ret_rate)
    ret = li[is_ret].copy()
    base = np.where(ret.channel == "Store", o.order_ts.values[ret.oi], ret.order_id.map(deliv).values)
    ret["return_ts"] = pd.to_datetime(base) + pd.to_timedelta(rng.uniform(1, 14, len(ret)) * 24, "h")
    ret["return_qty"] = np.where((ret.qty > 1) & (rng.random(len(ret)) < 0.4), 1, ret.qty)
    ret["refund_amount"] = np.round(ret.net * ret.return_qty / ret.qty, 2)
    reasons = {"Bedding & Bath": ["Colour/size not as expected", "Quality issue", "Changed mind"],
               "Home Decor": ["Damaged in transit", "Not as pictured", "Changed mind"],
               "Kitchen Appliances": ["Defective", "Damaged in transit", "Changed mind"]}
    ret["reason"] = [reasons.get(c, ["Damaged in transit", "Quality issue", "Changed mind", "Wrong item"])[rng.integers(3)]
                     for c in ret.category]
    ret = ret[ret.return_ts <= pd.Timestamp(END) + pd.Timedelta(days=1)].reset_index(drop=True)
    ret["return_id"] = [f"R{i:07d}" for i in range(1, len(ret) + 1)]

    # ------------------------------------------------------------------ loyalty tiers from cumulative spend
    oc = o[o.customer_cid >= 0][["customer_cid", "order_ts", "order_total", "status"]]
    oc = oc[oc.status.isin(["DELIVERED", "COMPLETED"])].sort_values("order_ts")
    oc["cum"] = oc.groupby("customer_cid").order_total.cumsum()
    tiers = []
    for thr, tier in [(20000, "Gold"), (60000, "Platinum")]:
        hit = oc[oc.cum >= thr].groupby("customer_cid").order_ts.min()
        tiers.append(pd.DataFrame({"cid": hit.index, "changed_at": hit.values + np.timedelta64(2, "h"),
                                   "field": "loyalty_tier", "new_value": tier}))
    moves = cust[mover][["cid", "move_date", "new_city"]].rename(columns={"move_date": "changed_at", "new_city": "new_value"})
    moves["field"] = "city"
    moves["changed_at"] = moves.changed_at + pd.Timedelta(hours=11)
    changes = pd.concat(tiers + [moves], ignore_index=True)
    cust["tier"] = "Silver"
    for tdf in tiers:
        cust.loc[cust.cid.isin(tdf.cid), "tier"] = tdf.new_value.iloc[0]
    cust["city_now"] = np.where(mover, cust.new_city, cust.home_city)
    first_order = o[o.customer_cid >= 0].groupby("customer_cid").agg(first_ts=("order_ts", "min"), first_ch=("channel", "first"))
    cust = cust.merge(first_order, left_on="cid", right_index=True, how="left")
    cust["created_at"] = np.where(cust.pre, cust.signup + pd.to_timedelta(rng.integers(36000, 70000, n), "s"),
                                  cust.first_ts.fillna(cust.signup + pd.Timedelta(hours=12)))
    cust["created_at"] = pd.to_datetime(cust.created_at)
    cust["signup_channel"] = np.where(cust.pre, rng.choice(["Store", "Web", "App"], n, p=[.55, .3, .15]), cust.first_ch.fillna("Web"))

    # ==================================================================== inject source-system problems
    cid2id = dict(zip(cust.cid, cust.customer_id))
    o["customer_id"] = o.customer_cid.map(cid2id)

    # (1) duplicate customer records: same person re-registers on another channel
    n_orders = o[o.customer_cid >= 0].groupby("customer_cid").size()
    multi = n_orders[n_orders >= 2].index.values
    dup_cids = rng.choice(multi, size=int(0.02 * n), replace=False)
    dup_rows, reassigned = [], 0
    next_id = 900001
    for cid in dup_cids:
        c = cust.loc[cust.cid == cid].iloc[0]
        ords = o.index[o.customer_cid == cid]
        second_ts = o.order_ts[ords].sort_values().iloc[1]
        new_id = f"C{next_id:06d}"
        next_id += 1
        ph_raw = c.phone
        style = rng.integers(3)
        phone = ["+91 " + ph_raw, "0" + ph_raw, ph_raw[:5] + "-" + ph_raw[5:]][style]
        email = c.email.upper() if rng.random() < 0.5 else None
        dup_rows.append(dict(customer_id=new_id, phone=phone, email=email, city=c.city_now, created_at=second_ts - pd.Timedelta(minutes=3),
                             signup_channel=o.channel[ords].iloc[0], tier="Silver", true_customer_id=c.customer_id))
        later = o.index[(o.customer_cid == cid) & (o.order_ts >= second_ts)]
        move = later[rng.random(len(later)) < 0.6]
        if len(move) == 0:
            move = later[:1]
        o.loc[move, "customer_id"] = new_id
        reassigned += len(move)
    dups = pd.DataFrame(dup_rows)
    truth["customer_duplicate_records"] = len(dups)
    truth["orders_on_duplicate_ids"] = int(reassigned)
    dups[["customer_id", "true_customer_id"]].to_csv(TRUTH / "customer_duplicates.csv", index=False)

    # (2) shared family phone: different people, same phone, different emails (must NOT be merged)
    fam = rng.choice(cust.index[~cust.cid.isin(dup_cids)], size=(120, 2), replace=False)
    cust.loc[fam[:, 1], "phone"] = cust.loc[fam[:, 0], "phone"].values
    truth["shared_phone_pairs_not_duplicates"] = len(fam)
    pd.DataFrame({"customer_a": cust.customer_id.values[fam[:, 0]], "customer_b": cust.customer_id.values[fam[:, 1]]}).to_csv(
        TRUTH / "shared_phone_pairs.csv", index=False)

    # customers.csv (current values, CRM extract at 30 Mar 2026 00:00)
    cust_out = pd.DataFrame({"customer_id": cust.customer_id, "phone": cust.phone, "email": cust.email, "city": cust.city_now,
                             "created_at": cust.created_at, "signup_channel": cust.signup_channel, "loyalty_tier": cust.tier})
    cust_out = pd.concat([cust_out, dups.drop(columns=["true_customer_id"]).rename(columns={"tier": "loyalty_tier"})], ignore_index=True)
    # test accounts
    test_c = pd.DataFrame({"customer_id": [f"C{x:06d}" for x in range(990001, 990016)],
                           "phone": ["9999900000"] * 15, "email": [f"qa{i}@homeco-test.in" for i in range(15)],
                           "city": "Hyderabad", "created_at": pd.Timestamp("2024-05-02 10:00"), "signup_channel": "Web",
                           "loyalty_tier": "Silver"})
    cust_out = pd.concat([cust_out, test_c], ignore_index=True)
    late_cust = cust_out.created_at >= pd.Timestamp(CRM_EXTRACT)
    truth["customers_created_after_crm_extract"] = int(late_cust.sum())
    truth["orders_from_customers_missing_in_crm"] = int(o.customer_id.isin(cust_out.customer_id[late_cust]).sum())
    cust_out = cust_out[~late_cust]
    # messy text
    m = rng.random(len(cust_out))
    city_var = {"Bengaluru": ["Bangalore", "BENGALURU", "bengaluru "], "Gurugram": ["Gurgaon", "gurgaon"],
                "Mumbai": ["Bombay", "mumbai", "Mumbai "], "Kolkata": ["Calcutta", "KOLKATA"],
                "Hyderabad": ["Secunderabad", "Hyd", "hyderabad"], "Chennai": ["Madras", "chennai"],
                "Delhi": ["New Delhi", "DELHI"], "Visakhapatnam": ["Vizag"], "Mysuru": ["Mysore"], "Kochi": ["Cochin"]}
    vm = (m < 0.07) & cust_out.city.isin(list(city_var))
    cust_out.loc[vm, "city"] = [city_var[c][rng.integers(len(city_var[c]))] for c in cust_out.city[vm]]
    truth["customer_city_variants"] = int(vm.sum())
    cust_out["state"] = cust_out.city.map(lambda c: CITY_STATE.get(c, (None,))[0])
    miss_state = rng.random(len(cust_out)) < 0.02
    cust_out.loc[miss_state, "state"] = None
    em = rng.random(len(cust_out)) < 0.04
    cust_out.loc[em & cust_out.email.notna(), "email"] = "  " + cust_out.email[em & cust_out.email.notna()].str.title() + " "
    ph_style = rng.random(len(cust_out))
    pfx = cust_out.phone.str.match(r"^\d{10}$")
    cust_out.loc[pfx & (ph_style < 0.05), "phone"] = "+91" + cust_out.phone[pfx & (ph_style < 0.05)]
    cust_out.loc[pfx & (ph_style > 0.97), "phone"] = "91 " + cust_out.phone[pfx & (ph_style > 0.97)]
    cust_out["created_at"] = cust_out.created_at.dt.strftime("%Y-%m-%d %H:%M:%S")
    cust_out = cust_out.sample(frac=1, random_state=SEED).reset_index(drop=True)
    cust_out.to_csv(RAW / "customers.csv", index=False)

    ch_out = changes.assign(customer_id=changes.cid.map(cid2id))
    ch_out = ch_out[ch_out.changed_at < pd.Timestamp(CRM_EXTRACT)]
    ch_out["changed_at"] = pd.to_datetime(ch_out.changed_at).dt.strftime("%Y-%m-%d %H:%M:%S")
    ch_out[["customer_id", "changed_at", "field", "new_value"]].sort_values("changed_at").to_csv(RAW / "customer_changes.csv", index=False)
    # answer key for the SCD2 dimension: the city each mover lived in before the move (the CRM log keeps only new values)
    cust[mover][["customer_id", "home_city", "new_city", "move_date"]].rename(columns={"customer_id": "true_customer_id"}) \
        .sort_values("true_customer_id").to_csv(TRUTH / "city_moves.csv", index=False)

    # (3) test orders on a training till and from QA accounts
    test_n = 64
    tdates = days[rng.integers(0, len(days), test_n)]
    test_o = pd.DataFrame({"customer_cid": -2, "customer_id": rng.choice(test_c.customer_id, test_n),
                           "date": tdates, "channel": np.where(np.arange(test_n) % 2 == 0, "Store", "Web"),
                           "store_id": np.where(np.arange(test_n) % 2 == 0, "TST01", "WEB"), "city": "Hyderabad",
                           "first": False, "order_ts": tdates + pd.Timedelta(hours=9, minutes=5)})
    test_o["order_id"] = [f"HC9{i:06d}" for i in range(1, test_n + 1)]
    test_o["coupon_code"], test_o["shipping_fee"], test_o["payment_method"], test_o["status"] = None, 0.0, "UPI", "COMPLETED"
    test_li = pd.DataFrame({"order_id": test_o.order_id, "line_no": 1, "sku": rng.choice(prod.sku, test_n), "qty": 1,
                            "unit_price": 1.0, "discount": 0.0, "net": 1.0})
    test_o["order_total"] = 1.0
    truth["test_orders"] = test_n

    # orders.csv: raw timestamp formats per source system, CDC versions, duplicates, channel text
    ts = o.order_ts
    west_old = o.store_id.isin(stores.store_id[stores.region == "West"]) & (o.date < pd.Timestamp(POS_UPGRADE))
    raw_ts = pd.Series(ts.dt.strftime("%Y-%m-%d %H:%M:%S"), index=o.index)
    raw_ts[west_old] = ts[west_old].dt.strftime("%d-%m-%Y %H:%M")
    web = o.channel == "Web"
    raw_ts[web] = ts[web].dt.strftime("%Y-%m-%dT%H:%M:%S+05:30")
    app = o.channel == "App"
    raw_ts[app] = ((ts[app] - pd.Timedelta(hours=5, minutes=30) - pd.Timestamp("1970-01-01")) // pd.Timedelta(milliseconds=1)).astype("int64").astype(str)
    mk = o.channel == "Marketplace"
    raw_ts[mk] = (ts[mk] - pd.Timedelta(hours=5, minutes=30)).dt.strftime("%Y-%m-%d %H:%M:%S")
    o["order_ts_raw"] = raw_ts
    truth["orders_ddmmyyyy_west_pos"] = int(west_old.sum())
    variants = {"Store": ["Store", "POS", "store", "Retail Store"], "Web": ["Web", "website", "WEB"],
                "App": ["App", "app", "Mobile App", "android", "ios"], "Marketplace": ["Marketplace", "MKT", "marketplace"]}
    vp = {"Store": [.85, .07, .05, .03], "Web": [.88, .07, .05], "App": [.6, .1, .1, .1, .1], "Marketplace": [.85, .1, .05]}
    o["channel_raw"] = o.channel
    for chn, vs in variants.items():
        mm = o.channel == chn
        o.loc[mm, "channel_raw"] = rng.choice(vs, mm.sum(), p=vp[chn])
    o["updated_at"] = (o.order_ts + pd.Timedelta(minutes=1)).astype("datetime64[ns]")
    o.loc[o.status.isin(["DELIVERED", "RTO"]), "updated_at"] = o.order_id.map(ship.set_index("order_id").shipped_at) + pd.Timedelta(days=6)
    o.loc[o.status.isin(["CANCELLED", "VOIDED"]), "updated_at"] = o.order_ts + pd.Timedelta(hours=3)
    cols = ["order_id", "customer_id", "store_id", "channel_raw", "order_ts_raw", "status", "payment_method", "coupon_code",
            "shipping_fee", "order_total", "updated_at"]
    final = o[cols]
    test_o["order_ts_raw"] = test_o.order_ts.dt.strftime("%Y-%m-%d %H:%M:%S")
    test_o["channel_raw"], test_o["updated_at"] = test_o.channel, test_o.order_ts + pd.Timedelta(minutes=1)
    final = pd.concat([final, test_o[cols]], ignore_index=True)
    # earlier CDC versions: every status change leaves its earlier row in the export
    chg = o[o.status.isin(["CANCELLED", "RTO", "VOIDED"]) | ((o.status == "DELIVERED") & (rng.random(len(o)) < 0.35))]
    early = chg[cols].copy()
    early["status"] = "PLACED"
    early["updated_at"] = chg.order_ts + pd.Timedelta(minutes=1)
    mid = chg[chg.status.isin(["RTO"]) | ((chg.status == "DELIVERED") & (rng.random(len(chg)) < 0.5))][cols].copy()
    mid["status"] = "SHIPPED"
    mid["updated_at"] = mid.order_id.map(ship.set_index("order_id").shipped_at)
    final.loc[final.order_id.isin(chg.order_id), "updated_at"] = final.updated_at  # final rows keep their own time
    all_o = pd.concat([final, early, mid], ignore_index=True)
    truth["order_superseded_versions"] = len(early) + len(mid)
    exact = all_o.sample(frac=0.012, random_state=SEED + 1)
    all_o = pd.concat([all_o, exact], ignore_index=True)
    truth["order_exact_duplicate_rows"] = len(exact)
    truth["orders_true"] = len(o)
    all_o["updated_at"] = pd.to_datetime(all_o.updated_at).dt.strftime("%Y-%m-%d %H:%M:%S")
    all_o = all_o.rename(columns={"channel_raw": "channel", "order_ts_raw": "order_ts"})
    all_o.sample(frac=1, random_state=SEED + 2).to_csv(RAW / "orders.csv", index=False)

    # order_items.csv
    items = li[["order_id", "line_no", "sku", "qty", "unit_price", "discount"]].copy()
    items = pd.concat([items, test_li[["order_id", "line_no", "sku", "qty", "unit_price", "discount"]]], ignore_index=True)
    gst_map = prod.set_index("sku")
    mkt_bug = (li.channel == "Marketplace") & li.date.between(pd.Timestamp(MKT_BUG[0]), pd.Timestamp(MKT_BUG[1]))
    rate = np.where(li.date[mkt_bug] >= pd.Timestamp(GST_CUT), li.sku[mkt_bug].map(gst_map.gst_after), li.sku[mkt_bug].map(gst_map.gst_before))
    items.loc[mkt_bug[mkt_bug].index, "unit_price"] = np.round(li.unit_price[mkt_bug] / (1 + rate), 2)
    truth["mkt_lines_ex_gst"] = int(mkt_bug.sum())
    truth["mkt_ex_gst_understatement_inr"] = round(float((li.gross[mkt_bug] - items.loc[mkt_bug[mkt_bug].index, "unit_price"] * li.qty[mkt_bug]).sum()), 2)
    sk = rng.random(len(items))
    items.loc[sk < 0.012, "sku"] = items.sku[sk < 0.012].str.lower()
    items.loc[(sk >= 0.012) & (sk < 0.02), "sku"] = " " + items.sku[(sk >= 0.012) & (sk < 0.02)] + " "
    truth["item_sku_format_variants"] = int((sk < 0.02).sum())
    bad_q = items.sample(n=int(0.001 * len(items)), random_state=SEED + 3).index
    items.loc[bad_q, "qty"] = rng.choice([0, -1], len(bad_q))
    truth["item_bad_qty"] = len(bad_q)
    dup_l = items.sample(frac=0.003, random_state=SEED + 4)
    truth["item_duplicate_lines"] = len(dup_l)
    orphan = pd.DataFrame({"order_id": [f"HC{x:07d}" for x in rng.integers(len(o) + 100, len(o) + 5000, 260)],
                           "line_no": 1, "sku": rng.choice(prod.sku, 260), "qty": 1, "unit_price": 999.0, "discount": 0.0})
    truth["item_orphan_lines"] = len(orphan)
    items = pd.concat([items, dup_l, orphan], ignore_index=True)
    items.sample(frac=1, random_state=SEED + 5).to_csv(RAW / "order_items.csv", index=False)

    # payments.csv
    pay = []
    oo = o.set_index("order_id")
    paid = o[o.status != "VOIDED"]
    pre_paid = paid[~paid.payment_method.isin(["COD", "Marketplace", "GiftCard+Card"])]
    pay.append(pd.DataFrame({"order_id": pre_paid.order_id, "method": pre_paid.payment_method, "amount": pre_paid.order_total,
                             "status": "SUCCESS", "paid_at": pre_paid.order_ts + pd.Timedelta(seconds=40)}))
    split = paid[paid.payment_method == "GiftCard+Card"]
    gc = np.minimum(split.order_total, rng.choice([500, 1000, 2000], len(split)))
    pay.append(pd.DataFrame({"order_id": split.order_id, "method": "GiftCard", "amount": gc, "status": "SUCCESS",
                             "paid_at": split.order_ts + pd.Timedelta(seconds=30)}))
    pay.append(pd.DataFrame({"order_id": split.order_id, "method": "Card", "amount": (split.order_total - gc).round(2), "status": "SUCCESS",
                             "paid_at": split.order_ts + pd.Timedelta(seconds=70)}))
    codd = paid[(paid.payment_method == "COD") & (paid.status == "DELIVERED")]
    pay.append(pd.DataFrame({"order_id": codd.order_id, "method": "COD", "amount": codd.order_total, "status": "SUCCESS",
                             "paid_at": codd.order_id.map(deliv)}))
    mkd = paid[(paid.channel == "Marketplace") & (paid.status == "DELIVERED")]
    settle = mkd.order_id.map(deliv).dt.normalize() + pd.to_timedelta((7 - mkd.order_id.map(deliv).dt.dayofweek) % 7 + 7, "D")
    pay.append(pd.DataFrame({"order_id": mkd.order_id, "method": "Marketplace", "amount": mkd.order_total, "status": "SUCCESS",
                             "paid_at": settle}))
    online_pre = pre_paid[pre_paid.channel.isin(["Web", "App"])]
    fail = online_pre.sample(frac=0.09, random_state=SEED + 6)
    pay.append(pd.DataFrame({"order_id": fail.order_id, "method": fail.payment_method, "amount": fail.order_total, "status": "FAILED",
                             "paid_at": fail.order_ts + pd.Timedelta(seconds=10)}))
    canc_pre = o[(o.status.isin(["CANCELLED", "RTO"])) & ~o.payment_method.isin(["COD", "Marketplace"])]
    pay.append(pd.DataFrame({"order_id": canc_pre.order_id, "method": canc_pre.payment_method, "amount": -canc_pre.order_total,
                             "status": "REFUNDED", "paid_at": canc_pre.order_ts + pd.Timedelta(days=2)}))
    pay.append(pd.DataFrame({"order_id": ret.order_id, "method": ret.order_id.map(oo.payment_method).replace({"COD": "BankTransfer", "GiftCard+Card": "Card"}),
                             "amount": -ret.refund_amount, "status": "REFUNDED", "paid_at": ret.return_ts + pd.Timedelta(days=3)}))
    payments = pd.concat(pay, ignore_index=True)
    payments = payments[payments.paid_at.notna()]
    rnd = payments[payments.status == "SUCCESS"].sample(frac=0.01, random_state=SEED + 7).index
    payments.loc[rnd, "amount"] = (payments.amount[rnd] + rng.choice([-1, 1], len(rnd)) * rng.choice([0.01, 0.5, 1.0], len(rnd))).round(2)
    truth["payment_rounding_differences"] = len(rnd)
    payments = payments.sort_values("paid_at").reset_index(drop=True)
    payments["payment_id"] = [f"P{i:08d}" for i in range(1, len(payments) + 1)]
    payments["gateway_ref"] = [f"GW{x:010d}" for x in rng.permutation(np.arange(len(payments))) + 5_000_000_000]
    cb = payments[payments.status == "SUCCESS"].sample(frac=0.008, random_state=SEED + 8).copy()
    cb["payment_id"] = [f"P{i:08d}" for i in range(len(payments) + 1, len(payments) + 1 + len(cb))]
    cb["paid_at"] = cb.paid_at + pd.Timedelta(seconds=5)
    truth["payment_duplicate_callbacks"] = len(cb)
    payments = pd.concat([payments, cb], ignore_index=True)
    payments["paid_at"] = pd.to_datetime(payments.paid_at).dt.strftime("%Y-%m-%d %H:%M:%S")
    payments[["payment_id", "order_id", "method", "amount", "status", "paid_at", "gateway_ref"]].to_csv(RAW / "payments.csv", index=False)

    # shipments.csv
    sh = ship[["awb", "order_id", "courier", "shipped_at", "delivered_at", "rto_at", "promised_date", "shipment_status"]].copy()
    bad_t = sh[sh.shipment_status == "DELIVERED"].sample(frac=0.004, random_state=SEED + 9).index
    sh.loc[bad_t, "delivered_at"] = sh.shipped_at[bad_t] - pd.to_timedelta(rng.uniform(2, 30, len(bad_t)), "h")
    truth["shipment_delivered_before_shipped"] = len(bad_t)
    miss = sh[(sh.shipment_status == "DELIVERED")].drop(bad_t, errors="ignore").sample(frac=0.005, random_state=SEED + 10).index
    sh.loc[miss, "delivered_at"] = pd.NaT
    truth["shipment_missing_delivered_at"] = len(miss)
    dsh = sh.sample(frac=0.003, random_state=SEED + 11)
    truth["shipment_duplicate_rows"] = len(dsh)
    sh = pd.concat([sh, dsh], ignore_index=True)
    for c in ["shipped_at", "delivered_at", "rto_at"]:
        sh[c] = pd.to_datetime(sh[c]).dt.strftime("%Y-%m-%d %H:%M:%S")
    sh.sample(frac=1, random_state=SEED + 12).to_csv(RAW / "shipments.csv", index=False)

    # returns.csv
    rt = ret[["return_id", "order_id", "line_no", "sku", "return_qty", "refund_amount", "reason", "return_ts"]].copy()
    early_r = rt.sample(frac=0.003, random_state=SEED + 13).index
    rt.loc[early_r, "return_ts"] = o.set_index("order_id").order_ts.reindex(rt.order_id[early_r]).values - pd.Timedelta(days=3)
    truth["return_before_order"] = len(early_r)
    over = rt.drop(early_r).sample(frac=0.002, random_state=SEED + 14).index
    rt.loc[over, "return_qty"] = rt.return_qty[over] + 2
    truth["return_qty_exceeds_purchase"] = len(over)
    nol = rt.drop(early_r.union(over)).sample(frac=0.002, random_state=SEED + 15).index
    rt.loc[nol, "line_no"] = 9
    truth["return_unknown_line"] = len(nol)
    drt = rt.sample(frac=0.005, random_state=SEED + 16).copy()
    truth["return_duplicate_rows"] = len(drt)
    rt = pd.concat([rt, drt], ignore_index=True)
    rt["return_ts"] = pd.to_datetime(rt.return_ts).dt.strftime("%Y-%m-%d %H:%M:%S")
    rt.sample(frac=1, random_state=SEED + 17).to_csv(RAW / "returns.csv", index=False)

    # products.csv: category text variants and stale duplicate rows
    pout = prod[["sku", "product_name", "category", "subcategory", "brand", "brand_type", "unit_cost", "launch_date", "discontinued_date"]].copy()
    pout["updated_at"] = "2026-03-29 23:00:00"
    cvar = {"Cookware": ["cookware", "Cook ware"], "Kitchen Appliances": ["Kitchen Appliance", "kitchen appliances"],
            "Storage & Containers": ["Storage and Containers", "Storage & containers"], "Tableware": ["Table ware", "tableware"],
            "Home Decor": ["Home Décor", "Home decor"], "Bedding & Bath": ["Bedding and Bath", "Bedding & Bath "],
            "Cleaning": ["cleaning", "Cleaning "]}
    cv = rng.random(len(pout)) < 0.06
    pout.loc[cv, "category"] = [cvar[c][rng.integers(2)] for c in pout.category[cv]]
    truth["product_category_variants"] = int(cv.sum())
    stale = pout.sample(n=14, random_state=SEED + 18).copy()
    stale["unit_cost"] = (stale.unit_cost * 0.9).round(2)
    stale["updated_at"] = "2024-02-10 09:00:00"
    truth["product_stale_duplicate_rows"] = len(stale)
    pout = pd.concat([pout, stale], ignore_index=True)
    pout.sample(frac=1, random_state=SEED + 19).to_csv(RAW / "products.csv", index=False)

    # price_history.csv: same-day double loads (later loaded_at wins)
    pho = price_hist.copy()
    pho["loaded_at"] = pd.to_datetime(pho.effective_from) - pd.Timedelta(hours=6)
    dbl = pho[pho.reason == "list price change"].sample(n=12, random_state=SEED + 20).copy()
    dbl["list_price"] = dbl.list_price + 100
    dbl["loaded_at"] = dbl.loaded_at - pd.Timedelta(hours=1)
    truth["price_same_day_reloads"] = len(dbl)
    pho = pd.concat([pho, dbl], ignore_index=True)
    pho["loaded_at"] = pho.loaded_at.dt.strftime("%Y-%m-%d %H:%M:%S")
    pho.sort_values(["sku", "effective_from"]).to_csv(RAW / "price_history.csv", index=False)

    stores_all.to_csv(RAW / "stores.csv", index=False)
    camp.to_csv(RAW / "campaigns.csv", index=False)
    tax = []
    for cat, v in CATEGORIES.items():
        if v[1] == v[0]:
            tax.append((cat, v[0], "2017-07-01", None))
        else:
            tax += [(cat, v[0], "2017-07-01", (GST_CUT - timedelta(days=1)).isoformat()), (cat, v[1], GST_CUT.isoformat(), None)]
    pd.DataFrame(tax, columns=["category", "gst_rate", "effective_from", "effective_to"]).to_csv(RAW / "tax_rates.csv", index=False)

    # ground truth for scoring the pipeline (never read by clean.py)
    truth["order_lines_true"] = len(li)
    truth["true_net_sales_inr"] = round(float(li.net.sum() + o.shipping_fee.sum()), 2)
    truth["true_items_net_inr"] = round(float(li.net.sum()), 2)
    o[["order_id", "customer_id", "channel", "store_id", "order_ts", "status", "order_total"]].assign(
        order_ts=o.order_ts.dt.strftime("%Y-%m-%d %H:%M:%S")).to_csv(TRUTH / "orders_true.csv", index=False)
    (TRUTH / "injected.json").write_text(json.dumps(truth, indent=2))
    for f in sorted(RAW.glob("*.csv")):
        print(f"{f.name:<22} {sum(1 for _ in open(f)) - 1:>9,} rows")
    print(json.dumps(truth, indent=2))


if __name__ == "__main__":
    main()
