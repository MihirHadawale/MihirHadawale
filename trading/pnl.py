"""P&L in the rule-13 format + visual dashboard (REPORTING METHOD rules 1-13).

Open table: ONE row per STOCK (lots combined). CUMULATIVE avg = (buy cost of open lots -
realised net ex-interest of lots already closed in the same cycle) / open qty. Net is after
ALL costs except interest (brokerage both sides, STT both sides, stamp, exch+SEBI, GST, DP,
pledge); interest is a SEPARATE column; totals row. Stocks flagged exclude=yes (delivery holdings) are EXCLUDED.

FY realised table: ICICI Capital Gain figures (source of truth) + the costs ICICI's report
leaves out (STT; DP/pledge) shown as an explicit adjustment, then interest (upper bound).

Dashboard: allocation pie, P&L per stock, trigger gaps, monthly realised, funds/leverage ->
PNG + xlsx + PDF in /mnt/project-files/wife-account/report-<date>/.

Usage: python -m trading.pnl [--today YYYY-MM-DD] [--out DIR]
"""
from __future__ import annotations
import argparse, csv, datetime as dt
from collections import defaultdict
from pathlib import Path
from . import core, interest, triggers
from .targets import cycle_lots

EXCLUDE: set = set()   # plus positions.csv exclude=yes; hide only, never delete on ICICI

def lot_realised_ex_int(l):
    """Realised net ex-interest of a closed lot from our own cost model (all costs incl. STT/DP/pledge)."""
    if l.status != "sold" or l.sell_price is None: return None
    bv = l.buy_value; sv = l.qty * l.sell_price
    return sv - bv - core.total(core.buy_charges(bv, l.buy_date)) - core.total(core.sell_charges(sv, l.sell_date))

def open_table(positions, lots, today):
    rows = []
    for p in positions:
        st = p["stock"]
        if st in EXCLUDE or (p.get("exclude") or "").lower() == "yes" or p.get("product") != "MTF": continue
        qty = int(p["qty"]); ltp = float(p["ltp"])
        cyc = cycle_lots(lots, st)
        op = [l for l in cyc if l.status == "open"]; cl = [l for l in cyc if l.status == "sold"]
        open_cost = sum(l.buy_value for l in op)
        realised = sum((lot_realised_ex_int(l) or 0) for l in cl)
        cum_avg = (open_cost - realised) / qty
        mv = qty * ltp
        bc = sum(core.total(core.buy_charges(l.buy_value, l.buy_date)) for l in op)
        sc = core.total(core.sell_charges(mv, today, lots=len(op)))
        net = mv - open_cost - bc - sc
        it_open = sum(core.lot_interest(l, today)["interest"] for l in op)
        it_closed = sum(core.lot_interest(l, l.sell_date)["interest"] for l in cl)
        rows.append(dict(stock=st, qty=qty, icici_avg=float(p["portfolio_avg"]), cum_avg=cum_avg, ltp=ltp,
                         cost=open_cost, mv=mv, gross=mv - open_cost, costs=bc + sc, net=net,
                         net_pct=net / open_cost * 100, realised=realised, cum_net=net + realised,
                         interest=it_open + it_closed, after_int=net + realised - it_open - it_closed,
                         ltp_time=p.get("ltp_time", "")))
    t = {k: sum(r[k] for r in rows) for k in ("cost", "mv", "gross", "costs", "net", "realised", "cum_net", "interest", "after_int")}
    t.update(stock="TOTAL", net_pct=t["net"] / t["cost"] * 100 if t["cost"] else 0)
    return rows, t

def load_cg(path=None):
    with open(path or core.DATA / "icici-cg-FY2026-27.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))

def realised_table(cg, lots, today):
    it = interest.per_stock(interest.compute(lots, today))
    rows = []
    for c in cg:
        st = c["stock"]; sv = float(c["sale_value"]); bv = float(c["buy_value"])
        if c["exp_includes_stt"] == "no":
            stt = (sv + bv) * core.STT
            n_sell_days = len({l.sell_date for l in lots if l.stock == st and l.status == "sold" and l.sell_date and l.sell_date >= core.FY_START})
            n_lots = len([l for l in lots if l.stock == st and l.status == "sold" and l.sell_date and l.sell_date >= core.FY_START])
            dp_pl = (core.DP * max(n_sell_days, 1) + core.PLEDGE_MTF * 2 * max(n_lots, 1)) * (1 + core.GST)
        elif c["exp_includes_stt"] == "intraday":
            stt = sv * core.STT_INTRADAY_SELL; dp_pl = 0.0
        else:
            stt = 0.0; dp_pl = 0.0
        key = st.replace(" intraday", "")
        fy_int = it.get(key, {}).get("closed_fy", 0.0) if "intraday" not in st else 0.0
        net_icici = float(c["net_icici"])
        rows.append(dict(stock=st, qty=int(c["qty_sold"]), sale=sv, buy=bv, net_icici=net_icici,
                         stt_adj=-stt, dp_pledge_adj=-dp_pl, net_all=net_icici - stt - dp_pl,
                         interest=fy_int, after_int=net_icici - stt - dp_pl - fy_int, source=c["source"]))
    t = {k: sum(r[k] for r in rows) for k in ("sale", "buy", "net_icici", "stt_adj", "dp_pledge_adj", "net_all", "interest", "after_int")}
    t["stock"] = "TOTAL"
    return rows, t

def monthly_realised(lots):
    m = defaultdict(float)
    for l in lots:
        v = lot_realised_ex_int(l)
        if v is not None and l.sell_date >= core.FY_START:
            m[l.sell_date.strftime("%Y-%m")] += v - core.lot_interest(l, l.sell_date)["interest"]
    return dict(sorted(m.items()))

OPEN_COLS = [("stock","Stock"),("qty","Open qty"),("icici_avg","ICICI Portfolio avg"),("cum_avg","Cumulative avg (incl. closed lots)"),
             ("ltp","LTP"),("cost","Cost ₹"),("mv","Market value ₹"),("gross","Gross ₹"),("costs","Costs ex-interest ₹"),
             ("net","Net ex-int ₹"),("net_pct","Net ex-int %"),("realised","Realised closed lots in cycle ₹"),
             ("cum_net","Cumulative net ex-int ₹"),("interest","Interest accrued ₹ (upper bound)"),("after_int","Net after interest ₹"),("ltp_time","LTP time")]
REAL_COLS = [("stock","Stock"),("qty","Qty sold"),("sale","Sale value ₹"),("buy","Buy value ₹"),("net_icici","Net per ICICI CG ₹"),
             ("stt_adj","STT not in ICICI CG ₹"),("dp_pledge_adj","DP+pledge not in CG ₹ (est)"),("net_all","Net all costs ex-int ₹"),
             ("interest","Interest FY ₹ (upper bound)"),("after_int","Net after interest ₹"),("source","Source")]

def dashboard(outdir, open_rows, open_tot, real_rows, real_tot, trig_rows, monthly, funds):
    from . import report as R
    outdir = Path(outdir); outdir.mkdir(parents=True, exist_ok=True); p = []
    p.append(R.table_png(outdir / "1-open-pnl.png", "Open MTF P&L per stock (ex-Reliance)", OPEN_COLS[:-1], open_rows + [open_tot],
                         note=core.CAVEAT))
    p.append(R.pie_png(outdir / "2-allocation.png", "Allocation by market value (concentration = MV ÷ total MTF MV)",
                       [r["stock"] for r in open_rows], [r["mv"] for r in open_rows]))
    p.append(R.bar_png(outdir / "3-pnl-per-stock.png", "Cumulative net ex-interest ₹ per stock", [r["stock"] for r in open_rows],
                       [r["cum_net"] for r in open_rows]))
    p.append(R.bar_png(outdir / "4-trigger-gap.png", "Gap to ICICI square-off trigger %", [r["stock"] for r in trig_rows],
                       [r["gap_pct"] for r in trig_rows], ref=6, ref_label="6% buffer",
                       colors=["#C62828" if r["status"] != "OK" else "#2E7D32" for r in trig_rows]))
    if monthly:
        p.append(R.bar_png(outdir / "5-monthly-realised.png", "Realised net after interest by sell month (our cost model)",
                           list(monthly), list(monthly.values())))
    p.append(R.table_png(outdir / "6-realised-fy.png", "FY26-27 realised: ICICI CG + costs it omits", REAL_COLS[:-1], real_rows + [real_tot]))
    fl = [(k, v[0]) for k, v in funds.items() if v[0] is not None]
    mtf_mv = open_tot["mv"]; margin = funds.get("isec_margin", (None,))[0]
    if margin: fl.append(("MTF MV", mtf_mv)); fl.append((f"Leverage x{mtf_mv / margin:.2f}", 0))
    p.append(R.bar_png(outdir / "7-funds.png", "Funds and leverage (ICICI, see xlsx for sources)", [a for a, _ in fl], [b for _, b in fl],
                       colors=["#1F3864"] * len(fl)))
    R.pngs_to_pdf(outdir / "report.pdf", p)
    return p

def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--today", default=dt.date.today().isoformat()); ap.add_argument("--out")
    a = ap.parse_args(argv); today = core.d(a.today)
    lots = core.load_lots(); pos = triggers.load_positions(); funds = triggers.load_funds()
    orow, otot = open_table(pos, lots, today)
    rrow, rtot = realised_table(load_cg(), lots, today)
    trow = triggers.analyse(pos, lots, triggers.load_topups())
    mon = monthly_realised(lots)
    print(core.CAVEAT, "\nExcluded: positions.csv exclude=yes.")
    for r in orow + [otot]:
        print(f"{r['stock']:<14} net ex-int {r['net']:>9.0f}  cum {r['cum_net']:>9.0f}  int {r['interest']:>7.0f}  after {r['after_int']:>9.0f}")
    print(f"FY realised: ICICI {rtot['net_icici']:.0f}  all-costs {rtot['net_all']:.0f}  interest {rtot['interest']:.0f}  after {rtot['after_int']:.0f}")
    out = Path(a.out or core.DATA.parent / "wife-account" / f"report-{today}")
    from .report import table_xlsx
    fund_rows = [dict(item=k, value=v[0], source=v[1], as_of=v[2]) for k, v in funds.items()]
    table_xlsx(out / f"pnl-{today}.xlsx", [("Open P&L per stock", OPEN_COLS, orow + [otot]),
                                           ("Realised FY26-27", REAL_COLS, rrow + [rtot]),
                                           ("Trigger gaps", triggers.COLS, trow),
                                           ("Funds", [("item","Item"),("value","₹"),("source","Source"),("as_of","As of")], fund_rows)],
               notes=[core.CAVEAT, "Excluded stocks (delivery holdings) are left out of all MTF tables .",
                      "Cumulative avg = (buy cost of open lots - realised net ex-int of closed lots in the cycle) / open qty.",
                      "ICICI Capital Gain 'exp' columns exclude STT (sell exp = 0.1216% = brokerage+GST+exch only), so STT is deducted explicitly. DP/pledge adjustment is an estimate."])
    dashboard(out, orow, otot, rrow, rtot, trow, mon, funds)
    print("wrote", out)

if __name__ == "__main__":
    main()
