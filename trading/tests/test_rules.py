"""Rule unit tests on synthetic data (no account data)."""
import datetime as dt, json, math, openpyxl, pytest
from trading import core, targets, triggers, screen

def test_rate_in_force_each_day():
    assert core.mtf_rate(dt.date(2026, 11, 26)) == 0.1799
    assert core.mtf_rate(dt.date(2026, 11, 27)) == 0.1099
    assert core.brokerage_rate(dt.date(2026, 11, 26)) == 0.0022

def test_interest_splits_across_plan_change():
    l = core.Lot("x", "S", "S", "S", "MTF", 100, 100.0, dt.date(2026, 11, 25), 30.0, "open")
    it = core.lot_interest(l, dt.date(2026, 11, 29))
    assert it["days"] == {0.1799: 2, 0.1099: 2}
    assert it["interest"] == pytest.approx(7000 * (0.1799 * 2 + 0.1099 * 2) / 365)

def test_extra_margin_lowers_funded():
    l = core.Lot("x", "S", "S", "S", "MTF", 50, 500.0, dt.date(2026, 12, 3), 30.0, "open", extra_margin=200)
    assert l.funded == pytest.approx(50 * 500 * 0.7 - 200)

@pytest.mark.parametrize("p,exp", [(72.455, 72.46), (460.81, 460.85), (2892.81, 2892.9), (5000.1, 5000.5)])
def test_tick_rounds_up(p, exp):
    assert core.ceil_tick(p) == exp

def test_target_hits_net_pct_and_has_rule12_fields():
    l = core.Lot("x", "S", "S", "S", "MTF", 10, 1000.0, dt.date(2026, 12, 1), 30.0, "open")
    r = targets.solve("S", 10, 1001.37, 5, [l], "2027-01-02")
    assert r["net_pct"] >= 5.0 and r["net_pct"] < 5.2
    for k in ("qty", "avg", "cost", "price", "sale", "gross", "gross_pct", "interest", "other", "total_cost", "net", "net_pct", "exit"):
        assert k in r

def test_cumulative_includes_closed_lots():
    lots = [core.Lot("a", "S", "S", "S", "MTF", 10, 100.0, dt.date(2026, 12, 1), 30.0, "sold", 130.0, dt.date(2026, 12, 2)),
            core.Lot("b", "S", "S", "S", "MTF", 10, 100.0, dt.date(2026, 12, 1), 30.0, "open")]
    cyc = targets.cycle_lots(lots, "S"); closed = [l for l in cyc if l.status == "sold"]
    rn = targets.realised_net(closed[0])
    with_c = targets.solve("S", 10, 100.0, 5, [lots[1]], "2027-01-02", closed_realised=rn, closed_cost=1000)
    alone = targets.solve("S", 10, 100.0, 5, [lots[1]], "2027-01-02")
    assert with_c["price"] < alone["price"]          # the realised gain on the closed lot counts toward the target
    assert with_c["cum_net"] >= 0.05 * 2000 - 1

def test_cycle_resets_when_flat():
    lots = [core.Lot("a", "S", "S", "S", "MTF", 10, 100.0, dt.date(2026, 11, 1), 30.0, "sold", 110.0, dt.date(2026, 11, 5)),
            core.Lot("b", "S", "S", "S", "MTF", 10, 100.0, dt.date(2026, 12, 1), 30.0, "open")]
    assert [l.lot_id for l in targets.cycle_lots(lots, "S")] == ["b"]

def test_trigger_gap_and_topup():
    pos = [dict(stock="O", nse_symbol="O", product="MTF", qty="50", ltp="500", icici_trigger="480", buffer_pct="6")]
    lots = [core.Lot("o", "O", "O", "O", "MTF", 50, 500.0, dt.date(2026, 12, 3), 30.0, "open", extra_margin=200)]
    r = triggers.analyse(pos, lots)[0]
    assert r["gap_pct"] == pytest.approx((500 - 480) / 500 * 100)
    assert r["status"] == "TOP-UP"
    assert r["topup_needed"] == pytest.approx(50 * (480 - 0.94 * 500) / triggers.K)
    assert r["loss_10"] == pytest.approx(50 * 500 * 0.1) and r["m25"] > r["m20"] > r["m15"]


def _fixture(tmp_path):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "MTF funded"
    ws.append(["ICICI code", "NSE symbol", "m", "Company", "Y", "IM", "2nd"])
    for s, im in [("GOOD", 31), ("HIIM", 45), ("EDGE", 41.5), ("OWN", 30), ("DEBT", 30), ("FALL", 30), ("HIGH", 30), ("ILLQ", 30), ("REJ", 30), ("NEW", 30), ("HELD", 30), ("BANK", 30), ("ICR", 30)]:
        ws.append([s, s, "code", s, "Y", im, im + 9])
    p = tmp_path / "icici.xlsx"; wb.save(p)
    base = dict(price=100, high52=150, low52=90, mcap=1000, promoter=60, public=15, fii_dii=10, pledge=0, borrowings=10, reserves=100,
                sales_ttm=110, sales_ttm_prev=100, pat_ttm=11, pat_ttm_prev=10, avg_traded_lakh=100, basis="consolidated", sector="X",
                eq=10, int4=1, pbt4=20, cash=None, fin=0)
    st = []
    for s, ov in [("GOOD", {}), ("HIIM", {}), ("EDGE", dict(public=30)), ("OWN", dict(public=30)), ("DEBT", dict(borrowings=80)), ("FALL", dict(pat_ttm=8)),
                  ("HIGH", dict(low52=60)), ("ILLQ", dict(avg_traded_lakh=10)), ("REJ", {}), ("NEW", {}), ("HELD", {}), ("BANK", dict(fin=1)), ("ICR", dict(int4=10, pbt4=10))]:
        st.append(dict(base, symbol=s, **ov))
    raw = tmp_path / "raw.json"; raw.write_text(json.dumps({"_meta": {"scraped_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).isoformat()}, "stocks": st}))
    rs = tmp_path / "reasons.csv"
    rs.write_text("symbol,reason,call,source,date\nGOOD,result miss,KEEP (result miss),x,d\nREJ,promoter selling,REJECT (promoter selling),x,d\nHELD,q,KEEP (q),x,d\n")
    return p, raw, rs

def test_screen_funnel_and_rules(tmp_path):
    p, raw, rs = _fixture(tmp_path)
    pos = [dict(stock="HELD", nse_symbol="HELD", qty="5", portfolio_avg="100", product="MTF")]
    res = screen.run(p, raw, rs, pos, {"cash_limit": (50000.0, "ICICI", "now")}, 5)
    counts = [n for _, n in res["funnel"]]
    # EDGE (IM 41.5%) passes the <=42% cut, HIIM (45%) does not; BANK excluded; DEBT (D/E 0.73) and ICR (cover 2x) fail
    assert counts == [13, 12, 12, 12, 12, 11, 9, 7, 6, 5, 4, 3]
    assert screen.P["im_max"] == 42.0 and screen.P["de_max"] == 0.55 and screen.P["icr_min"] == 3.0
    d = screen.derive(dict(borrowings=0, eq=10, reserves=90, int4=0, pbt4=5, cash=50))
    assert d["debt_free"] and d["icr"] == float("inf") and d["bs_mark"].startswith("GREEN")
    d = screen.derive(dict(borrowings=100, eq=10, reserves=190, int4=5, pbt4=10, cash=120))
    assert d["de"] == 0.5 and d["icr"] == 3.0 and d["bs_mark"].startswith("net cash")
    assert screen.P["pledge_max"] == 10.5 and screen.P["pledge_flag"] == 0.1
    s = {"promoter": 60, "public": 10, "pledge": 0.01, "de": 0.1, "icr": 10, "sales_yoy": 5, "pat_yoy": 5, "pat_ttm": 10}
    assert not screen.checks(s) and screen.pledge_txt(s).endswith("(verified)")          # < 0.1%: pass, no flag
    assert screen.checks({**s, "pledge": 12.4}) == ["pledge 12.4% > 10.5%"]                 # above the cap
    assert not screen.checks({**s, "pledge": 4.12, "pledge_prev": 8.14, "pledge_shp": 4.12})  # falling: pass
    assert screen.pledge_txt({**s, "pledge": 4.12, "pledge_prev": 8.14}).startswith("FLAG")
    assert screen.checks({**s, "pledge": 10.07, "pledge_prev": 9.92, "pledge_shp": 10.11}) [0].startswith("pledge rising")   # under 10.5% but rising
    assert screen.checks({**s, "pledge": 10.6, "pledge_prev": 11.0, "pledge_shp": 10.6}) == ["pledge 10.6% > 10.5%"]
    assert screen.checks({**s, "pledge": 5.0, "pledge_prev": 4.0, "pledge_shp": 5.0})[0].startswith("pledge rising")
    assert "unverified" in screen.checks({**s, "pledge": 0.6})[0]                          # trend unknown: fail
    assert res["out"] == ["REJ"] and "NEW" in res["uncl"] and not res["complete"]
    assert res["top5"] == ["GOOD"]                       # held excluded, unclassified not in top 5
    g = res["rows"]["GOOD"]
    assert g["qty"] == math.floor(10000 / (100 * 0.31)) and g["reserve"] == 5000
    assert "HELD" in [h["symbol"] for h in res["held"]] and res["rows"]["HELD"]["held"].startswith("YES")
    assert not any("stop" in c[0].lower() for c in screen.COLS)
    screen.write(res, tmp_path / "out", "t")
    assert (tmp_path / "out" / "mtf-new-positions-t.pdf").exists()

def test_screen_refuses_stale(tmp_path):
    p, raw, rs = _fixture(tmp_path)
    d = json.loads(raw.read_text()); d["_meta"]["scraped_at"] = "2026-01-01T08:00:00+05:30"; raw.write_text(json.dumps(d))
    with pytest.raises(SystemExit): screen.run(p, raw, rs, [], {}, 5)

def test_cache_field_ages_and_daily_roll():
    from trading import cache as C
    IST = C.IST; now = dt.datetime(2026, 12, 7, 8, 30, tzinfo=IST)          # Monday pre-market
    assert C.stale("price", "2026-12-04T15:30:00+05:30", now) is None          # Friday close is the last session
    assert C.stale("price", "2026-12-03T15:30:00+05:30", now)                  # Thursday close is stale
    assert C.stale("fund", "2026-11-05T10:00:00+05:30", now) is None           # 32 days: ok
    assert C.stale("own", "2026-11-01T10:00:00+05:30", now)                    # 36 days: stale
    c = {"stocks": {"X": {"price": 100, "high52": 150, "low52": 90, "avg_traded_lakh": 100.0, "_asof": {}}}}
    C.roll_prices(c, [{"symbol": "X", "close": 85, "high": 88, "low": 84, "volume": 100000, "date": "2026-12-04"}])
    e = c["stocks"]["X"]
    assert e["price"] == 85 and e["low52"] == 84 and e["high52"] == 150
    assert e["avg_traded_lakh"] == round(100 + (85 * 100000 / 1e5 - 100) / 30, 1)
    assert e["_asof"]["price"] == "2026-12-04T15:30:00+05:30"
