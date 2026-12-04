"""Square-off trigger monitoring (TRIGGER MONITORING + SIZING + no-stop-loss rules).

PRIMARY metric = gap between CURRENT PRICE and ICICI's trigger, exactly as ICICI shows it
(one trigger per stock across all lots). Default buffer 6% (per-stock override in
positions.csv). Gap < buffer -> top-up needed to restore it. No cap on cumulative top-ups;
the account holder decides; cumulative top-ups per stock are shown. Also: loss at -10/-20%, margin to move
the trigger to 15/20/25% below LTP, available funds. NEVER a stop-loss.

Trigger sensitivity K: trigger = K x funded / qty, so adding margin M lowers the trigger by
K x M / qty. K = 1.37 calibrated on the first real Add Margin (trigger moved by K x margin / qty;
equals ICICI squaring off at ~27% equity). The old inferred 1.5 is kept as K_OLD for reference.

Usage: python -m trading.triggers [--positions CSV] [--out DIR]
"""
from __future__ import annotations
import argparse, csv, datetime as dt
from collections import defaultdict
from . import core

K = 1.37
K_OLD = 1.5
DEFAULT_BUFFER = 6.0
MOVE_TO = (15, 20, 25)

def load_positions(path=None):
    with open(path or core.DATA / "positions.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))

def load_topups(path=None):
    agg = defaultdict(float)
    try:
        with open(path or core.DATA / "topups.csv", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f): agg[r["stock"]] += float(r["amount"])
    except FileNotFoundError: pass
    return agg

def load_funds(path=None):
    out = {}
    try:
        with open(path or core.DATA / "funds.csv", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f): out[r["item"]] = (float(r["value"]) if r["value"] else None, r["source"], r["as_of"])
    except FileNotFoundError: pass
    return out

def margin_to_trigger(qty, trig_now, trig_target, k=K):
    return max(0.0, qty * (trig_now - trig_target) / k)

def analyse(positions, lots, topups=None, k=K):
    topups = topups or {}
    rows = []
    for p in positions:
        if p.get("product") != "MTF" or (p.get("exclude") or "").lower() == "yes": continue
        st = p["stock"]; qty = int(p["qty"]); ltp = float(p["ltp"])
        open_l = [l for l in lots if l.stock == st and l.status == "open" and l.product == "MTF"]
        funded = sum(l.funded for l in open_l)
        if p.get("icici_trigger"):
            trig = float(p["icici_trigger"]); src = "ICICI"
        else:
            trig = k * funded / qty if qty else 0; src = "EST (K x funded/qty) - read ICICI"
        buf = float(p.get("buffer_pct") or DEFAULT_BUFFER)
        gap = (ltp - trig) / ltp * 100
        need = margin_to_trigger(qty, trig, (1 - buf / 100) * ltp, k)
        mv = qty * ltp
        r = dict(stock=st, qty=qty, ltp=ltp, trigger=trig, trigger_src=src, gap_pct=gap, buffer_pct=buf,
                 status="TOP-UP" if gap < buf else "OK", topup_needed=need,
                 cum_topups=topups.get(st, 0.0) or sum(l.extra_margin for l in open_l),
                 mv=mv, loss_10=mv * 0.10, loss_20=mv * 0.20, funded=funded)
        for x in MOVE_TO:
            r[f"m{x}"] = margin_to_trigger(qty, trig, (1 - x / 100) * ltp, k)
        rows.append(r)
    rows.sort(key=lambda r: r["gap_pct"])
    return rows

COLS = [("stock","Stock"),("qty","Qty"),("ltp","LTP"),("trigger","ICICI trigger ₹"),("trigger_src","Trigger source"),
        ("gap_pct","Gap to trigger %"),("buffer_pct","Buffer %"),("status","Status"),("topup_needed","Top-up to restore buffer ₹"),
        ("cum_topups","Cumulative top-ups ₹"),("mv","Market value ₹"),("loss_10","Loss at −10% ₹"),("loss_20","Loss at −20% ₹"),
        ("m15","Margin → trigger −15% ₹"),("m20","Margin → trigger −20% ₹"),("m25","Margin → trigger −25% ₹")]

def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--positions"); ap.add_argument("--lots"); ap.add_argument("--out")
    a = ap.parse_args(argv)
    rows = analyse(load_positions(a.positions), core.load_lots(a.lots), load_topups())
    funds = load_funds()
    cl = funds.get("cash_limit", (None, "", ""))
    print(f"Available funds (cash limit): {cl[0]} [{cl[1]} {cl[2]}]   No stop-losses: risk = sizing + margin top-ups.")
    for r in rows:
        print(f"{r['stock']:<14} LTP {r['ltp']:>9.2f} trig {r['trigger']:>9.2f} ({r['trigger_src'][:5]}) gap {r['gap_pct']:5.1f}% "
              f"{r['status']:<6} need {r['topup_needed']:>7.0f}  -15/-20/-25%: {r['m15']:.0f}/{r['m20']:.0f}/{r['m25']:.0f}")
    if a.out:
        from .report import table_xlsx
        table_xlsx(a.out, [("Trigger gaps", COLS, rows)], notes=[
            f"Available funds: cash limit {cl[0]} ({cl[1]}, {cl[2]}).",
            f"Trigger sensitivity K={K} (first real Add Margin). Margin to move trigger = qty x (trigger now - target) / K.",
            "Gap = (LTP - ICICI trigger) / LTP. EST triggers must be replaced with ICICI's figure before acting.",
            "No stop-loss orders on MTF, ever. Top-ups need the account holder's signed approval."])
        print("wrote", a.out)

if __name__ == "__main__":
    main()
