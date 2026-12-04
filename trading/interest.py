"""MTF interest per lot (rule 14). Caveat FIRST: result is an UPPER BOUND.

Per lot: funded = buy value x (1 - ICICI min margin %) - margin we logged as added;
calendar days from buy date to sell / delivery-conversion date (sell day not counted; open
lots run to --today); rate = plan IN FORCE on each day (core.PLAN_HISTORY); FY part = days
on/after 1-Apr-2026.

Usage: python -m trading.interest [--today YYYY-MM-DD] [--out xlsx]
"""
from __future__ import annotations
import argparse, datetime as dt
from collections import defaultdict
from . import core

def compute(lots, today):
    today = core.d(today); rows = []
    for l in lots:
        if l.product != "MTF": continue
        end = core.lot_end(l, today)
        it = core.lot_interest(l, end)
        rows.append(dict(lot_id=l.lot_id, stock=l.stock, qty=l.qty, buy_price=l.buy_price, buy_value=l.buy_value,
                         buy_date=l.buy_date.isoformat(), end=end.isoformat(), status=l.status, im_pct=l.im_pct,
                         extra_margin=l.extra_margin, funded=l.funded,
                         days_1799=it["days"].get(0.1799, 0), days_1099=it["days"].get(0.1099, 0),
                         interest=it["interest"], fy_part=it["fy_part"]))
    return rows

def per_stock(rows):
    agg = defaultdict(lambda: dict(interest=0.0, fy_part=0.0, open_interest=0.0, closed_fy=0.0, open=False))
    for r in rows:
        a = agg[r["stock"]]; a["interest"] += r["interest"]; a["fy_part"] += r["fy_part"]
        if r["status"] == "open": a["open"] = True; a["open_interest"] += r["interest"]
        else: a["closed_fy"] += r["fy_part"]
    return dict(agg)

def fy_closed_total(rows, as_closed=()):
    """FY-part interest on closed lots (+ any lot ids treated as closed, e.g. residual LIC share)."""
    return sum(r["fy_part"] for r in rows if r["status"] != "open" or r["lot_id"] in as_closed)

COLS = [("lot_id","Lot"),("stock","Stock"),("qty","Qty"),("buy_price","Buy price"),("buy_value","Buy value"),
        ("buy_date","Buy date"),("end","End date"),("status","Status"),("im_pct","ICICI IM %"),
        ("extra_margin","Margin added ₹"),("funded","Funded ₹"),("days_1799","Days @17.99%"),
        ("days_1099","Days @10.99%"),("interest","Interest ₹"),("fy_part","Of which FY26-27 ₹")]

def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--today", default=dt.date.today().isoformat())
    ap.add_argument("--lots"); ap.add_argument("--out")
    a = ap.parse_args(argv)
    print(core.CAVEAT)
    rows = compute(core.load_lots(a.lots), a.today)
    for s, v in sorted(per_stock(rows).items()):
        print(f"{s:<22} total {v['interest']:>9.2f}  FY {v['fy_part']:>9.2f}  {'open' if v['open'] else 'closed'}")
    print(f"FY26-27 interest, closed lots: {fy_closed_total(rows):.2f}")
    if a.out:
        from .report import table_xlsx
        tot = dict(lot_id="TOTAL", interest=sum(r["interest"] for r in rows), fy_part=sum(r["fy_part"] for r in rows))
        table_xlsx(a.out, [("Interest per lot", COLS, rows + [tot])], notes=[core.CAVEAT])
        print("wrote", a.out)

if __name__ == "__main__":
    main()
