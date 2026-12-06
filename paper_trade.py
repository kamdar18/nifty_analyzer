"""
NIFTY PAPER TRADING - Setup E (15-min signal, 1-min management) - AUTOMATIC

Savare 9:15 pehla chalu karo (ke run_paper.bat ne Task Scheduler thi auto-start karo).
Pachhi aakho divas jaate:
  * Dar 15 min (9:30, 9:45, ...) navi 15-min candle par signal check kare
  * Signal aave to Dhan na SACHA option bhav (ask) par "paper" BUY kare - koi order nathi jato
  * Dar 1 minute sacho bhav (bid) jove: SL / T1 (adhi qty) / T2 / 3:15 exit
  * SL pachhi 1 kalak (4 candles) rah jove
  * 3:31 e divas no hisaab batavi ne band thay

Files (aa j folder ma):
  paper_trades.csv  - dar puro thayelo trade (real bhav + backtest model no bhav sarkhamani mate)
  paper_log.txt     - aakha divas ni ghatna
  paper_state.json  - chalu trade (script band thai jaay to fari chalu karta trade yaad rahe)

KOI REAL ORDER NATHI MUKATO. Aa fakt test chhe.
"""

import csv
import json
import os
import sys
import time
import datetime as dt
import traceback

import pandas as pd
import requests

from notify import load_env, telegram
load_env()   # .env file (server mate) - Windows ma setx vaala variable pan chale

import dhan_token
import nifty_analyzer as v1
import nifty_analyzer_v2 as v2
import backtest_options as bo
from nifty_options import Pricer, choose_strike, bs_price, LOT_SIZE

# ------------------------------------------------------------------ Setup E settings (backtest mujab)
CFG = bo.SETUPS["E_intra15"]
ENTRY_FROM, ENTRY_TO = bo.INTRA_ENTRY_FROM, bo.INTRA_ENTRY_TO     # 9:30 - 14:30
EXIT_AT = bo.INTRA_EXIT                                            # 15:15
MARKET_OPEN, MARKET_CLOSE = dt.time(9, 15), dt.time(15, 31)
BAR_MIN = 15
# 1 lot ma adhi qty vechi na shakay:
#   "lock_t1" = T1 aave tyare SL T1 par, pachhi T2 par akho lot vecho (ke niche aave to T1 par)
#   "half"    = 2+ lot mate: T1 par adhi qty, baaki SL cost par
EXIT_MODE = "lock_t1"
# Main trade no SL vaage tyare ulṭo trade (REVERSE) - chart confirm kare to j:
#   None    = reverse band
#   "score" = 15-min score juni baaju strong na rahe (CE fail -> score <= 0)
#   "rsi"   = RSI 50 ni ulṭi baaju
#   "brk"   = NIFTY signal candle no low (CE) / high (PE) todi chuke
#   "any"   = confirmation vagar
# Kayo rakhvo e backtest (R_lock_rev*) na result pachhi nakki karvanu.
# SL/T1/T2 kya check karvu:
#   "nifty"   = NIFTY na level par (backtest jevu; option bhav na IV/spread ghoghaat thi vahelu SL nahi)
#   "premium" = option na bhav par (juni rit)
STOP_BASIS = "nifty"
HARD_SL_PCT = 55.0   # suraksha: premium buy thi 55% niche jaay to NIFTY level game te hoy, exit
REVERSE_MODE = "any"
# RUPIYA TRAILING SL (1 lot no nafo): (nafo pahonche, SL kya) ; chhella step pachhi peak - TRAIL_GAP_RS
TRAIL_STEPS_RS = [(700, 500), (1000, 700), (1200, 900)]
TRAIL_GAP_RS = 300


def trail_lock_rs(peak_rs):
    """Sauthi uncha nafa (Rs, 1 lot) mujab pakko nafo (Rs) - None etle haju trail nathi."""
    lock = None
    for reach, keep in TRAIL_STEPS_RS:
        if peak_rs >= reach:
            lock = keep
    if TRAIL_STEPS_RS and peak_rs > TRAIL_STEPS_RS[-1][0]:
        lock = max(lock or 0, peak_rs - TRAIL_GAP_RS)
    return lock     # backtest: +2.86L, PF 1.26, 9/9 quarter nafa ma

HERE = os.path.dirname(os.path.abspath(__file__))
TRADES_CSV = os.path.join(HERE, "paper_trades.csv")
LOG_TXT = os.path.join(HERE, "paper_log.txt")
STATE_JSON = os.path.join(HERE, "paper_state.json")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


# ------------------------------------------------------------------ utils
def now_ist():
    return dt.datetime.now(IST).replace(tzinfo=None)


def log(msg):
    line = f"{now_ist():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    with open(LOG_TXT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def save_state(st):
    with open(STATE_JSON, "w") as f:
        json.dump(st, f, indent=2, default=str)


def load_state():
    if os.path.exists(STATE_JSON):
        with open(STATE_JSON) as f:
            st = json.load(f)
        if st.get("date") == str(now_ist().date()):
            return st
    return {"date": str(now_ist().date()), "pos": None, "cooldown_until": None,
            "last_bar": None, "day_pnl": 0}


def sleep_to_next_minute():
    n = now_ist()
    nxt = (n + dt.timedelta(minutes=1)).replace(second=5, microsecond=0)
    time.sleep(max((nxt - n).total_seconds(), 1))


_last_refresh = [0.0]


_last_sync = [0.0]


def post(path, body):
    # Nivesh mode: dar minute Nivesh nu taazu token vaancho (Nivesh RenewToken kare to pan chale)
    if dhan_token.nivesh_token.configured() and time.time() - _last_sync[0] > 60:
        _last_sync[0] = time.time()
        dhan_token.generate_token(notify_on_fail=False)
    r = requests.post(f"{v1.DHAN_BASE}{path}", headers=v1._headers(), json=body, timeout=20)
    if r.status_code in (401, 403) and dhan_token.can_auto() and time.time() - _last_refresh[0] > 120:
        _last_refresh[0] = time.time()
        log("Token kaam nathi kartu - navu token auto-generate karu chhu...")
        if dhan_token.generate_token():
            log("Navu token malyu.")
            telegram("NIFTY bot: Dhan token expire thayu hatu, navu token jaate banavyu.")
            r = requests.post(f"{v1.DHAN_BASE}{path}", headers=v1._headers(), json=body, timeout=20)
    if r.status_code in (401, 403):
        msg = "Dhan ACCESS TOKEN expire / khotu chhe. Navu token set karo ane fari chalavo."
        telegram("NIFTY bot STOP: " + msg)
        raise SystemExit(msg)
    r.raise_for_status()
    return r.json()


# ------------------------------------------------------------------ data
def fetch_15m():
    to_d = now_ist().date()
    body = {"securityId": v1.NIFTY_SECURITY_ID, "exchangeSegment": "IDX_I", "instrument": "INDEX",
            "interval": "15", "fromDate": f"{to_d - dt.timedelta(days=30)} 09:15:00",
            "toDate": f"{to_d} 15:30:00"}
    df = v1._to_df(post("/charts/intraday", body))
    df = bo.prepare(df)
    # fakt PURI thayeli candles rakho
    done = df["ts"] + pd.Timedelta(minutes=BAR_MIN) <= pd.Timestamp(now_ist())
    return df[done].reset_index(drop=True)


_expiry_cache = {}


def get_expiry():
    d = now_ist().date()
    if d not in _expiry_cache:
        js = post("/optionchain/expirylist",
                  {"UnderlyingScrip": int(v1.NIFTY_SECURITY_ID), "UnderlyingSeg": "IDX_I"})
        exps = sorted(js["data"])
        _expiry_cache[d] = next(e for e in exps
                                if (dt.date.fromisoformat(e) - d).days >= CFG["min_dte"])
        time.sleep(3)
    return _expiry_cache[d]


_last_chain_call = [0.0]


def fetch_chain(expiry):
    wait = 3.2 - (time.time() - _last_chain_call[0])   # Dhan limit: 1 / 3 sec
    if wait > 0:
        time.sleep(wait)
    _last_chain_call[0] = time.time()
    js = post("/optionchain", {"UnderlyingScrip": int(v1.NIFTY_SECURITY_ID),
                               "UnderlyingSeg": "IDX_I", "Expiry": expiry})
    return js["data"]


_vix_prev = [None]


def prev_vix():
    if _vix_prev[0] is None:
        try:
            d = now_ist().date()
            vdf = bo._ist(bo._hist(bo.VIX_SECURITY_ID, d - dt.timedelta(days=10), d))
            _vix_prev[0] = float(vdf[vdf["date"] < d]["close"].iloc[-1])
        except Exception:
            _vix_prev[0] = 16.0
    return _vix_prev[0]


# ------------------------------------------------------------------ trade logic
def check_signal(st):
    df = fetch_15m()
    if len(df) < 210:
        log("15-min data ochho chhe, signal skip.")
        return
    i = len(df) - 1
    bar = df.iloc[i]
    if bar["date"] != now_ist().date():
        log("Aaj ni haju koi candle nathi.")
        return
    bar_key = str(bar["ts"])
    if st["last_bar"] == bar_key:
        return
    st["last_bar"] = bar_key
    s = v1.score_row(df, i)
    side = 1 if s >= v1.SCORE_THRESHOLD else (-1 if s <= -v1.SCORE_THRESHOLD else 0)
    msg = f"Candle {bar['ts']:%H:%M}  close={bar.close:.1f}  score={s}"
    t = now_ist().time()
    if side == 0:
        return log(msg + "  -> NO TRADE")
    if not v2.allowed(df, i, side):
        return log(msg + "  -> NO TRADE (EMA200 filter)")
    if not (ENTRY_FROM <= t <= ENTRY_TO):
        return log(msg + "  -> signal chhe pan entry samay (9:30-14:30) bahar")
    if st["cooldown_until"] and now_ist() < dt.datetime.fromisoformat(st["cooldown_until"]):
        return log(msg + f"  -> SL pachhi cooldown {st['cooldown_until'][11:16]} sudhi")
    open_trade(st, side, float(bar.atr14), s, sig_low=float(bar.low), sig_high=float(bar.high))


def open_trade(st, side, atr15, score, kind="main", sig_low=None, sig_high=None):
    opt = "ce" if side == 1 else "pe"
    expiry = get_expiry()
    chain = fetch_chain(expiry)
    spot = chain["last_price"]
    strike, o = choose_strike(chain, opt)
    ltp = o["last_price"]
    ask = o.get("top_ask_price") or 0
    buy = ask if ask > 0 else ltp                       # real: ask par kharidi
    pr = Pricer(o, opt, strike, spot, expiry)
    idx_sl = spot - side * v1.ATR_SL_MULT * atr15
    sl_p = max(pr.price(idx_sl), buy * (1 - CFG["sl_cap"] / 100))
    risk = buy - sl_p
    t1, t2 = buy + CFG["rr"][0] * risk, buy + CFG["rr"][1] * risk

    # backtest model aa trade ne ketla ma kharidat? (sarkhamani mate)
    exp_dt = dt.datetime.combine(dt.date.fromisoformat(expiry), dt.time(15, 30))
    days = max((exp_dt - now_ist()).total_seconds() / 86400, 0.01)
    model_iv = prev_vix() * bo.IV_SCALE
    model_buy = bs_price(spot, strike, days / 365, model_iv, opt)

    st["pos"] = {"opt": opt, "side": side, "expiry": expiry, "strike": strike,
                 "name": f"NIFTY {expiry} {int(strike)} {opt.upper()}",
                 "entry_time": str(now_ist())[:19], "spot": spot, "score": score,
                 "buy": round(buy, 2), "sl": round(sl_p, 2), "t1": round(t1, 2), "t2": round(t2, 2),
                 "stop": round(sl_p, 2), "booked": None,
                 "real_iv": o.get("implied_volatility"), "model_iv": round(model_iv, 2),
                 "model_buy": round(model_buy, 2),
                 "kind": kind, "atr15": atr15, "sig_low": sig_low, "sig_high": sig_high,
                 "iv": pr.iv, "offset": pr.offset, "days_left0": pr.days_left, "spot0": spot}
    p_ = st["pos"]
    lv = [nifty_level(p_, x) for x in (sl_p, t1, t2)]
    f_ = lambda v: f"{v:.0f}" if v else "-"
    lvtxt = f"NIFTY levels: SL {f_(lv[0])} | T1 {f_(lv[1])} | T2 {f_(lv[2])}"
    p_["lv_txt"] = lvtxt
    save_state(st)
    tag = "REVERSE BUY" if kind == "reverse" else "PAPER BUY"
    telegram(f"{tag} {st['pos']['name']}\nBuy {buy:.2f}\nSL {sl_p:.2f} | T1 {t1:.2f} | T2 {t2:.2f}\n"
             f"NIFTY {spot:.1f} | score {score}\n{lvtxt}\n1 lot risk Rs.{risk * LOT_SIZE:,.0f}")
    log("*" * 60)
    log(f"{tag}  {st['pos']['name']}  @ {buy:.2f}   (NIFTY {spot:.1f}, score {score})")
    log(f"           SL {sl_p:.2f} | T1 {t1:.2f} | T2 {t2:.2f}   1 lot risk Rs.{risk * LOT_SIZE:,.0f}")
    log(f"           {lvtxt}  (exit basis: {STOP_BASIS})")
    log(f"           real IV {o.get('implied_volatility')} vs model IV {model_iv:.1f} | model premium {model_buy:.2f}")
    log("*" * 60)


def _model_price(p, nifty, days_passed):
    d0 = p["days_left0"]
    d = max(d0 - days_passed, 0.0)
    frac = d / d0 if d0 > 0 else 0.0
    return max(bs_price(nifty, p["strike"], d / 365, p["iv"], p["opt"]) + p["offset"] * frac, 0.05)


def nifty_level(p, prem, days_passed=0.0):
    """NIFTY kaya level par (model mujab) option premium == prem thay."""
    side, s0 = p["side"], p["spot0"]
    g = lambda x: _model_price(p, s0 + side * x, days_passed)   # x vadhe tem premium vadhe
    lo, hi = -3000.0, 3000.0
    if g(lo) > prem:
        return None          # aatlu niche premium model ma aave j nahi
    if g(hi) < prem:
        return None
    for _ in range(50):
        mid = (lo + hi) / 2
        if g(mid) < prem:
            lo = mid
        else:
            hi = mid
    return s0 + side * hi


def _days_passed(p):
    t0 = dt.datetime.fromisoformat(p["entry_time"])
    return max((now_ist() - t0).total_seconds() / 86400, 0.0)


def manage(st):
    p = st["pos"]
    chain = fetch_chain(p["expiry"])
    o = (chain["oc"].get(f"{p['strike']:.6f}") or {}).get(p["opt"]) or {}
    ltp = o.get("last_price")
    if not ltp:
        return log("Option bhav na malyo, aagli minute fari try.")
    bid = o.get("top_bid_price") or ltp
    t = now_ist().time()

    t1_done = p.get("t1_hit", False) or p["booked"] is not None
    spot = chain.get("last_price")

    # ---- Rupiya trailing SL (option bhav par)
    pnl_now = (ltp - p["buy"]) * LOT_SIZE
    peak = max(p.get("peak_rs", 0.0), pnl_now)
    if peak > p.get("peak_rs", 0.0):
        p["peak_rs"] = peak
        lock = trail_lock_rs(peak)
        if lock is not None and lock > p.get("trail_lock_rs", -1e9):
            first = "trail_lock_rs" not in p
            p["trail_lock_rs"] = lock
            save_state(st)
            if first or lock - p.get("trail_msg_rs", 0) >= 200:
                p["trail_msg_rs"] = lock
                save_state(st)
                telegram(f"TRAIL SL {p['name']}\nNafo Rs.{peak:,.0f} sudhi gayo. Have SL = Rs.{lock:,.0f} nafo pakko "
                         f"(premium {p['buy'] + lock / LOT_SIZE:.2f})")
                log(f"TRAIL  {p['name']}  peak Rs.{peak:,.0f} -> SL Rs.{lock:,.0f} (premium {p['buy'] + lock / LOT_SIZE:.2f})")
    lock = p.get("trail_lock_rs")
    if lock is not None and pnl_now <= lock:
        return close_trade(st, bid if bid > 0 else ltp, "TRAIL", spot=spot)

    if STOP_BASIS == "nifty" and spot and "iv" in p:
        dp = _days_passed(p)
        side = p["side"]
        lv_stop = nifty_level(p, p["stop"], dp)
        lv_t1 = nifty_level(p, p["t1"], dp)
        lv_t2 = nifty_level(p, p["t2"], dp)
        hit_stop = (lv_stop is not None and side * (spot - lv_stop) <= 0) or \
                   ltp <= p["buy"] * (1 - HARD_SL_PCT / 100)
        hit_t1 = lv_t1 is not None and side * (spot - lv_t1) >= 0
        hit_t2 = lv_t2 is not None and side * (spot - lv_t2) >= 0
        sl_exit = bid if bid > 0 else ltp
    else:
        hit_stop, hit_t1, hit_t2 = ltp <= p["stop"], ltp >= p["t1"], ltp >= p["t2"]
        sl_exit = min(bid, p["stop"]) if bid > 0 else p["stop"]
    if hit_stop:
        why = "SL" if not t1_done else ("T1-lock" if EXIT_MODE == "lock_t1" else "T1+cost")
        return close_trade(st, sl_exit, why, spot=spot)
    if not t1_done and hit_t1:
        p["t1_hit"] = True
        if EXIT_MODE == "half":
            p["booked"] = round(bid if bid > 0 else ltp, 2)
            p["stop"] = p["buy"]
            msg = f"Adhi qty {p['booked']:.2f} par book. SL have cost {p['buy']:.2f}"
        else:
            p["stop"] = p["t1"]
            msg = f"Kai vechyu nathi. SL have T1 {p['t1']:.2f} par (nafo pakko). T2 {p['t2']:.2f} sudhi rakhiye."
        save_state(st)
        telegram(f"T1 HIT {p['name']}\n{msg}")
        log(f"T1 HIT  {p['name']}  {msg}")
        t1_done = True
    if t1_done and hit_t2:
        return close_trade(st, bid if bid > 0 else ltp, "T2")
    if t >= EXIT_AT:
        return close_trade(st, bid if bid > 0 else ltp, "T1+EOD" if t1_done else "EOD")


def reverse_ok(p, spot):
    """Chart confirm kare chhe ke ulṭo trade levo? (backtest na reverse_confirm jevu j)"""
    if REVERSE_MODE == "any":
        return True
    if REVERSE_MODE == "brk":
        if spot is None or p.get("sig_low") is None:
            return False
        return spot < p["sig_low"] if p["side"] == 1 else spot > p["sig_high"]
    df = fetch_15m()
    if len(df) < 210:
        return False
    return bo.reverse_confirm(REVERSE_MODE, df, len(df) - 1, p["side"], df.iloc[-1], spot or 0)


def _append_csv(row):
    if os.path.exists(TRADES_CSV):
        with open(TRADES_CSV, newline="") as f:
            header = next(csv.reader(f), [])
        if header != list(row):          # juni file ma navo column (kind) nathi -> file update
            old = pd.read_csv(TRADES_CSV)
            for c in row:
                if c not in old:
                    old[c] = "main" if c == "kind" else None
            old[list(row)].to_csv(TRADES_CSV, index=False)
    new = not os.path.exists(TRADES_CSV)
    with open(TRADES_CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


def close_trade(st, exit_p, why, spot=None):
    p = st["pos"]
    buy = p["buy"]
    if p["booked"] is not None:
        gross = ((p["booked"] - buy) + (exit_p - buy)) / 2
        sell_avg = (p["booked"] + exit_p) / 2
    else:
        gross, sell_avg = exit_p - buy, exit_p
    costs = bo.BROKERAGE_PER_LOT / LOT_SIZE + sell_avg * bo.STT_PCT / 100   # slippage real bid/ask ma aavi gayu
    net = round((gross - costs) * LOT_SIZE)
    row = {"date": st["date"], "entry_time": p["entry_time"], "exit_time": str(now_ist())[:19],
           "option": p["name"], "score": p["score"], "nifty_at_entry": p["spot"],
           "buy": buy, "sl": p["sl"], "t1": p["t1"], "t2": p["t2"],
           "t1_booked": p["booked"], "exit": round(exit_p, 2), "why": why, "net_rs_1lot": net,
           "real_iv": p["real_iv"], "model_iv": p["model_iv"], "model_buy": p["model_buy"],
           "kind": p.get("kind", "main")}
    _append_csv(row)
    st["day_pnl"] += net
    if why == "SL":
        st["cooldown_until"] = str(now_ist() + dt.timedelta(minutes=CFG["cooldown"] * BAR_MIN))[:19]
    st["pos"] = None
    save_state(st)
    telegram(f"EXIT {why} {p['name']}\nExit {exit_p:.2f} (buy {buy:.2f})\nP&L 1 lot: Rs.{net:,}\nAaj nu total: Rs.{st['day_pnl']:,}")
    log(f"EXIT {why}  {p['name']}  @ {exit_p:.2f}   P&L 1 lot: Rs.{net:,}   | aaj nu total Rs.{st['day_pnl']:,}")

    # ---- REVERSE: main trade no SL -> chart confirm kare to ulṭo trade (ek j vaar)
    if (why == "SL" and REVERSE_MODE and p.get("kind", "main") == "main"
            and now_ist().time() <= ENTRY_TO):
        try:
            if reverse_ok(p, spot):
                st["cooldown_until"] = None
                log(f"REVERSE: chart confirm ({REVERSE_MODE}) - ulṭo trade lau chhu.")
                open_trade(st, -p["side"], p.get("atr15") or 0, -p["score"], kind="reverse")
            else:
                log(f"REVERSE nahi: chart confirm na karyu ({REVERSE_MODE}).")
        except Exception as e:
            log(f"Reverse error: {e}")


def day_summary(st):
    msg = f"Divas puro. Aaj nu paper P&L (1 lot): Rs.{st['day_pnl']:,}"
    if os.path.exists(TRADES_CSV):
        t = pd.read_csv(TRADES_CSV)
        msg += f"\nSharu thi: {len(t)} trades | Rs.{t.net_rs_1lot.sum():,} | win {100 * (t.net_rs_1lot > 0).mean():.0f}%"
    telegram(msg)
    log("=" * 60)
    log(f"AAJ NU PAPER P&L (1 lot): Rs.{st['day_pnl']:,}")
    if os.path.exists(TRADES_CSV):
        t = pd.read_csv(TRADES_CSV)
        w = t[t.net_rs_1lot > 0].net_rs_1lot.sum()
        l = -t[t.net_rs_1lot <= 0].net_rs_1lot.sum()
        log(f"Sharu thi atyar sudhi: {len(t)} trades | total Rs.{t.net_rs_1lot.sum():,} | "
            f"win {100 * (t.net_rs_1lot > 0).mean():.0f}% | PF {w / l if l else float('nan'):.2f}")
        log(f"Buy price: real sarerash {t.buy.mean():.1f} vs backtest model {t.model_buy.mean():.1f}")
    log("=" * 60)


# ------------------------------------------------------------------ main loop
def main():
    if dhan_token.can_auto():
        if dhan_token.generate_token():
            log("Dhan token taiyar (" + ("Nivesh mathi" if dhan_token.nivesh_token.configured() else "PIN + TOTP") + ").")
        else:
            log("Token auto-generate na thayu - .env vaalu junu token vapru chhu.")
    v1._headers()   # token check
    n = now_ist()
    if n.weekday() >= 5:
        log("Aaje market band (Shani/Ravi).")
        return
    st = load_state()
    if st["pos"]:
        log(f"Chalu paper trade yaad chhe: {st['pos']['name']} @ {st['pos']['buy']}")
    log("Paper trading sharu (Setup E). Koi real order nathi jato. Band karva Ctrl+C.")
    telegram("NIFTY paper bot chalu thayo (Setup E). Koi real order nathi jato.")

    while now_ist().time() < MARKET_OPEN:
        sleep_to_next_minute()

    no_data_checks = 0
    while True:
        n = now_ist()
        if n.time() >= MARKET_CLOSE:
            if st["pos"]:   # 3:15 exit chukay gayu hoy to
                try:
                    manage(st)
                except Exception:
                    pass
            day_summary(st)
            return
        try:
            if st["pos"]:
                manage(st)
            if n.minute % BAR_MIN == 0 and n.time() >= dt.time(9, 30) and not st["pos"]:
                before = st["last_bar"]
                check_signal(st)
                save_state(st)
                if st["last_bar"] == before or st["last_bar"] is None:
                    no_data_checks += 1
                    if no_data_checks >= 3 and n.time() >= dt.time(10, 0) and st["day_pnl"] == 0:
                        log("Aaje navi candle nathi aavti - kadach market holiday chhe. Band karu chhu.")
                        telegram("Aaje navi candle nathi - kadach market holiday. Bot band.")
                        return
                else:
                    no_data_checks = 0
        except SystemExit:
            raise
        except Exception as e:
            log(f"Error (aagli minute fari try): {e}")
            telegram(f"NIFTY bot error (fari try kare chhe): {e}", key="err", every_sec=1800)
            with open(LOG_TXT, "a") as f:
                f.write(traceback.format_exc() + "\n")
        sleep_to_next_minute()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Band karyu (Ctrl+C). Chalu trade paper_state.json ma save chhe.")
