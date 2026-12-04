"""9:22 AM daily re-place list (standing rule): re-place every unfilled
approved MTF sell at the SAME approved price, ONE price per stock, one Day LIMIT order
per lot (ICICI MTF square-off offers only Day/IOC). Read-only planner: it never places orders.

Checks before listing: approval signed by account holder present; approved qty == open qty in lots.csv
(else STOP: a fill or new lot happened, re-price via targets.py and get a new approval); the
approved price is >= the price targets.py needs today at the approved net % (else WARN: the
hold ran long, interest grew; recompute per EXIT METHOD); tick-valid price.

Usage: python -m trading.replace [--date YYYY-MM-DD]
"""
from __future__ import annotations
import argparse, csv, datetime as dt
from . import core

def _approver():
    try: return (core.DATA / "approver.txt").read_text().strip().lower()
    except FileNotFoundError: return ""
APPROVER = _approver()

def load(path=None):
    with open(path or core.DATA / "approved-sells.csv", newline="", encoding="utf-8") as f: return list(csv.DictReader(f))

def plan(approved, lots, cfg=None):
    cfg = {c["stock"]: c for c in (cfg or [])}
    out = []
    for a in approved:
        st = a["stock"]; price = float(a["price"])
        op = [l for l in lots if l.stock == st and l.status == "open" and l.product == "MTF"]
        oq = sum(l.qty for l in op); issues = []
        if not APPROVER or not a.get("approved_by", "").strip().lower().startswith(APPROVER): issues.append("STOP: no account holder signature")
        if oq == 0: issues.append("SKIP: no open qty (filled/sold) - remove from approved-sells.csv"); 
        elif oq != int(a["qty"]): issues.append(f"STOP: open qty {oq} != approved {a['qty']} - re-price + new approval")
        if abs(core.ceil_tick(price) - price) > 1e-9: issues.append("STOP: price not on NSE tick")
        if st in cfg and op:
            from .targets import solve
            c = cfg[st]
            need = solve(st, oq, float(c["portfolio_avg"]), float(c["net_pct"]), op, c["exit_date"])["price"]
            if price < need: issues.append(f"WARN: approved {price} < {need} needed for {c['net_pct']}% net by {c['exit_date']}")
        for l in op:
            out.append(dict(stock=st, icici_code=l.icici_code, lot=l.lot_id, qty=l.qty, buy_date=l.buy_date.isoformat(),
                            price=price, order="MTF > Open Positions > Sell (Square Off) > Day LIMIT", issues="; ".join(issues)))
        if not op: out.append(dict(stock=st, icici_code=a["icici_code"], lot="-", qty=0, price=price, order="-", issues="; ".join(issues)))
    return out

def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--approved"); ap.add_argument("--lots"); ap.parse_args(argv)
    from .targets import load_config
    try: cfg = load_config(core.DATA / "targets-config.csv")
    except FileNotFoundError: cfg = []
    rows = plan(load(), core.load_lots(), cfg)
    print("9:22 RE-PLACE (same approved prices; one Day LIMIT per lot; NEVER a stop-loss). Close any ICICI popup first.")
    for r in rows:
        print(f"{r['stock']:<13}{r['icici_code']:<8}{r['lot']:<11}{r['qty']:>5} @ {r['price']:<9} {r['issues']}")
    print("After placing: log each order no. in wife-account/order-log.xlsx; read the SquareOff expiry from the Sell link onclick.")

if __name__ == "__main__":
    main()
