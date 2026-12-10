"""
NIFTY FOOTPRINT (ORDER FLOW) - PAPER BOT + DATA RECORDER. KOI REAL ORDER NATHI JATO.

Shu kare:
  1) Dhan live feed (websocket) thi NIFTY FUTURES no dar ~second no data (bhav, volume, bid/ask, OI)
     orderflow_data/YYYY-MM-DD.csv ma SAVE kare (pachhi backtest mate).
  2) Ema thi 5-min FOOTPRINT banave: dar 5 point na bhav par kharidi (ask par trade) vs vechaan (bid par trade).
     Footprint orderflow_bars/YYYY-MM-DD.csv ma save.
  3) Video na 2 signal par PAPER trade (ATM option BUY, NIFTY futures level par SL / target):
       ABSORPTION : candle na niche na 2 bhav par sellers 3x+ vadhu, chhata candle lili ane upar band
                    -> sellers shoshaya -> CE.   (ulṭu upar -> PE)
       IMBALANCE  : 3+ bhav ek upar ek ma buyers 3x+ (diagonal) + delta plus + lili candle -> CE (ulṭu -> PE)
     SL = signal candle na low/high thi 3 point bahar (max 30 point), Target = 2R, 15:15 e exit.
     Divas ma max 4 trade, ek vakhte ek j. Entry 9:30 - 14:45.

  4) ICEBERG / CHHUPI DIVAL (video "DeepDOM"): ek j bhav par bahu volume trade thay, pan dekhati quantity
     nani j rahe (vaaramvaar bharay) ane bhav e level todi na shake -> chhupo moto order. Telegram alert +
     orderflow_events/ ma nondh. Dival TUTE to pan alert. (Haal FAKT nondh - trade nahi; pachhi data thi test.)

NOTE: Dhan feed tick-by-tick nathi (snapshot) - kharidi/vechaan ANDAAJ thi (bhav ask par = kharidi, bid par = vechaan).
Files: orderflow_data/, orderflow_bars/, paper_flow_trades.csv, paper_flow_log.txt
"""
import csv
import datetime as dt
import json
import os
import struct
import threading
import time
import traceback
from collections import defaultdict

import requests
import websocket

from notify import load_env, telegram
load_env()
import dhan_token
import paper_trade as pt
from nifty_options import LOT_SIZE

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "orderflow_data")
BARS_DIR = os.path.join(HERE, "orderflow_bars")
EVENTS_DIR = os.path.join(HERE, "orderflow_events")
TRADES_CSV = os.path.join(HERE, "paper_flow_trades.csv")
LOG_TXT = os.path.join(HERE, "paper_flow_log.txt")
SCRIP_CSV = os.path.join(HERE, "cache_scrip_master.csv")
SCRIP_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
WSS = "wss://api-feed.dhan.co"

BAR_MIN = 5
ROW = 5.0                 # footprint row = 5 point
IMB = 3.0                 # 3x = imbalance
STACK = 3                 # 3 row ek saathe
ENTRY_FROM, ENTRY_TO = dt.time(9, 30), dt.time(14, 45)
EXIT_AT, END_AT = dt.time(15, 15), dt.time(15, 31)
MAX_TRADES = 4
SL_BUF, MAX_RISK, MIN_RISK, RR = 3.0, 30.0, 8.0, 2.0
STEP = 50
SLIP = 1.0

ICE_MULT = 5.0           # trade thayelu >= 5 x sauthi vadhu dekhatu = chhupo order
ICE_MIN = 65 * 40        # ochha ma ochha 40 lot trade thay
ICE_HOLD_SEC = 20        # level ochha ma ochha 20 sec take

for d in (DATA_DIR, BARS_DIR, EVENTS_DIR):
    os.makedirs(d, exist_ok=True)


def now():
    return pt.now_ist()


def log(msg):
    line = f"{now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    with open(LOG_TXT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ------------------------------------------------------------------ instrument
def nifty_future():
    """Sauthi najik NIFTY futures (expiry aaje hoy to aagla mahina no). Return (security_id, symbol)."""
    fresh = os.path.exists(SCRIP_CSV) and time.time() - os.path.getmtime(SCRIP_CSV) < 20 * 3600
    if not fresh:
        r = requests.get(SCRIP_URL, timeout=120)
        r.raise_for_status()
        with open(SCRIP_CSV, "wb") as f:
            f.write(r.content)
    import pandas as pd
    df = pd.read_csv(SCRIP_CSV, low_memory=False)
    c = {k.upper(): k for k in df.columns}
    inst, sym = df[c["SEM_INSTRUMENT_NAME"]].astype(str), df[c["SEM_TRADING_SYMBOL"]].astype(str)
    exch = df[c["SEM_EXM_EXCH_ID"]].astype(str)
    fut = df[(inst == "FUTIDX") & (exch == "NSE") & (sym.str.split("-").str[0] == "NIFTY")].copy()
    fut["exp"] = pd.to_datetime(fut[c["SEM_EXPIRY_DATE"]]).dt.date
    fut = fut[fut.exp > now().date()].sort_values("exp")
    if fut.empty:
        raise RuntimeError("NIFTY futures scrip master ma na malyo")
    row = fut.iloc[0]
    return str(int(row[c["SEM_SMST_SECURITY_ID"]])), str(row[c["SEM_TRADING_SYMBOL"]])


# ------------------------------------------------------------------ live state (websocket thread lakhe)
class Flow:
    def __init__(self):
        self.lock = threading.Lock()
        self.ltp = None
        self.prev = None            # (volume, ltp, bid, ask)
        self.side = 0
        self.bar = None             # chalu 5-min bar
        self.closed = []            # puri thayeli bars
        self.last_pkt = 0.0
        self.rows = []
        self.fh = None
        self.events = []
        self.ice = {"ask": None, "bid": None}    # {"px","traded","maxvis","t0","alerted"}

    def bar_start(self, t):
        m = (t.minute // BAR_MIN) * BAR_MIN
        return t.replace(minute=m, second=0, microsecond=0)

    def on_full(self, data):
        if len(data) < 162 or data[0] != 8:
            return
        (_, _, _, sid, ltp, ltq, ltt, atp, vol, tsq, tbq, oi, oih, oil,
         op, cl, hi, lo, depth) = struct.unpack("<BHBIfHIfIIIIIIffff100s", data[:162])
        d = [struct.unpack("<IIHHff", depth[i * 20:(i + 1) * 20]) for i in range(5)]
        bid, ask, bq, aq = d[0][4], d[0][5], d[0][0], d[0][1]
        ltp, bid, ask = round(ltp, 2), round(bid, 2), round(ask, 2)
        t = now()
        with self.lock:
            self.last_pkt = time.time()
            self.rows.append([f"{t:%H:%M:%S.%f}"[:12], round(ltp, 2), ltq, ltt, vol, tbq, tsq, oi,
                              round(bid, 2), bq, round(ask, 2), aq,
                              "|".join(f"{x[4]:.2f}:{x[0]}" for x in d), "|".join(f"{x[5]:.2f}:{x[1]}" for x in d)])
            if self.prev is not None and dt.time(9, 15) <= t.time() < dt.time(15, 30):
                pv, pl, pb, pa = self.prev
                dv = vol - pv
                if dv > 0:
                    if pa > 0 and ltp >= pa:
                        s = 1
                    elif pb > 0 and ltp <= pb:
                        s = -1
                    elif ltp > pl:
                        s = 1
                    elif ltp < pl:
                        s = -1
                    else:
                        s = self.side
                    self.side = s or self.side
                    self.add(t, ltp, dv, s)
                    self.track_ice(t, s, dv, ltp, pb, pa, bid, ask, bq, aq)
                else:
                    self.track_ice(t, 0, 0, ltp, pb, pa, bid, ask, bq, aq)
            self.prev = (vol, ltp, bid, ask)
            self.ltp = ltp

    def add(self, t, px, dv, s):
        bs = self.bar_start(t)
        if self.bar is None or self.bar["t"] != bs:
            if self.bar is not None:
                self.closed.append(self.bar)
            self.bar = {"t": bs, "o": px, "h": px, "l": px, "c": px, "buy": 0, "sell": 0,
                        "lv": defaultdict(lambda: [0, 0])}
        b = self.bar
        b["h"], b["l"], b["c"] = max(b["h"], px), min(b["l"], px), px
        lvl = int(px // ROW * ROW)
        if s > 0:
            b["buy"] += dv
            b["lv"][lvl][0] += dv
        elif s < 0:
            b["sell"] += dv
            b["lv"][lvl][1] += dv

    def track_ice(self, t, s, dv, ltp, pb, pa, bid, ask, bq, aq):
        """Best ask par kharidi chale ane ask e j bhav par rahe = upar chhupo SELLER. Bid par ulṭu."""
        for side, lvl_prev, lvl_now, vis, hit in (("ask", pa, ask, aq, s == 1 and pa > 0 and ltp >= pa),
                                                  ("bid", pb, bid, bq, s == -1 and pb > 0 and ltp <= pb)):
            st = self.ice[side]
            if st is not None and lvl_now != st["px"]:
                self.end_ice(t, side, st, lvl_now)
                st = self.ice[side] = None
            if hit and lvl_now == lvl_prev and lvl_now > 0:
                if st is None:
                    st = self.ice[side] = {"px": lvl_now, "traded": 0, "maxvis": 0, "t0": t, "alerted": False}
                st["traded"] += dv
            if st is not None:
                st["maxvis"] = max(st["maxvis"], vis)
                held = (t - st["t0"]).total_seconds()
                if (not st["alerted"] and st["traded"] >= ICE_MIN and st["traded"] >= ICE_MULT * max(st["maxvis"], 1)
                        and held >= ICE_HOLD_SEC):
                    st["alerted"] = True
                    who = "SELLER (upar dival)" if side == "ask" else "BUYER (niche dival)"
                    self.events.append({"time": f"{t:%H:%M:%S}", "event": "ICEBERG", "side": side, "px": st["px"],
                                        "traded": st["traded"], "visible_max": st["maxvis"], "held_sec": int(held),
                                        "msg": f"ICEBERG {who} @ {st['px']:.2f}: trade {st['traded']} vs dekhatu max "
                                               f"{st['maxvis']} ({int(held)} sec take chhe)"})

    def end_ice(self, t, side, st, lvl_now):
        if not st["alerted"]:
            return
        broke = (side == "ask" and lvl_now > st["px"]) or (side == "bid" and 0 < lvl_now < st["px"])
        ev = "DIVAL TUTI" if broke else "DIVAL TAKI (bhav paachho gayo)"
        arrow = ("UPAR" if side == "ask" else "NICHE") if broke else ("NICHE" if side == "ask" else "UPAR")
        self.events.append({"time": f"{t:%H:%M:%S}", "event": "BROKEN" if broke else "HELD", "side": side,
                            "px": st["px"], "traded": st["traded"], "visible_max": st["maxvis"],
                            "held_sec": int((t - st["t0"]).total_seconds()),
                            "msg": f"{ev} @ {st['px']:.2f} -> bhav {arrow} ({st['traded']} trade pachhi)"})

    def pop_events(self):
        with self.lock:
            ev, self.events = self.events, []
        return ev

    def flush(self):
        with self.lock:
            rows, self.rows = self.rows, []
        if not rows:
            return
        fn = os.path.join(DATA_DIR, f"{now().date()}.csv")
        new = not os.path.exists(fn)
        with open(fn, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "ltp", "ltq", "ltt", "volume", "tot_buy_qty", "tot_sell_qty", "oi",
                            "bid1", "bidq1", "ask1", "askq1", "bids5", "asks5"])
            w.writerows(rows)

    def pop_closed(self):
        """Puri thayeli bars. 5-min puri thay pachhi 2 sec ma koi packet na aave to pan bar band."""
        with self.lock:
            if self.bar is not None and now() >= self.bar["t"] + dt.timedelta(minutes=BAR_MIN, seconds=2):
                self.closed.append(self.bar)
                self.bar = None
            out, self.closed = self.closed, []
        return out


FLOW = Flow()


# ------------------------------------------------------------------ footprint signal
def signal(b, hist):
    lv = b["lv"]
    if not lv or b["h"] - b["l"] < 2 * ROW:
        return None, ""
    vol = b["buy"] + b["sell"]
    avg = sum(x["buy"] + x["sell"] for x in hist[-20:]) / max(len(hist[-20:]), 1)
    rng = b["h"] - b["l"]
    levels = sorted(lv)
    bot, top = levels[:2], levels[-2:]
    bs_buy, bs_sell = sum(lv[k][0] for k in bot), sum(lv[k][1] for k in bot)
    ts_buy, ts_sell = sum(lv[k][0] for k in top), sum(lv[k][1] for k in top)
    green, red = b["c"] > b["o"], b["c"] < b["o"]
    big = vol >= avg if hist else True
    # ABSORPTION
    if big and green and b["c"] >= b["l"] + 0.6 * rng and bs_sell >= IMB * max(bs_buy, 1) and bs_sell >= 0.25 * vol:
        return 1, f"ABSORPTION niche: sellers {bs_sell} vs buyers {bs_buy}, lili candle"
    if big and red and b["c"] <= b["h"] - 0.6 * rng and ts_buy >= IMB * max(ts_sell, 1) and ts_buy >= 0.25 * vol:
        return -1, f"ABSORPTION upar: buyers {ts_buy} vs sellers {ts_sell}, laal candle"
    # STACKED IMBALANCE (diagonal: buy at p vs sell at p-ROW)
    run_b = run_s = best_b = best_s = 0
    minv = max(vol * 0.03, 1)
    for k in levels:
        below = lv.get(k - ROW, [0, 0])
        above = lv.get(k + ROW, [0, 0])
        run_b = run_b + 1 if lv[k][0] >= minv and lv[k][0] >= IMB * max(below[1], 1) else 0
        run_s = run_s + 1 if lv[k][1] >= minv and lv[k][1] >= IMB * max(above[0], 1) else 0
        best_b, best_s = max(best_b, run_b), max(best_s, run_s)
    delta = b["buy"] - b["sell"]
    if best_b >= STACK and delta > 0 and green:
        return 1, f"IMBALANCE: {best_b} row buyers 3x, delta +{delta}"
    if best_s >= STACK and delta < 0 and red:
        return -1, f"IMBALANCE: {best_s} row sellers 3x, delta {delta}"
    return None, ""


def save_bar(b, sig, why):
    fn = os.path.join(BARS_DIR, f"{now().date()}.csv")
    new = not os.path.exists(fn)
    with open(fn, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "open", "high", "low", "close", "buy", "sell", "delta", "levels", "signal", "why"])
        w.writerow([f"{b['t']:%H:%M}", b["o"], b["h"], b["l"], b["c"], b["buy"], b["sell"], b["buy"] - b["sell"],
                    json.dumps({k: v for k, v in sorted(b["lv"].items())}), sig or "", why])


def save_event(ev):
    fn = os.path.join(EVENTS_DIR, f"{now().date()}.csv")
    new = not os.path.exists(fn)
    with open(fn, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["time", "event", "side", "px", "traded", "visible_max", "held_sec", "msg"])
        if new:
            w.writeheader()
        w.writerow(ev)


# ------------------------------------------------------------------ option bhav (paper)
_exp = [None]


def pick_expiry():
    if _exp[0] is None:
        js = pt.post("/optionchain/expirylist",
                     {"UnderlyingScrip": int(pt.v1.NIFTY_SECURITY_ID), "UnderlyingSeg": "IDX_I"})
        today = now().date()
        exps = sorted(e for e in js["data"] if dt.date.fromisoformat(e) >= today)
        _exp[0] = exps[1] if dt.date.fromisoformat(exps[0]) == today and len(exps) > 1 else exps[0]
    return _exp[0]


def option_quote(k, opt, side):
    """side 'buy' -> ask, 'sell' -> bid. k=None -> chain na spot thi ATM. Return (bhav, strike).
    3 vaar try (bija bot sathe API limit takrai shake)."""
    for i in range(3):
        try:
            chain = pt.fetch_chain(pick_expiry())
            if k is None:
                k = round(float(chain["last_price"]) / STEP) * STEP
            o = (chain["oc"].get(f"{float(k):.6f}") or {}).get(opt) or {}
            ltp = o.get("last_price") or 0
            px = (o.get("top_ask_price") if side == "buy" else o.get("top_bid_price")) or ltp
            if px:
                return float(px), k
        except SystemExit:
            raise
        except Exception as e:
            log(f"option bhav error (fari try): {e}")
        time.sleep(4)
    raise RuntimeError("option bhav na malyo")


def cost_rs(buy, sell):
    return 40 + sell * LOT_SIZE * 0.001 + (buy + sell) * LOT_SIZE * 0.0005


def write_trade(tr):
    new = not os.path.exists(TRADES_CSV)
    with open(TRADES_CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(tr))
        if new:
            w.writeheader()
        w.writerow(tr)


# ------------------------------------------------------------------ websocket thread
def ws_thread(sec_id, stop):
    while not stop.is_set():
        dhan_token.generate_token(notify_on_fail=False)
        tok, cid = os.environ.get("DHAN_ACCESS_TOKEN"), os.environ.get("DHAN_CLIENT_ID")
        url = f"{WSS}?version=2&token={tok}&clientId={cid}&authType=2"

        def on_open(ws):
            ws.send(json.dumps({"RequestCode": 21, "InstrumentCount": 1,
                                "InstrumentList": [{"ExchangeSegment": "NSE_FNO", "SecurityId": sec_id}]}))
            log(f"Live feed jodayu (NIFTY FUT {sec_id}).")

        def on_message(ws, msg):
            if isinstance(msg, bytes) and msg:
                if msg[0] == 50:
                    code = struct.unpack("<H", msg[8:10])[0] if len(msg) >= 10 else None
                    log(f"Dhan e feed bandh karyu (code {code})")
                    return
                FLOW.on_full(msg)

        def on_error(ws, err):
            log(f"feed error: {err}")

        app = websocket.WebSocketApp(url, on_open=on_open, on_message=on_message, on_error=on_error)
        app.run_forever(ping_interval=20, ping_timeout=10)
        if stop.is_set():
            break
        log("Feed tutyu - 5 sec ma fari jodu chhu...")
        time.sleep(5)


# ------------------------------------------------------------------ main loop
def main():
    if now().weekday() >= 5:
        log("Aaje market band.")
        return
    dhan_token.generate_token(notify_on_fail=True)
    sec_id, sym = nifty_future()
    log(f"Footprint paper bot + recorder sharu: {sym} ({sec_id}). Koi real order nathi jato.")
    telegram(f"FOOTPRINT bot sharu (paper + data record): {sym}")
    stop = threading.Event()
    th = threading.Thread(target=ws_thread, args=(sec_id, stop), daemon=True)
    th.start()

    hist, pos, trades, last_flush, warned = [], None, 0, time.time(), False
    while True:
        t = now()
        if time.time() - last_flush > 30:
            FLOW.flush()
            last_flush = time.time()
            if t.time() > dt.time(9, 20) and time.time() - FLOW.last_pkt > 120 and not warned:
                telegram("FOOTPRINT bot: 2 minute thi live feed data nathi aavto - check karo.")
                warned = True
            elif time.time() - FLOW.last_pkt < 60:
                warned = False
        try:
            for ev in FLOW.pop_events():
                save_event(ev)
                log(ev["msg"])
                telegram(f"FOOTPRINT nondh (trade nahi): {ev['msg']}\nFUT {FLOW.ltp}",
                         key=f"ice_{ev['side']}_{ev['event']}", every_sec=300)
            for b in FLOW.pop_closed():
                sig, why = signal(b, hist)
                save_bar(b, sig, why)
                hist.append(b)
                if (sig and pos is None and trades < MAX_TRADES
                        and ENTRY_FROM <= (b["t"] + dt.timedelta(minutes=BAR_MIN)).time() <= ENTRY_TO):
                    fut = FLOW.ltp
                    sl = (b["l"] - SL_BUF) if sig == 1 else (b["h"] + SL_BUF)
                    risk = min(max(abs(fut - sl), MIN_RISK), MAX_RISK)
                    sl = fut - sig * risk
                    opt = "ce" if sig == 1 else "pe"
                    px, k = option_quote(None, opt, "buy")
                    pos = {"side": sig, "opt": opt, "strike": k, "buy": px + SLIP, "fut0": fut, "sl": sl,
                           "tgt": fut + sig * RR * risk, "t0": t, "why": why}
                    trades += 1
                    msg = (f"FOOTPRINT BUY (paper) NIFTY {k} {opt.upper()} @ {pos['buy']:.2f}\n{why}\n"
                           f"FUT {fut:.1f} | SL {sl:.1f} | Target {pos['tgt']:.1f}")
                    log(msg.replace("\n", " | "))
                    telegram(msg)
            if pos is not None:
                fut = FLOW.ltp
                hit = None
                if fut is not None:
                    if (pos["side"] == 1 and fut <= pos["sl"]) or (pos["side"] == -1 and fut >= pos["sl"]):
                        hit = "SL"
                    elif (pos["side"] == 1 and fut >= pos["tgt"]) or (pos["side"] == -1 and fut <= pos["tgt"]):
                        hit = "TARGET"
                if hit is None and t.time() >= EXIT_AT:
                    hit = "15:15"
                if hit:
                    px, _ = option_quote(pos["strike"], pos["opt"], "sell")
                    sell = max(px - SLIP, 0.05)
                    net = (sell - pos["buy"]) * LOT_SIZE - cost_rs(pos["buy"], sell)
                    pts = pos["side"] * (fut - pos["fut0"])
                    write_trade({"date": str(t.date()), "entry": f"{pos['t0']:%H:%M:%S}", "exit": f"{t:%H:%M:%S}",
                                 "opt": pos["opt"].upper(), "strike": pos["strike"], "buy": round(pos["buy"], 2),
                                 "sell": round(sell, 2), "fut_pts": round(pts, 1), "why_exit": hit,
                                 "signal": pos["why"], "net_rs_1lot": round(net)})
                    msg = (f"FOOTPRINT EXIT ({hit}) NIFTY {pos['strike']} {pos['opt'].upper()}\n"
                           f"{pos['buy']:.2f} -> {sell:.2f} | FUT {pts:+.1f} pt | Rs.{net:+,.0f} (1 lot)")
                    log(msg.replace("\n", " | "))
                    telegram(msg)
                    pos = None
        except SystemExit:
            raise
        except Exception as e:
            log(f"Error: {e}")
            with open(LOG_TXT, "a") as f:
                f.write(traceback.format_exc() + "\n")
        if t.time() >= END_AT:
            stop.set()
            FLOW.flush()
            log(f"Divas puro. Trades: {trades}")
            return
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Band karyu (Ctrl+C).")
