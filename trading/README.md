# trading/ — deterministic scripts for the MTF workflow

Code only. **No account data in this repo** (it is public). Inputs/outputs live in the private
project folder `/mnt/project-files/trading-data/` and the output folders (`screens/`, `wife-account/`).
Account-specific findings and known-figure tests are in that private folder too.

```
pip install -r trading/requirements.txt
# Screen data (trading/cache.py): monthly = fundamentals, ownership, pledge (Screener scrape + NSE filings, browser);
# daily = price, 52w range, liquidity from NSE bhavcopy bulk quotes (no browser). One run a day, pre-market.
python -m trading.cache seed --raw <scrape>.json [--pledge p.json]      # monthly (<= 35 days old or the screen refuses)
python -m trading.cache symbols                                         # daily: symbols needing a price (in 50s)
python -m trading.cache prices --quotes <bulk-quote rows>.json          # daily: roll quotes into the cache
python -m trading.screen                                                # full-universe screen from the cache;
                                                                        # data age per field group printed first
python -m trading.targets [--include-buy-stt]                            # one price per stock
python -m trading.interest --today <date> --out x.xlsx                  # per-lot interest
python -m trading.pnl --today <date>                                    # rule-13 P&L + dashboard
python -m trading.triggers                                              # trigger gaps / top-ups
python -m trading.replace                                               # 9:22 re-place list
python -m trading.daily_check                                           # 3 PM check
python -m pytest trading/tests /mnt/project-files/trading-data/tests    # 2nd path = private tests
```
All scripts are read-only planners: none places an order, GTT or margin action.

## Input files (`trading-data/`)
| File | What | Update when |
|---|---|---|
| `lots.csv` | every buy lot: qty, trade price, buy date, ICICI IM %, status open/sold/delivery, sell price/date, margin added | each fill (ICICI Trade Book) |
| `positions.csv` | per stock: qty, ICICI Portfolio avg, LTP + time, ICICI trigger as shown, buffer %, exclude flag | each check |
| `targets-config.csv` | per stock: qty, Portfolio avg, net % (set by holder), exit date, residual kept for delivery | target set/changed |
| `approved-sells.csv` | holder-signed price per stock + approval ref | each approval |
| `approver.txt` | name that must sign approvals | once |
| `funds.csv` | cash limit, allocation, I-Sec margin, bank, unallocated, pending settlements, each with source/time | each check |
| `topups.csv` | margin added per stock (cumulative shown) | each Add Margin |
| `icici-cg-<FY>.csv` | ICICI Capital Gain rows (realised source of truth) | each sale |
| `fall-reasons.csv` | symbol, reason, call (KEEP/KEEP-CAUTIOUS/DRIFT/CAUTION/REJECT), source, date | new dip names |
| `raw/screener-<date>.json` | output of `screener_scrape.js` (full universe) | each screen |

## Rule checklist (project rules → code)
| # | Rule | Enforced in |
|---|---|---|
| 1 | Full ICICI MTF universe every screen, fresh data, funnel count at each stage, no silent narrowing | `screen.run`: funnel; names missing from scrape listed; run marked INCOMPLETE; scrape > 18 h old → hard stop |
| 2 | Own funds (ICICI IM %) ≤ 42% (≥ 2.38x; raised from 40% on 3 Dec) | `screen.P.im_max` |
| 3 | Promoter ≥ ~50%, public ≤ 21%, pledge ≤ 10.5% of promoter shares (10% + 0.5% tolerance) (NSE Pledged Data) AND flat/falling vs previous quarter (SHP XBRL; unknown trend fails); any pledge ≥ 0.1% is FLAGGED in the picks and ranks below unpledged names in the same tier (set 3 Dec); unverified pledge labelled | `screen.P.pledge_max`, `pledge_flag`, `screen.pledge_fails`, `pledge_txt` |
| 4 | Banks / NBFCs / HFCs excluded (Screener 'Financing Profit' row or no borrowings row) | `screen.derive` (`lender`), funnel stage |
| 4a | Debt ÷ equity (equity capital + reserves) ≤ 0.55 — hard filter (3 Dec, replaced debt ÷ reserves ≤ 0.5) | `screen.P.de_max`, `screen.checks` |
| 4b | Interest cover (TTM EBIT = PBT + interest, ÷ interest) ≥ 3x — hard filter; debt-free / no interest passes | `screen.P.icr_min` |
| 4c | NOT a filter: cash ≥ 1.4x debt = GREEN "fortress"; cash ≥ debt = "net cash"; both rank higher within a tier. Cash = Screener 'Cash Equivalents' (liquid investments are not split out there, so the mark is conservative) | `screen.P.fortress`, `bs_mark`, ranking |
| 5 | TTM sales and PAT flat/up (≥ −2% YoY), PAT positive | `screen.checks` |
| 6 | Dip: within 20% of 52w low; % above low / % off high shown | `screen.P.dip_max`, `derive` |
| 7 | Liquidity ≥ ₹25 lakh/day | `screen.P.liq_min_lakh` |
| 8 | Fall reason for EVERY dip name; REJECT governance/fraud/promoter selling/structural; unclassified → INCOMPLETE and never top 5 | `screen.run`, `fall-reasons.csv` |
| 9 | MF/FII holding shown, never a filter | column "FII+DII % (info only)" |
| 10 | Held stocks marked add-on only and re-screened | `held`, "Held review" sheet |
| 11 | Sizing ₹25k own funds = leg 1 ₹10k + leg 2 ₹10k + ₹5k reserve; qty = floor(10k / (price × IM)) | `screen.leg1` |
| 12 | Always show available funds, distance to trigger, loss at −10/−20%, margin to move trigger to −15/−20/−25% | `screen.leg1`, `triggers.analyse`, funds note |
| 13 | NEVER stop-loss orders (incl. GTT stops) | no stop logic or column anywhere; asserted in tests |
| 14 | ONE sell price per stock for the entire qty from ICICI Portfolio avg; each lot squared off separately at it | `targets.solve`, `replace.plan` (one row per lot, same price) |
| 15 | Net of brokerage, STT, stamp, exch, GST, DP, pledge and per-lot interest to expected exit; net % set per stock by the holder | `targets.solve`, `core.sell_charges` |
| 16 | Cumulative incl. lots already closed in the cycle | `targets.cycle_lots`, `realised_net`; `pnl.open_table` cumulative avg |
| 17 | Qty = open qty minus residual kept for delivery | `targets-config.csv residual_keep` |
| 18 | Tick rounding UP | `core.ceil_tick` |
| 19 | Target/order table: qty, avg, position, sell price, sale value, gross ₹/%, interest, other costs, total cost, net ₹/%, horizon, totals row | `targets.COLS`, `totals` |
| 20 | Interest per lot at the rate IN FORCE each day (17.99% to 26-Nov-2026, 10.99% from 27-Nov-2026); funded = position − ICICI min margin; upper-bound caveat FIRST | `core.PLAN_HISTORY`, `core.lot_interest`, `core.CAVEAT` printed first |
| 21 | P&L: one row per stock, cumulative avg, net ex-interest, interest separate column, totals | `pnl.open_table`, `OPEN_COLS` |
| 22 | Exclude flagged delivery holdings from MTF tables (hide only, never delete on ICICI) | `positions.csv exclude=yes` |
| 23 | Dashboard: allocation pie, P&L per stock, trigger gaps, monthly realised, funds/leverage as PNG + xlsx + PDF in the project folder | `pnl.dashboard` |
| 24 | Source of every figure; estimates labelled | `ltp_time`, `trigger_src` (ICICI vs EST), funds source/as_of, CG `source` |
| 25 | Concentration = stock MV ÷ total MTF MV | allocation pie |
| 26 | Cost model incl. turnover (per-turn costs recur every rollover) | per-lot buy/sell charges in `core` |
| 27 | Trigger exactly as ICICI shows; gap vs CURRENT price; 6% default buffer (per stock); top-up to restore; cumulative top-ups shown | `triggers.analyse` |
| 28 | Fast move ~3.5% net within 1–2 days → flag; 4% net alert → alerts-log.csv | `daily_check` |
| 29 | Re-place unfilled approved sells daily at the same prices, Day LIMIT per lot | `replace.plan` (checks signature, qty, tick, price still ≥ need) |
| 30 | Order/GTT/margin only on explicit signed approval; logged | scripts never act; operator logs in order-log.xlsx |
| 31 | Plan fee is sunk; never netted | not modelled |

`screener_scrape.js` is the browser half of the screen (the cloud proxy blocks screener.in). It mirrors the parser used in earlier runs but has not been re-run against live pages from this repo.
