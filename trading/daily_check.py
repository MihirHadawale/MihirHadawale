"""3:00 PM IST daily check (read-only; Mon-Fri trading days). Uses positions.csv refreshed
from ICICI (LTP + ICICI trigger per stock), funds.csv, lots.csv, approved-sells.csv.
Reports: available funds (full picture), trigger gaps < buffer + top-up needed, fast movers
(~3.5% net within 1-2 days -> early-exit candidate for the account holder), positions at/through the approved
target, 4% NET ALERT (cumulative, all costs, after interest) -> appended to alerts-log.csv,
interest accrued (upper bound). Never sells, never places stops.

Usage: python -m trading.daily_check [--today YYYY-MM-DD] [--no-log]
"""
from __future__ import annotations
import argparse, csv, datetime as dt
from . import core, triggers, pnl, replace

FAST_NET = 3.5; FAST_DAYS = 2; ALERT_NET = 4.0

def check(today, positions, lots, funds, approved):
    orow, otot = pnl.open_table(positions, lots, today)
    trow = triggers.analyse(positions, lots, triggers.load_topups())
    appr = {a["stock"]: float(a["price"]) for a in approved}
    fast, at_tgt, alerts = [], [], []
    for r in orow:
        st = r["stock"]
        pct_after = r["after_int"] / r["cost"] * 100
        newest = max((l.buy_date for l in lots if l.stock == st and l.status == "open"), default=today)
        if (today - newest).days <= FAST_DAYS and r["net_pct"] >= FAST_NET: fast.append((st, r["net_pct"], (today - newest).days))
        if st in appr and r["ltp"] >= appr[st]: at_tgt.append((st, r["ltp"], appr[st]))
        if pct_after >= ALERT_NET: alerts.append((st, r["ltp"], r["after_int"], pct_after))
    return dict(open=orow, tot=otot, trig=trow, fast=fast, at_target=at_tgt, alerts=alerts, funds=funds)

def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--today", default=dt.date.today().isoformat()); ap.add_argument("--no-log", action="store_true")
    a = ap.parse_args(argv); today = core.d(a.today)
    res = check(today, triggers.load_positions(), core.load_lots(), triggers.load_funds(), replace.load())
    print(f"DAILY CHECK {today} 3:00 PM IST (read-only). {core.CAVEAT}")
    print("FUNDS:", "; ".join(f"{k} {v[0]} [{v[1]} {v[2]}]" for k, v in res["funds"].items()))
    print("TRIGGERS (gap < buffer):")
    for r in res["trig"]:
        if r["status"] != "OK": print(f"  {r['stock']}: gap {r['gap_pct']:.1f}% < {r['buffer_pct']}% -> top-up ₹{r['topup_needed']:.0f} (cum top-ups ₹{r['cum_topups']:.0f}; {r['trigger_src']})")
    print("FAST MOVERS (early-exit candidates, the account holder decides):", res["fast"] or "none")
    print("AT/THROUGH APPROVED TARGET:", res["at_target"] or "none")
    print("4% NET ALERTS:", res["alerts"] or "none")
    t = res["tot"]; print(f"OPEN (ex-Reliance): net ex-int ₹{t['net']:.0f}, interest accrued ₹{t['interest']:.0f}, after ₹{t['after_int']:.0f}")
    if res["alerts"] and not a.no_log:
        with open(core.DATA.parent / "wife-account" / "alerts-log.csv", "a", newline="") as f:
            w = csv.writer(f)
            for st, ltp, net, pct in res["alerts"]: w.writerow([today, dt.datetime.now().strftime("%H:%M"), st, ltp, round(net), round(pct, 2), "pending: thread+gmail+calendar"])

if __name__ == "__main__":
    main()
