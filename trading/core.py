"""Shared cost, interest and rounding rules. Every number here is a project rule;
see README "Rule checklist" for the source of each one."""
from __future__ import annotations
import csv, math, datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

DATA = Path("/mnt/project-files/trading-data")
D = dt.date

# ---- Plan history (VERIFIED ICICI My Brokerage Plan > Plan History) ----------
# (start date inclusive, plan, MTF rate p.a., brokerage per side)
PLAN_HISTORY = [
    (D(2024, 10, 9), "PRIME 999", 0.1799, 0.0022),
    (D(2026, 11, 27), "PRIME 4999", 0.1099, 0.0010),
]

def plan_on(day: dt.date):
    cur = PLAN_HISTORY[0]
    for p in PLAN_HISTORY:
        if day >= p[0]:
            cur = p
    return cur

def mtf_rate(day): return plan_on(day)[2]
def brokerage_rate(day): return plan_on(day)[3]

# ---- Statutory / ICICI charges ---------------------------------------------
STT = 0.001            # delivery/MTF, each side
STT_INTRADAY_SELL = 0.00025
EXCH = 0.0000297       # NSE txn per side
SEBI = 0.000001        # per side
STAMP = 0.00015        # buy only
GST = 0.18             # on brokerage + exch + SEBI + DP + pledge
DP = 20.0              # per scrip per sell day, + GST
PLEDGE_MTF = 25.0      # ICICI MTF pledge per instruction, + GST (plan page)
# Approved 3-Dec targets priced the sell-side pledge/unpledge at ₹29+GST = 34.22 per LOT.
# Kept as the default so approved prices reproduce; see README "Open inconsistencies".
PLEDGE_SELL_PER_LOT = 29.0
FY_START = D(2026, 4, 1)

def d(s) -> dt.date:
    if isinstance(s, dt.date): return s
    return dt.date.fromisoformat(str(s)[:10])

def buy_charges(value, day, include_stt=True):
    """Buy-side charges. ICICI's Portfolio avg already contains brokerage+GST+stamp+exch
    but NOT STT (verified against two contract notes, Dec 2026)."""
    b = value * brokerage_rate(day)
    ex = value * (EXCH + SEBI)
    g = (b + ex) * GST
    return dict(brokerage=b, stt=value * STT if include_stt else 0.0, stamp=value * STAMP,
                exch=ex, gst=g)

def sell_charges(value, day, lots=1, dp_days=1, pledge_per_lot=PLEDGE_SELL_PER_LOT):
    b = value * brokerage_rate(day)
    ex = value * (EXCH + SEBI)
    dp = DP * dp_days
    pl = pledge_per_lot * lots
    g = (b + ex + dp + pl) * GST
    return dict(brokerage=b, stt=value * STT, exch=ex, dp=dp, pledge=pl, gst=g)

def total(ch): return sum(ch.values())

# ---- Tick size (NSE, round sell prices UP so the net % is never below target) --
def tick(price):
    if price < 250: return 0.01
    if price < 1000: return 0.05
    if price < 5000: return 0.10
    if price < 10000: return 0.50
    if price < 20000: return 1.00
    return 5.00

def ceil_tick(price):
    t = tick(price)
    return round(math.ceil(round(price / t, 6)) * t, 2)

# ---- MTF interest ------------------------------------------------------------
CAVEAT = ("UPPER BOUND: funded = buy value x (1 - ICICI MIN margin %) minus margin we logged "
          "as added. Any other margin above the minimum is invisible here, so the real "
          "interest is lower. Rate = plan in force each day (17.99% to 26-Nov-2026, 10.99% from 27-Nov-2026).")

@dataclass
class Lot:
    lot_id: str; stock: str; nse_symbol: str; icici_code: str; product: str
    qty: int; buy_price: float; buy_date: dt.date; im_pct: float; status: str
    sell_price: float | None = None; sell_date: dt.date | None = None
    extra_margin: float = 0.0; notes: str = ""

    @property
    def buy_value(self): return self.qty * self.buy_price
    @property
    def funded(self):
        if self.product != "MTF": return 0.0
        return max(self.buy_value * (1 - self.im_pct / 100) - self.extra_margin, 0.0)

def load_lots(path=None):
    path = Path(path or DATA / "lots.csv")
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.append(Lot(r["lot_id"], r["stock"], r["nse_symbol"], r["icici_code"], r["product"],
                           int(r["qty"]), float(r["buy_price"]), d(r["buy_date"]), float(r["im_pct"]),
                           r["status"], float(r["sell_price"]) if r.get("sell_price") else None,
                           d(r["sell_date"]) if r.get("sell_date") else None,
                           float(r.get("extra_margin") or 0), r.get("notes", "")))
    return out

def lot_interest(lot: Lot, end: dt.date, start_count: dt.date | None = None):
    """Calendar days from buy date to end (end day not counted), rate in force each day.
    Returns dict(days_by_rate, interest, fy_part)."""
    end = d(end)
    days = {}; tot = 0.0; fy = 0.0
    day = lot.buy_date
    while day < end:
        r = mtf_rate(day)
        amt = lot.funded * r / 365
        days[r] = days.get(r, 0) + 1
        tot += amt
        if day >= FY_START: fy += amt
        day += dt.timedelta(days=1)
    return dict(days=days, interest=tot, fy_part=fy)

def lot_end(lot: Lot, today: dt.date):
    """Interest stops on sell / delivery-conversion date; open lots run to `today`."""
    return lot.sell_date if lot.status in ("sold", "delivery") and lot.sell_date else today
