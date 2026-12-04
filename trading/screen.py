"""NEW-POSITION SCREEN on the FULL ICICI MTF universe (every run; never a narrowed pool).

Inputs (all in /mnt/project-files/trading-data unless overridden):
  --icici   ICICI MTF stock list xlsx (sheet 'MTF funded': NSE symbol, MTF IM %, 2nd value)
  --raw     today's Screener scrape JSON (trading/screener_scrape.js output; one object per symbol)
  --reasons fall-reasons.csv: symbol,reason,call,source,date  (call starts KEEP/KEEP-CAUTIOUS/DRIFT/CAUTION/REJECT)
  positions.csv (held stocks), funds.csv (available funds)
The raw file's scrape time is printed and stored; the script REFUSES data older than --max-age-h
(default 18 h) so stale data can't be reused silently.

Funnel (counts at each stage): ICICI MTF-funded -> own funds (IM %) <= 40% -> scanned (non-ETF)
-> price data -> shareholding data -> promoter >= 50 & public <= 21 & pledge <= 10.5% of promoter shares (10% + 0.5% tolerance) and not rising vs last quarter (flagged when >= 0.1%) -> banks/NBFCs out -> debt/equity
<= 0.5 (lenders fail) -> TTM sales and PAT >= -2% YoY and PAT > 0 -> within 20% of 52w low ->
liquidity >= Rs 25 lakh/day -> fall reason not REJECT. EVERY dip-passer must carry a fall
reason; unclassified names are listed and the run is marked INCOMPLETE. MF/FII % is shown,
never filtered. Held stocks are marked (add-on only) and re-screened in 'Held review'.
Leg-1 table per SIZING RULE: Rs 25k own funds = leg 1 Rs 10k + leg 2 Rs 10k + Rs 5k reserve;
qty = floor(10,000 / (price x IM %)). No stop-loss column, ever.

Usage: python -m trading.screen --raw R.json [--reasons CSV] [--out DIR] [--net-pct 5]
"""
from __future__ import annotations
import argparse, csv, datetime as dt, json, math
from pathlib import Path
import openpyxl
from . import core, triggers

P = dict(im_max=42.0, promoter_min=50.0, public_max=21.0, pledge_max=10.5, pledge_flag=0.1, de_max=0.55, icr_min=3.0, fortress=1.4,
         growth_min=-2.0, dip_max=20.0, liq_min_lakh=25.0, leg_funds=10000.0, reserve=5000.0,
         leg2_drop=7.0, horizon_days=60, net_pct=5.0, K=triggers.K)
TIER = {"KEEP": 0, "KEEP-CAUTIOUS": 1, "DRIFT": 2, "CAUTION": 3, "UNCLASSIFIED": 4, "REJECT": 9}

def tier(call):
    c = (call or "UNCLASSIFIED").upper()
    for k in ("KEEP-CAUTIOUS", "KEEP", "DRIFT", "CAUTION", "REJECT"):
        if c.startswith(k): return k
    return "UNCLASSIFIED"

def load_icici(path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True); ws = wb["MTF funded"]
    out = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        if r[1] and r[5] is not None and r[1] not in out:
            out[r[1]] = dict(icici_code=r[0], company=r[3], im=float(r[5]), second=float(r[6] or 0))
    return out

def load_reasons(path):
    try:
        with open(path, newline="", encoding="utf-8") as f: return {r["symbol"]: r for r in csv.DictReader(f)}
    except FileNotFoundError: return {}

def yoy(cur, prev):
    if cur is None or prev in (None, 0): return None
    return (cur - prev) / abs(prev) * 100

def derive(s):
    s = dict(s)
    s["pct_above_low"] = (s["price"] / s["low52"] - 1) * 100 if s.get("price") and s.get("low52") else None
    s["pct_off_high"] = (1 - s["price"] / s["high52"]) * 100 if s.get("price") and s.get("high52") else None
    s["sales_yoy"] = yoy(s.get("sales_ttm"), s.get("sales_ttm_prev"))
    s["pat_yoy"] = yoy(s.get("pat_ttm"), s.get("pat_ttm_prev"))
    s["lender"] = bool(s.get("is_lender") or s.get("fin"))          # banks / NBFCs / HFCs: excluded from the screen
    b, eq = s.get("borrowings"), (s.get("eq") or 0) + (s.get("reserves") or 0)
    s["de"] = None if b is None or s.get("eq") is None else (b / eq if eq > 0 else 99.0)          # debt / (equity capital + reserves)
    i4, p4 = s.get("int4"), s.get("pbt4")
    s["debt_free"] = b is not None and b <= 0
    s["icr"] = None if p4 is None else ((p4 + (i4 or 0)) / i4 if i4 and i4 > 0 else float("inf"))  # EBIT / interest, TTM; no interest = pass
    c = s.get("cash")
    s["cash_debt"] = None if c is None or b is None else (c / b if b > 0 else float("inf"))
    s["bs_mark"] = ("" if s["cash_debt"] is None else "GREEN fortress (cash >= 1.4x debt)" if s["cash_debt"] >= P["fortress"]
                    else "net cash (cash >= debt)" if s["cash_debt"] >= 1 else "")
    return s

def pledge_fails(s):
    """Pledge (% of promoter shares): <= 10.5% (10% + 0.5% tolerance) passes, but at/above 0.1% it must be flat or falling vs the
    previous quarter (SHP XBRL, same source both quarters); an unknown trend fails."""
    if s.get("pledge") in (None, ""): return []
    p = float(s["pledge"])
    if p > P["pledge_max"]: return [f"pledge {p}% > {P['pledge_max']:g}%"]
    if p < P["pledge_flag"]: return []
    prev, cur = s.get("pledge_prev"), s.get("pledge_shp", p)
    if prev is None: return [f"pledge {p}%: previous-quarter trend unverified"]
    return [f"pledge rising {prev}% -> {cur}%"] if float(cur) > float(prev) else []

def pledge_txt(s):
    v = s.get("pledge")
    if v in (None, ""): return "UNVERIFIED"
    if float(v) < P["pledge_flag"]: return f"{v}% (verified)"
    tr = f"; prev qtr {s['pledge_prev']}% -> {s.get('pledge_shp', v)}%" if s.get("pledge_prev") is not None else ""
    return f"FLAG {v}% of promoter shares pledged{tr}"

def checks(s):
    """Return list of failed criteria (empty = pass). Order = funnel order."""
    f = []
    if s.get("promoter") is None or s.get("public") is None: return ["no shareholding data"]
    if s["promoter"] < P["promoter_min"]: f.append(f"promoter {s['promoter']:.1f} < {P['promoter_min']:.0f}")
    if s["public"] > P["public_max"]: f.append(f"public {s['public']:.2f} > {P['public_max']:.0f}")
    f += pledge_fails(s)
    own = len(f)
    if s.get("lender"): f.append("bank/NBFC (excluded)")
    elif s.get("de") is None: f.append("no equity/borrowings data")
    else:
        if s["de"] > P["de_max"]: f.append(f"debt/equity {s['de']:.2f} > {P['de_max']}")
        if not s.get("debt_free") and (s.get("icr") is None or s["icr"] < P["icr_min"]):
            f.append("interest cover unknown" if s.get("icr") is None else f"interest cover {s['icr']:.1f}x < {P['icr_min']:g}x")
    deb = len(f)
    if s["sales_yoy"] is None or s["sales_yoy"] < P["growth_min"]: f.append(f"sales {s['sales_yoy']}% < {P['growth_min']:.0f}")
    if s["pat_yoy"] is None or s["pat_yoy"] < P["growth_min"]: f.append(f"PAT {s['pat_yoy'] if s['pat_yoy'] is None else round(s['pat_yoy'],1)}% < {P['growth_min']:.0f}")
    if (s.get("pat_ttm") or 0) <= 0: f.append("PAT not positive")
    s["_stage"] = "ownership" if own else ("debt" if deb > own else ("growth" if f else None))
    return f

def leg1(s, im, net_pct):
    price = s["price"]; imf = im / 100
    qty = math.floor(P["leg_funds"] / (price * imf)) if price else 0
    pos = qty * price; used = pos * imf; funded = pos - used
    trig = P["K"] * funded / qty if qty else 0
    lv2 = price * (1 - P["leg2_drop"] / 100)
    r = dict(leg1_funds=P["leg_funds"], qty=qty, position=pos, margin_used=used, leg2_level=lv2,
             leg2_qty=math.floor(P["leg_funds"] / (lv2 * imf)) if price else 0, reserve=P["reserve"],
             trigger=trig, dist=(1 - trig / price) * 100 if price else None,
             loss10=pos * 0.10, loss20=pos * 0.20)
    for x in (15, 20, 25): r[f"m{x}"] = triggers.margin_to_trigger(qty, trig, (1 - x / 100) * price, P["K"])
    # break-even and target over the horizon, all costs (buy STT included: full-cost basis)
    today = dt.date.today(); hz = today + dt.timedelta(days=P["horizon_days"])
    it = funded * core.mtf_rate(today) * P["horizon_days"] / 365
    bc = core.total(core.buy_charges(pos, today))
    b = core.brokerage_rate(today); ex = core.EXCH + core.SEBI; k = 1 - b - core.STT - ex - core.GST * (b + ex)
    fixed = (core.DP + core.PLEDGE_MTF * 2) * (1 + core.GST)
    be = (pos + bc + it + fixed) / k
    tgt = core.ceil_tick((pos + bc + it + fixed + net_pct / 100 * pos) / k / qty) if qty else None
    r.update(horizon=f"~{P['horizon_days']//30} months (to {hz})", breakeven=(be / pos - 1) * 100 if pos else None,
             net_pct=net_pct, target=tgt, gross_move=(tgt / price - 1) * 100 if tgt else None,
             net_profit=net_pct / 100 * pos)
    return r

def run(icici_path, raw_path, reasons_path, positions, funds, net_pct, max_age_h=18, now=None):
    raw = json.load(open(raw_path, encoding="utf-8"))
    meta = raw.get("_meta", {}) if isinstance(raw, dict) else {}
    stocks = raw["stocks"] if isinstance(raw, dict) else raw
    now = now or dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    icici = load_icici(icici_path); reasons = load_reasons(reasons_path)
    held = {p["nse_symbol"]: p for p in positions if int(p.get("qty") or 0) > 0}
    if isinstance(stocks, dict):   # field-level cache (trading/cache.py): per-group staleness guard
        from . import cache as C
        stocks = C.to_stocks(raw)
        need = set(C.needs_price(raw, icici, positions))
        uni = {s["symbol"] for s in stocks if s["symbol"] in icici and icici[s["symbol"]]["im"] <= P["im_max"] and not s.get("is_etf")}
        bad = []
        for s in stocks:
            for g in ("fund", "own") if s["symbol"] in uni else ():
                r = C.stale(g, s["_asof"].get(g), now); r and bad.append(f"{s['symbol']} {g}: {r}")
            if s.get("pledge") is not None and s["symbol"] in uni:
                r = C.stale("pledge", s["_asof"].get("pledge"), now); r and bad.append(f"{s['symbol']} pledge: {r}")
            if s["symbol"] in need:
                r = C.stale("price", s["_asof"].get("price"), now, max_age_h); r and bad.append(f"{s['symbol']} price: {r}")
        if bad: raise SystemExit(f"STALE DATA ({len(bad)}): " + "; ".join(bad[:15]) + (" ..." if len(bad) > 15 else "")
                                 + ". Monthly groups: re-scrape (cache seed); price: cache prices from NSE bulk quotes.")
        ag = C.ages(stocks, now, uni); ag["price"] = C.ages(stocks, now, need)["price"]
        meta = dict(meta, ages=C.age_lines(ag, now) + [
            f"(prices checked for the {len(need)} stocks that pass every non-price rule, plus held; the rest fail on monthly data)"])
    elif meta.get("scraped_at"):
        age = (now - dt.datetime.fromisoformat(meta["scraped_at"])).total_seconds() / 3600
        if age > max_age_h: raise SystemExit(f"STALE DATA: scrape is {age:.1f} h old (> {max_age_h} h). Re-scrape the full universe.")
        meta = dict(meta, ages=[f"All fields: Screener scrape {meta['scraped_at']} ({age:.1f} h old)"])
    by = {s["symbol"]: derive(s) for s in stocks}
    F = [("ICICI MTF-funded list (unique NSE symbols)", len(icici))]
    u = [sym for sym, v in icici.items() if v["im"] <= P["im_max"]]; F.append((f"Own funds (ICICI IM %) <= {P['im_max']:.0f}%", len(u)))
    missing = [sym for sym in u if sym not in by]
    sc = [sym for sym in u if sym in by and not by[sym].get("is_etf")]; F.append(("Scanned on Screener (ETFs/funds excluded)", len(sc)))
    pr = [x for x in sc if by[x].get("price")]; F.append(("With price data", len(pr)))
    sh0 = [x for x in pr if by[x].get("promoter") is not None]; F.append(("With shareholding data", len(sh0)))
    sh = [x for x in sh0 if not by[x]["lender"]]; F.append(("Banks / NBFCs / HFCs excluded", len(sh)))
    rows = {}
    for x in sh:
        s = by[x]; s.update(icici[x]); s["fails"] = checks(s); rows[x] = s
    o = [x for x in sh if rows[x]["_stage"] != "ownership"]; F.append((f"Ownership: promoter >= {P['promoter_min']:.0f}%, public <= {P['public_max']:.0f}%, pledge <= {P['pledge_max']:g}% and not rising", len(o)))
    de = [x for x in o if rows[x]["_stage"] not in ("debt",)]; F.append((f"Debt/equity <= {P['de_max']} and interest cover >= {P['icr_min']:g}x (debt-free passes)", len(de)))
    g = [x for x in de if not rows[x]["fails"]]; F.append((f"TTM sales and PAT >= {P['growth_min']:.0f}% YoY, PAT positive", len(g)))
    dip = [x for x in g if rows[x]["pct_above_low"] is not None and rows[x]["pct_above_low"] <= P["dip_max"]]; F.append((f"Dip: within {P['dip_max']:.0f}% of 52w low", len(dip)))
    liq = [x for x in dip if (rows[x].get("avg_traded_lakh") or 0) >= P["liq_min_lakh"]]; F.append((f"Liquidity >= Rs {P['liq_min_lakh']:.0f} lakh/day", len(liq)))
    out, keep, uncl = [], [], []
    for x in liq:
        s = rows[x]; rr = reasons.get(x, {})
        s["reason"] = rr.get("reason") or "NOT CLASSIFIED - research required"
        s["call"] = rr.get("call") or "UNCLASSIFIED"; s["reason_source"] = rr.get("source", ""); s["tier"] = tier(s["call"])
        if s["tier"] == "UNCLASSIFIED": uncl.append(x)
        (out if s["tier"] == "REJECT" else keep).append(x)
    F.append(("Fall reason not rejected" + (f" ({', '.join(out)} out)" if out else ""), len(keep)))
    for x in keep + out:
        s = rows[x]; s.update(leg1(s, s["im"], net_pct))
        s["held"] = f"YES ({held[x]['qty']} sh): add-on only" if x in held else ""
        s["pledge_txt"] = pledge_txt(s)
        s["price_date"] = (s.get("_asof") or {}).get("price", meta.get("scraped_at", ""))[:16].replace("T", " ")
        s["flags"] = "; ".join(x for x in (s.get("bs_mark", "").split(" (")[0], "PLEDGE " + str(s["pledge"]) + "%" if float(s.get("pledge") or 0) >= P["pledge_flag"] else "") if x)
    pledged = lambda x: float(rows[x].get("pledge") or 0) >= P["pledge_flag"]   # pledged names rank below unpledged in the same tier
    cashrank = lambda x: 0 if (rows[x].get("cash_debt") or 0) >= P["fortress"] else (1 if (rows[x].get("cash_debt") or 0) >= 1 else 2)
    keep.sort(key=lambda x: (TIER[rows[x]["tier"]], pledged(x), cashrank(x), rows[x]["pct_above_low"]))
    for i, x in enumerate(keep, 1): rows[x]["rank"] = i
    top5 = [x for x in keep if x not in held and rows[x]["tier"] in ("KEEP", "KEEP-CAUTIOUS")][:5]
    held_rev = []
    for sym, p in held.items():
        s = rows.get(sym) or (derive(by[sym]) if sym in by else None)
        if s is None: held_rev.append(dict(symbol=sym, qty=p["qty"], screen="NO DATA")); continue
        if "fails" not in s: s.update(icici.get(sym, {})); s["fails"] = checks(s)
        dipf = [] if (s.get("pct_above_low") or 99) <= P["dip_max"] else [f"{s['pct_above_low']:.1f}% above low"]
        fl = s["fails"] + dipf
        held_rev.append(dict(symbol=sym, qty=p["qty"], avg=p.get("portfolio_avg"), price=s.get("price"),
                             vs_avg=(s["price"] / float(p["portfolio_avg"]) - 1) * 100 if s.get("price") and p.get("portfolio_avg") else None,
                             pct_above_low=s.get("pct_above_low"), pct_off_high=s.get("pct_off_high"), promoter=s.get("promoter"),
                             public=s.get("public"), de=s.get("de"), sales_yoy=s.get("sales_yoy"), pat_yoy=s.get("pat_yoy"),
                             screen="PASS" if not fl else "FAIL: " + "; ".join(fl)))
    cash = funds.get("cash_limit", (None, "", ""))
    return dict(funnel=F, rows=rows, keep=keep, out=out, top5=top5, uncl=uncl, held=held_rev, missing=missing,
                meta=meta, cash=cash, complete=not uncl and not missing)

COLS = [("rank","Rank"),("symbol","Symbol"),("sector","Sector"),("held","Held"),("price","Price"),("price_date","Price as of"),("high52","52w high"),("low52","52w low"),
        ("pct_above_low","% above 52w low"),("pct_off_high","% off 52w high"),("mcap","Mcap ₹ Cr"),("avg_traded_lakh","Avg traded ₹ lakh/day"),
        ("promoter","Promoter %"),("public","Public %"),("fii_dii","FII+DII % (info only)"),("pledge_txt","Pledge"),("de","Debt÷Equity"),("icr","Interest cover x"),("cash_debt","Cash÷Debt"),("bs_mark","Balance sheet"),
        ("sales_yoy","TTM sales YoY %"),("pat_yoy","TTM PAT YoY %"),("basis","Data basis"),("reason","Reason for fall"),("call","Call"),
        ("reason_source","Reason source"),("im","ICICI IM %"),("second","ICICI 2nd value %"),("leg1_funds","Leg 1 own funds ₹"),("qty","Leg 1 qty"),
        ("position","Leg 1 position ₹"),("margin_used","Leg 1 margin used ₹"),("leg2_level","Leg 2 level ₹ (−7% placeholder)"),
        ("leg2_qty","Leg 2 qty"),("reserve","Top-up reserve ₹"),("trigger","Est. trigger ₹"),("dist","Distance to trigger %"),
        ("loss10","Loss at −10% ₹"),("loss20","Loss at −20% ₹"),("m15","Margin → trigger −15% ₹"),("m20","Margin → trigger −20% ₹"),
        ("m25","Margin → trigger −25% ₹"),("horizon","Horizon"),("breakeven","Break-even move %"),("net_pct","Net target % (account holder sets)"),
        ("target","Target price ₹"),("gross_move","Gross move needed %"),("net_profit","Net profit at target ₹")]
HELD_COLS = [("symbol","Symbol"),("qty","Qty"),("avg","ICICI avg"),("price","Price"),("vs_avg","Vs avg %"),("pct_above_low","% above low"),
             ("pct_off_high","% off high"),("promoter","Promoter %"),("public","Public %"),("de","Debt/Equity"),("sales_yoy","Sales YoY %"),
             ("pat_yoy","PAT YoY %"),("screen","Screen today")]

def write(res, outdir, stamp):
    from . import report as R
    outdir = Path(outdir); outdir.mkdir(parents=True, exist_ok=True)
    rows = res["rows"]; pick = lambda xs: [dict(rows[x], symbol=x) for x in xs]
    notes = [f"DATA: Screener scrape {res['meta'].get('scraped_at','(no timestamp)')}; prices = {res['meta'].get('price_basis','see scrape')}.",
             f"PLEDGE: {res['meta'].get('pledge_source', 'not verified in this run (UNVERIFIED in the Pledge column)')}",
             f"Available funds: cash limit ₹{res['cash'][0]} ({res['cash'][1]}, {res['cash'][2]}) = {int((res['cash'][0] or 0)//25000)} new stock(s) fully funded at ₹25k each (10k+10k+5k).",
             "SIZING: leg 1 ₹10k own funds (40%), leg 2 ₹10k on a further dip (40%; level set by account holder), ₹5k top-up reserve (20%). Qty = floor(10,000 / (price × ICICI IM %)).",
             f"Trigger est = {P['K']} × funded/qty (calibrated on the first real Add Margin). Replace with ICICI's figure after buying.",
             "Ranking: tier KEEP > KEEP-CAUTIOUS > DRIFT > CAUTION, then unpledged before pledged (>= 0.1%), then GREEN fortress > net cash > other, then deepest dip (lowest % above 52w low). Top 5 excludes held stocks.",
             "Costs: Prime 4999 brokerage 0.10% ×2, STT 0.1% ×2, stamp, exch, GST, DP ₹20, pledge ₹25 ×2 (+GST), interest 10.99% on funded for the horizon.",
             "No stop-losses. Research only; every order needs the account holder's signed approval."]
    if not res["complete"]:
        notes.insert(0, f"INCOMPLETE: unclassified fall reasons {res['uncl']}; ICICI names missing from scrape {len(res['missing'])}: {res['missing'][:40]}")
    F = [dict(stage="DATA AGE: " + a, n="") for a in res["meta"].get("ages", [])] + [dict(stage=a, n=b) for a, b in res["funnel"]]
    notes = ["DATA AGE: " + a for a in res["meta"].get("ages", [])] + notes
    xl = R.table_xlsx(outdir / f"mtf-new-positions-{stamp}.xlsx", [
        ("Funnel", [("stage","Stage"),("n","Stocks left")], F),
        ("Top 5 new positions", COLS, pick(res["top5"])),
        ("All passing, ranked", COLS, pick(res["keep"])),
        ("Out (reason)", COLS, pick(res["out"])),
        ("Held review", HELD_COLS, res["held"])], notes=notes)
    pngs = [R.table_png(outdir / f"mtf-new-positions-{stamp}-funnel.png", "Screen funnel (full ICICI MTF universe)", [("stage","Stage"),("n","Left")], F)]
    lc = [("symbol","Symbol"),("price","Price"),("pct_above_low","% above low"),("call","Call"),("qty","Leg1 qty"),("position","Position ₹"),
          ("trigger","Est trigger"),("dist","Dist %"),("loss10","−10% ₹"),("loss20","−20% ₹"),("m15","→−15%"),("m20","→−20%"),("m25","→−25%"),("target","Target ₹")]
    pngs.append(R.table_png(outdir / f"mtf-new-positions-{stamp}-top5.png", "Top 5 new positions: leg-1 table", lc, pick(res["top5"])))
    pc = [("rank","#"),("symbol","Symbol"),("held","Held"),("price","Price"),("price_date","As of"),("high52","52w high"),("low52","52w low"),
          ("pct_off_high","% below high"),("pct_above_low","% above low"),("tier","Call"),("flags","Flags")]
    pk = [dict(r, held="held" if r.get("held") else "") for r in pick(res["keep"])]
    for i in range(0, len(pk), 30):
        pngs.append(R.table_png(outdir / f"mtf-new-positions-{stamp}-picks{i // 30 + 1}.png",
                                f"All passing stocks, ranked ({i + 1}-{min(i + 30, len(pk))} of {len(pk)}); 52w range and current price", pc, pk[i:i + 30]))
    ks = pick(res["keep"])
    if ks:
        pngs.append(R.bar_png(outdir / f"mtf-new-positions-{stamp}-range.png", "% above 52w low (all passing)", [k["symbol"] for k in ks],
                              [k["pct_above_low"] for k in ks], ref=P["dip_max"], ref_label="20% dip cut-off"))
    R.pngs_to_pdf(outdir / f"mtf-new-positions-{stamp}.pdf", pngs)
    return xl

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--icici", default=str(core.DATA.parent / "broker-mtf" / "icici-mtf-eligible-2026-11-24.xlsx"))
    ap.add_argument("--raw", default=str(core.DATA / "cache" / "universe.json"), help="cache (default) or a one-off scrape JSON"); ap.add_argument("--reasons", default=str(core.DATA / "fall-reasons.csv"))
    ap.add_argument("--out", default=str(core.DATA.parent / "screens")); ap.add_argument("--net-pct", type=float, default=P["net_pct"])
    ap.add_argument("--max-age-h", type=float, default=18); ap.add_argument("--stamp", default=dt.date.today().isoformat())
    a = ap.parse_args(argv)
    res = run(a.icici, a.raw, a.reasons, triggers.load_positions(), triggers.load_funds(), a.net_pct, a.max_age_h)
    for line in res["meta"].get("ages", []): print("DATA AGE:", line)
    for st, n in res["funnel"]: print(f"{n:>6}  {st}")
    print("TOP 5:", res["top5"]); print("Available funds:", res["cash"])
    if not res["complete"]: print("INCOMPLETE ->", "unclassified:", res["uncl"], "| missing from scrape:", len(res["missing"]))
    print("wrote", write(res, a.out, a.stamp))

if __name__ == "__main__":
    main()
