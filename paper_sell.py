"""
NIFTY / SENSEX OPTION SELLING - PAPER BOT (Short Straddle) - AUTOMATIC. KOI REAL ORDER NATHI JATO.
Chalavo: paper_sell.py (NIFTY)   |   paper_sell.py SENSEX
SENSEX backtest (2 varsh, filter vagar): 920_leg50 -> PF 1.40 (varsh 1.52 / 1.29), Rs.7,106/mahino (1 lot = 20).
SENSEX ma NIFTY na gap/Guruvar filter kaam nathi karta -> SENSEX ma filter BANDH.

Backtest (sacha option bhav, 2 varsh): STRADDLE_920_leg50 -> +Rs.1.44 lakh / 1 lot, PF 1.30, 17/25 mahina nafa.

Rules:
  * 9:20 e ATM CE + ATM PE VECHO (sauthi najik weekly expiry; expiry na divase aagli expiry)
  * Dar leg nu SL: e leg no bhav vechela bhav thi 50% vadhe tyare e leg kharidi ne bandh
  * Baaki je leg chalu hoy e 15:15 e bandh
  * Divas ma ek j vaar
  * GAP FILTER: savare NIFTY no open kaal na close thi 0.5% thi vadhu door hoy to aaje straddle NAHI
    (backtest: gap<0.5% divas j -> PF 1.58, banne varsh 1.26 / 2.21; 0.5-1% gap divas PF 0.63)

Files: paper_sell_trades.csv, paper_sell_log.txt, paper_sell_state.json
Margin (real ma): hedge vagar 1 lot straddle ~ Rs.2 lakh+.
"""
import csv
import json
import sys
import os
import time
import datetime as dt
import traceback

from notify import load_env, telegram
load_env()

import dhan_token
import paper_trade as pt          # Dhan API helper (post, fetch_chain, token refresh)
from indices import INDEX

NAME = (sys.argv[1] if len(sys.argv) > 1 else "NIFTY").upper()
IX = INDEX[NAME]
LOT_SIZE = IX["lot"]
STEP = IX["step"]
SUFFIX = "" if NAME == "NIFTY" else f"_{NAME.lower()}"
TICK_SEC = 35 if NAME == "NIFTY" else 50     # bija bot sathe Dhan API ek j second ma na athdaay

ENTRY_AT = dt.time(9, 20)
EXIT_AT = dt.time(15, 15)
END_AT = dt.time(15, 31)
LEG_SL_PCT = 50.0
BROKER_PER_ORDER = 20.0
OTHER_PCT = 0.05
STT_SELL_PCT = 0.10
GAP_MAX_PCT = 0.5 if NAME == "NIFTY" else None   # aathi motu gap hoy to aaje trade nahi (None = filter bandh)
SKIP_WEEKDAYS = (3,) if NAME == "NIFTY" else ()       # Guruvare trade nahi (backtest: gap<0.5 + Guru nahi -> PF 1.82, varsh 1.41 / 2.66)

HERE = os.path.dirname(os.path.abspath(__file__))
TRADES_CSV = os.path.join(HERE, f"paper_sell{SUFFIX}_trades.csv")
LOG_TXT = os.path.join(HERE, f"paper_sell{SUFFIX}_log.txt")
STATE_JSON = os.path.join(HERE, f"paper_sell{SUFFIX}_state.json")


def now():
    return pt.now_ist()


def sleep_to_next_tick():
    """Dar minute na :35 second e jaago - buying bot (:05) sathe Dhan API ek j second ma na athdaay."""
    n = now()
    nxt = n.replace(second=TICK_SEC, microsecond=0)
    if nxt <= n:
        nxt += dt.timedelta(minutes=1)
    time.sleep(max((nxt - n).total_seconds(), 1))


def log(msg):
    line = f"{now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    with open(LOG_TXT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def save(st):
    with open(STATE_JSON, "w") as f:
        json.dump(st, f, indent=2, default=str)


def load():
    if os.path.exists(STATE_JSON):
        with open(STATE_JSON) as f:
            st = json.load(f)
        if st.get("date") == str(now().date()):
            return st
    return {"date": str(now().date()), "legs": None, "done": False}


def pick_expiry():
    js = pt.post("/optionchain/expirylist",
                 {"UnderlyingScrip": IX["sid"], "UnderlyingSeg": "IDX_I"})
    today = now().date()
    exps = sorted(e for e in js["data"] if dt.date.fromisoformat(e) >= today)
    if exps and dt.date.fromisoformat(exps[0]) == today and len(exps) > 1:
        return exps[1]                    # expiry na divase aagli expiry (backtest mujab)
    return exps[0]


def fetch_chain(expiry):
    return pt.post("/optionchain", {"UnderlyingScrip": IX["sid"], "UnderlyingSeg": "IDX_I", "Expiry": expiry})["data"]


def quote(chain, k, opt):
    o = (chain["oc"].get(f"{float(k):.6f}") or {}).get(opt) or {}
    ltp = o.get("last_price") or 0
    bid = o.get("top_bid_price") or ltp
    ask = o.get("top_ask_price") or ltp
    return ltp, bid, ask


def gap_pct():
    """Aaj no open vs kaal no close (%), NIFTY 1-min data thi."""
    import nifty_analyzer as v1
    to_d = now().date()
    body = {"securityId": v1.NIFTY_SECURITY_ID, "exchangeSegment": "IDX_I", "instrument": "INDEX",
            "interval": "1", "fromDate": f"{to_d - dt.timedelta(days=7)} 09:15:00", "toDate": f"{to_d} 15:30:00"}
    df = v1._to_df(pt.post("/charts/intraday", body))
    df["ts"] = df["time"] + dt.timedelta(hours=5, minutes=30)
    today = df[df.ts.dt.date == to_d]
    prev = df[df.ts.dt.date < to_d]
    if today.empty or prev.empty:
        return None
    pc, op = float(prev.close.iloc[-1]), float(today.open.iloc[0])
    return (op - pc) / pc * 100


def open_straddle(st):
    expiry = pick_expiry()
    time.sleep(3)
    chain = fetch_chain(expiry)
    spot = chain["last_price"]
    atm = round(spot / STEP) * STEP
    legs = []
    for opt in ("ce", "pe"):
        ltp, bid, ask = quote(chain, atm, opt)
        if not ltp:
            raise RuntimeError(f"{atm} {opt} no bhav nathi")
        sell = bid if bid > 0 else ltp                    # vechie etle bid par
        legs.append({"opt": opt, "strike": atm, "sell": round(sell, 2),
                     "sl": round(sell * (1 + LEG_SL_PCT / 100), 2), "open": True, "exit": None, "why": None})
    st.update(legs=legs, expiry=expiry, spot0=spot, entry_time=str(now())[:19])
    save(st)
    credit = sum(l["sell"] for l in legs)
    msg = (f"STRADDLE SELL (paper) {NAME} {expiry} {atm}\n"
           f"CE vechyo {legs[0]['sell']:.2f} (SL {legs[0]['sl']:.2f})\n"
           f"PE vechyo {legs[1]['sell']:.2f} (SL {legs[1]['sl']:.2f})\n"
           f"Kul credit {credit:.2f} = Rs.{credit * LOT_SIZE:,.0f} (1 lot) | {NAME} {spot:.1f}")
    telegram(msg)
    log(msg.replace("\n", " | "))


def leg_pnl(l):
    return (l["sell"] - l["exit"]) * LOT_SIZE


def manage(st):
    chain = fetch_chain(st["expiry"])
    t = now().time()
    for l in st["legs"]:
        if not l["open"]:
            continue
        ltp, bid, ask = quote(chain, l["strike"], l["opt"])
        if not ltp:
            continue
        buy_px = ask if ask > 0 else ltp                  # bandh karva kharidvu -> ask par
        if ltp >= l["sl"]:
            l.update(open=False, exit=round(buy_px, 2), why="SL")
            save(st)
            msg = (f"LEG SL {l['opt'].upper()} {l['strike']}: kharidyo {buy_px:.2f} (vechyo {l['sell']:.2f}) "
                   f"-> Rs.{leg_pnl(l):,.0f}")
            telegram(f"{NAME} straddle: " + msg)
            log(msg)
        elif t >= EXIT_AT:
            l.update(open=False, exit=round(buy_px, 2), why="EOD")
            save(st)
    if not any(l["open"] for l in st["legs"]):
        finish(st)


def finish(st):
    legs = st["legs"]
    gross = sum(leg_pnl(l) for l in legs)
    turnover = sum(l["sell"] + l["exit"] for l in legs) * LOT_SIZE
    sold = sum(l["sell"] for l in legs) * LOT_SIZE
    cost = BROKER_PER_ORDER * 2 * len(legs) + turnover * OTHER_PCT / 100 + sold * STT_SELL_PCT / 100
    net = round(gross - cost)
    row = {"date": st["date"], "entry_time": st["entry_time"], "exit_time": str(now())[:19],
           "expiry": st["expiry"], "strike": legs[0]["strike"], "spot0": st["spot0"],
           "ce_sell": legs[0]["sell"], "ce_exit": legs[0]["exit"], "ce_why": legs[0]["why"],
           "pe_sell": legs[1]["sell"], "pe_exit": legs[1]["exit"], "pe_why": legs[1]["why"],
           "net_rs_1lot": net}
    new = not os.path.exists(TRADES_CSV)
    with open(TRADES_CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)
    st["done"] = True
    save(st)
    import pandas as pd
    t = pd.read_csv(TRADES_CSV)
    msg = (f"{NAME} STRADDLE puro. Aaj nu paper P&L (1 lot, charges baad): Rs.{net:,}\n"
           f"CE {legs[0]['sell']:.2f}->{legs[0]['exit']:.2f} ({legs[0]['why']}) | "
           f"PE {legs[1]['sell']:.2f}->{legs[1]['exit']:.2f} ({legs[1]['why']})\n"
           f"Sharu thi: {len(t)} divas | Rs.{t.net_rs_1lot.sum():,} | win {100 * (t.net_rs_1lot > 0).mean():.0f}%")
    telegram(msg)
    log(msg.replace("\n", " | "))


def main():
    if now().weekday() >= 5:
        log("Aaje market band (Shani/Ravi).")
        return
    if dhan_token.can_auto():
        dhan_token.generate_token(notify_on_fail=True)
    st = load()
    if st.get("done"):
        log("Aaj no straddle puro thai gayo chhe.")
        return
    log(f"{NAME} straddle paper bot sharu. Koi real order nathi jato.")
    while now().time() < ENTRY_AT:
        sleep_to_next_tick()
    errors = 0
    while True:
        t = now().time()
        if t >= END_AT:
            if st.get("legs") and not st.get("done"):
                for l in st["legs"]:
                    if l["open"]:
                        l.update(open=False, exit=l["exit"] or l["sl"], why="FORCE")
                finish(st)
            return
        try:
            if not st.get("legs"):
                if now().weekday() in SKIP_WEEKDAYS:
                    log("Aaje skip divas (weekday filter) - straddle nahi.")
                    telegram(f"{NAME} straddle: aaje skip divas (weekday filter) - trade nahi.")
                    st["done"] = True
                    save(st)
                    return
                if GAP_MAX_PCT is not None and "gap" not in st:
                    g = gap_pct()
                    st["gap"] = g
                    save(st)
                    if g is not None and abs(g) > GAP_MAX_PCT:
                        msg = f"{NAME} straddle: aaje gap {g:+.2f}% (> {GAP_MAX_PCT}%) - trade NAHI (gap filter)."
                        log(msg)
                        telegram(msg)
                        st["done"] = True
                        save(st)
                        return
                if t <= dt.time(10, 0):
                    open_straddle(st)
                else:
                    log("10:00 sudhi entry na thai - aaje straddle nahi.")
                    return
            elif not st.get("done"):
                manage(st)
            else:
                return
            errors = 0
        except SystemExit:
            raise
        except Exception as e:
            errors += 1
            log(f"Error (fari try): {e}")
            with open(LOG_TXT, "a") as f:
                f.write(traceback.format_exc() + "\n")
            if errors == 3:
                telegram(f"{NAME} straddle bot error: {e}")
        sleep_to_next_tick()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Band karyu (Ctrl+C).")
