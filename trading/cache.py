"""Field-level data cache for the screen: slow data monthly, prices daily (no browser).

Field groups and how often each refreshes:
  fund   sales/PAT TTM + prev, borrowings, reserves, lender flag, basis, mcap   MONTHLY (Screener scrape, browser)
  own    promoter, public, FII+DII                                            MONTHLY (Screener scrape)
  pledge promoter pledge % (NSE Pledged Data / SHP XBRL)                      MONTHLY
  price  price, 52w high/low, avg traded Rs lakh/day                          DAILY (NSE bhavcopy tools)
Every field group carries its own as-of time in `_asof`; screen.run refuses stale groups
(price older than the last completed trading session / 18 h, everything else > 35 days).

Commands (cache = trading-data/cache/universe.json):
  seed     --raw scrape.json [--pledge pledge.json]   monthly: load a full Screener scrape (+ pledge {sym: %})
  pledge   --file pledge.json [--asof ISO]            monthly: pledge {sym: % or null}
  symbols                                             daily: list the symbols that need a price today
                                                      (pass every non-price rule + held stocks), in 50s
  prices   --quotes q.json [--asof ISO]               daily: roll NSE get_bulk_quote rows into the cache
       52w high/low roll forward with today's high/low (monthly scrape resets them; an extreme that ages
       out of the 52-week window lingers until then). Avg traded value rolls as a 30-session mean:
       new = old + (close x volume / 1e5 - old) / 30.
"""
from __future__ import annotations
import argparse, datetime as dt, json
from pathlib import Path
from . import core

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CACHE = core.DATA / "cache" / "universe.json"
GROUPS = {
    "fund": ["basis", "mcap", "sector", "sales_ttm", "sales_ttm_prev", "pat_ttm", "pat_ttm_prev", "borrowings", "reserves", "is_lender", "is_etf",
             "eq", "cash", "inv", "int4", "pbt4", "fin"],
    "own": ["promoter", "public", "fii_dii"],
    "pledge": ["pledge", "pledge_prev", "pledge_shp"],
    "price": ["price", "high52", "low52", "avg_traded_lakh"],
}
MAX_AGE = {"fund": dt.timedelta(days=35), "own": dt.timedelta(days=35), "pledge": dt.timedelta(days=35)}
LIQ_N = 30

def now_ist(): return dt.datetime.now(IST)

def load(path=CACHE):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"stocks": {}}

def save(c, path=CACHE):
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(c, indent=0), encoding="utf-8")

def seed(c, raw, asof=None, pledge=None):
    asof = asof or raw.get("_meta", {}).get("scraped_at") or now_ist().isoformat()
    for s in raw["stocks"]:
        e = c["stocks"].setdefault(s["symbol"], {"_asof": {}})
        for g in ("fund", "own", "price"):
            for k in GROUPS[g]:
                if k in s: e[k] = s[k]
            e["_asof"][g] = asof
        if s.get("pledge") is not None: e["pledge"] = s["pledge"]; e["_asof"]["pledge"] = asof
    if pledge: set_pledge(c, pledge, asof)
    c["_meta"] = dict(c.get("_meta", {}), scraped_at=asof, price_basis=raw.get("_meta", {}).get("price_basis", ""))
    for k in ("pledge_source", "note"):
        if raw.get("_meta", {}).get(k): c["_meta"][k] = raw["_meta"][k]
    return c

def set_pledge(c, pledge, asof=None):
    asof = asof or now_ist().isoformat()
    for sym, v in pledge.items():
        e = c["stocks"].setdefault(sym, {"_asof": {}})
        if isinstance(v, dict): e.update({k: v.get(k) for k in GROUPS["pledge"] if k in v}); v = v.get("pledge")
        else: e["pledge"] = v
        e["_asof"]["pledge"] = asof if v is not None else None
    return c

def roll_prices(c, quotes, asof=None):
    """quotes: list of NSE get_bulk_quote rows {symbol, close, high, low, volume, date}."""
    n = 0
    for q in quotes:
        e = c["stocks"].get(q.get("symbol"))
        if not e or q.get("close") is None: continue
        when = asof or (q["date"] + "T15:30:00+05:30" if q.get("date") else now_ist().isoformat())
        e["price"] = q["close"]
        if q.get("high") is not None: e["high52"] = max(e.get("high52") or q["high"], q["high"])
        if q.get("low") is not None: e["low52"] = min(e.get("low52") or q["low"], q["low"])
        if q.get("volume") is not None:
            tv = q["close"] * q["volume"] / 1e5; old = e.get("avg_traded_lakh")
            e["avg_traded_lakh"] = round(tv if old is None else old + (tv - old) / LIQ_N, 1)
        e["_asof"]["price"] = when; n += 1
    return n

def last_close(now):
    """Most recent completed NSE session close (weekdays 15:30 IST; exchange holidays not known)."""
    d = now.astimezone(IST)
    t = d.replace(hour=15, minute=30, second=0, microsecond=0)
    if d < t: t -= dt.timedelta(days=1)
    while t.weekday() >= 5: t -= dt.timedelta(days=1)
    return t

def stale(group, asof, now, max_price_h=18):
    """Return a reason string if the group's as-of time is too old, else None."""
    if not asof: return "never fetched"
    a = dt.datetime.fromisoformat(asof)
    if group == "price":
        if a >= last_close(now) or (now - a) <= dt.timedelta(hours=max_price_h): return None
        return f"{(now - a).total_seconds() / 3600:.0f} h old (needs last session close)"
    return f"{(now - a).days} days old (> {MAX_AGE[group].days})" if now - a > MAX_AGE[group] else None

def to_stocks(c):
    out = []
    for sym, e in c["stocks"].items():
        s = {k: v for k, v in e.items() if k != "_asof"}; s["symbol"] = sym; s["_asof"] = dict(e.get("_asof", {}))
        out.append(s)
    return out

def ages(stocks, now, syms=None):
    """Per field group: (oldest, newest) as-of among the given symbols."""
    res = {}
    for g in GROUPS:
        ts = [dt.datetime.fromisoformat(s["_asof"][g]) for s in stocks if (syms is None or s["symbol"] in syms) and s.get("_asof", {}).get(g)]
        res[g] = (min(ts), max(ts)) if ts else (None, None)
    return res

def age_lines(ag, now):
    lab = {"fund": "Fundamentals (sales, PAT, debt)", "own": "Ownership (promoter/public)", "pledge": "Pledge (NSE filings)",
           "price": "Price, 52w range, liquidity"}
    out = []
    for g, (lo, hi) in ag.items():
        if lo is None: out.append(f"{lab[g]}: NOT AVAILABLE"); continue
        h = (now - lo).total_seconds() / 3600
        age = f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"
        out.append(f"{lab[g]}: as of {lo.astimezone(IST):%d %b %Y %H:%M} IST ({age} old)" + ("" if hi == lo else f" to {hi.astimezone(IST):%d %b %H:%M}"))
    return out

def needs_price(c, icici, positions):
    """Symbols that pass every non-price rule (so a price decides them) plus held stocks."""
    from . import screen
    held = {p["nse_symbol"] for p in positions if int(p.get("qty") or 0) > 0}
    out = []
    for s in to_stocks(c):
        sym = s["symbol"]
        if sym in held: out.append(sym); continue
        if sym not in icici or icici[sym]["im"] > screen.P["im_max"] or s.get("is_etf"): continue
        if s.get("promoter") is None: continue
        if not screen.checks(screen.derive(dict(s, price=s.get("price") or 1, low52=s.get("low52") or 1, high52=s.get("high52") or 1))):
            out.append(sym)
    return sorted(set(out))

def main(argv=None):
    from . import screen, triggers
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["seed", "pledge", "symbols", "prices"])
    ap.add_argument("--cache", default=str(CACHE)); ap.add_argument("--raw"); ap.add_argument("--pledge"); ap.add_argument("--file")
    ap.add_argument("--quotes"); ap.add_argument("--asof")
    ap.add_argument("--icici", default=str(core.DATA.parent / "broker-mtf" / "icici-mtf-eligible-2026-11-24.xlsx"))
    a = ap.parse_args(argv); c = load(a.cache)
    if a.cmd == "seed":
        seed(c, json.load(open(a.raw, encoding="utf-8")), a.asof, json.load(open(a.pledge)) if a.pledge else None); save(c, a.cache)
        print(f"seeded {len(c['stocks'])} symbols")
    elif a.cmd == "pledge":
        set_pledge(c, json.load(open(a.file)), a.asof); save(c, a.cache); print("pledge updated")
    elif a.cmd == "symbols":
        syms = needs_price(c, screen.load_icici(a.icici), triggers.load_positions())
        print(len(syms)); [print(json.dumps(syms[i:i + 50])) for i in range(0, len(syms), 50)]
    else:
        q = json.load(open(a.quotes)); q = q.get("data", q) if isinstance(q, dict) else q
        n = roll_prices(c, q, a.asof); save(c, a.cache); print(f"prices rolled for {n} symbols")

if __name__ == "__main__":
    main()
