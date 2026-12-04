"""ONE sell price per stock for the ENTIRE open qty (rule: EXIT METHOD, rule 12 table).

Basis = ICICI Portfolio avg (already includes buy brokerage+GST+stamp+exch). Net target %
is set by the account holder per stock. Net = sale value - portfolio cost - sell costs (brokerage, STT,
exch+SEBI, GST, DP per scrip, pledge per lot) - MTF interest per lot from its buy date to
the expected exit, at the rate in force each day. Cumulative: realised net (after interest)
of lots already closed in the same cycle counts toward the target. Each lot is squared off
separately at the same price. Qty = open qty minus any residual kept for delivery.

Usage: python -m trading.targets [--config targets-config.csv] [--today YYYY-MM-DD] [--out DIR]
"""
from __future__ import annotations
import argparse, csv, datetime as dt
from pathlib import Path
from . import core
from .core import d

def cycle_lots(lots, stock):
    """Lots of `stock` in the current cycle: since the position was last flat."""
    ls = sorted([l for l in lots if l.stock == stock and l.product == "MTF"], key=lambda l: l.buy_date)
    events = []
    for l in ls:
        events.append((l.buy_date, 0, l.qty, l))
        if l.status in ("sold", "delivery") and l.sell_date:
            events.append((l.sell_date, 1, -l.qty, l))
    events.sort(key=lambda e: (e[0], e[1]))
    pos = 0; start_idx = 0
    for i, e in enumerate(events):
        pos += e[2]
        if pos == 0: start_idx = i + 1
    members = {id(e[3]) for e in events[start_idx:]}
    return [l for l in ls if id(l) in members]

def realised_net(lot, include_buy_stt=True):
    """Realised net of a closed lot AFTER all costs incl. interest (used for cumulative targets)."""
    if lot.status != "sold" or lot.sell_price is None: return 0.0
    bv = lot.buy_value; sv = lot.qty * lot.sell_price
    bc = core.total(core.buy_charges(bv, lot.buy_date, include_buy_stt))
    sc = core.total(core.sell_charges(sv, lot.sell_date, lots=1))
    it = core.lot_interest(lot, lot.sell_date)["interest"]
    return sv - bv - bc - sc - it

def solve(stock, qty, avg, net_pct, open_lots, exit_date, closed_realised=0.0, closed_cost=0.0,
          include_buy_stt=False, pledge_per_lot=core.PLEDGE_SELL_PER_LOT):
    """Return the full rule-12 row for one stock."""
    exit_date = d(exit_date)
    cost = qty * avg
    buy_stt = sum(l.buy_value for l in open_lots) * core.STT * (qty / max(sum(l.qty for l in open_lots), 1)) if include_buy_stt else 0.0
    interest = sum(core.lot_interest(l, exit_date)["interest"] for l in open_lots) * (qty / max(sum(l.qty for l in open_lots), 1))
    nlots = len(open_lots)
    target_net = net_pct / 100 * (cost + closed_cost) - closed_realised
    # sale*(1 - b - stt - ex - gst*(b+ex)) - fixed*(1+gst) = cost + buy_stt + interest + target_net
    b = core.brokerage_rate(exit_date); ex = core.EXCH + core.SEBI
    k = 1 - b - core.STT - ex - core.GST * (b + ex)
    fixed = (core.DP + pledge_per_lot * nlots) * (1 + core.GST)
    sale_needed = (cost + buy_stt + interest + target_net + fixed) / k
    price = core.ceil_tick(sale_needed / qty)
    sale = price * qty
    sc = core.sell_charges(sale, exit_date, lots=nlots, pledge_per_lot=pledge_per_lot)
    other = core.total(sc) + buy_stt
    gross = sale - cost
    net = gross - other - interest
    return dict(stock=stock, qty=qty, avg=avg, cost=cost, net_pct_set=net_pct, price=price, sale=sale,
                gross=gross, gross_pct=gross / cost * 100, interest=interest,
                brokerage=sc["brokerage"], stt=sc["stt"] + buy_stt, exch=sc["exch"], gst=sc["gst"],
                dp=sc["dp"], pledge=sc["pledge"], other=other, total_cost=other + interest,
                net=net, net_pct=net / cost * 100, closed_realised=closed_realised,
                cum_net=net + closed_realised, exit=exit_date.isoformat(), lots=nlots)

def load_config(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))

COLS = [("stock","Stock"),("qty","Qty"),("avg","Avg cost (ICICI Portfolio)"),("cost","Position cost ₹"),
        ("price","Sell price ₹"),("sale","Sale value ₹"),("gross","Gross ₹"),("gross_pct","Gross %"),
        ("interest","Interest ₹ (upper bound)"),("brokerage","Brokerage ₹"),("stt","STT ₹"),("exch","Exch+SEBI ₹"),
        ("gst","GST ₹"),("dp","DP ₹"),("pledge","Pledge ₹"),("other","Other costs ₹"),("total_cost","Total cost ₹"),
        ("net","Net ₹"),("net_pct","Net %"),("closed_realised","Closed lots realised ₹"),("cum_net","Cumulative net ₹"),
        ("net_pct_set","Net % set by account holder"),("exit","Horizon (exit by)"),("lots","Lots"),("ltp","LTP"),("away","Away from LTP %")]

def run(config_path, lots_path=None, include_buy_stt=False):
    lots = core.load_lots(lots_path)
    rows = []
    for c in load_config(config_path):
        st = c["stock"]
        cyc = cycle_lots(lots, st)
        open_l = [l for l in cyc if l.status == "open"]
        closed = [l for l in cyc if l.status == "sold"]
        if not open_l:
            print(f"SKIP {st}: no open MTF lots (sold?) - remove it from targets-config.csv"); continue
        qty = int(c["qty"]) - int(c.get("residual_keep") or 0)
        r = solve(st, qty, float(c["portfolio_avg"]), float(c["net_pct"]), open_l, c["exit_date"],
                  closed_realised=sum(realised_net(l) for l in closed),
                  closed_cost=sum(l.buy_value for l in closed), include_buy_stt=include_buy_stt)
        ltp = float(c["ltp"]) if c.get("ltp") else None
        r["ltp"] = ltp; r["away"] = (r["price"] / ltp - 1) * 100 if ltp else None
        r["approved"] = float(c["approved_price"]) if c.get("approved_price") else None
        rows.append(r)
    return rows

def totals(rows):
    t = {k: sum(r[k] for r in rows) for k in ("cost","sale","gross","interest","brokerage","stt","exch","gst","dp","pledge","other","total_cost","net","closed_realised","cum_net")}
    t.update(stock="TOTAL", gross_pct=t["gross"]/t["cost"]*100, net_pct=t["net"]/t["cost"]*100)
    return t

def write_xlsx(rows, out, title):
    from .report import table_xlsx
    cols = COLS + [("approved","Approved price ₹")]
    table_xlsx(out, [(title, cols, rows + [totals(rows)])], notes=[core.CAVEAT,
        "Basis: ICICI Portfolio avg (incl. buy brokerage/GST/stamp/exch; ICICI excludes STT). One price per stock for the full qty; each lot squared off separately at this price. Prices rounded UP to the NSE tick."])

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(core.DATA / "targets-config.csv"))
    ap.add_argument("--lots", default=None)
    ap.add_argument("--include-buy-stt", action="store_true", help="also recover the buy-side STT ICICI leaves out of the avg")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    rows = run(a.config, a.lots, a.include_buy_stt)
    print(core.CAVEAT)
    for r in rows + [totals(rows)]:
        print(f"{r['stock']:<14}{r.get('qty',''):>5} {r.get('avg') or '':>9} price {r.get('price') or '':>9} "
              f"net {r['net']:>8.0f} ({r['net_pct']:.2f}%) int {r['interest']:.0f}  approved {r.get('approved') or ''}")
    out = a.out or core.DATA.parent / "wife-account" / f"targets-{dt.date.today()}" / f"one-price-per-stock-{dt.date.today()}.xlsx"
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    write_xlsx(rows, out, "One price per stock")
    print("wrote", out)

if __name__ == "__main__":
    main()
