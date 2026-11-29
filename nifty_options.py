"""
NIFTY Option Suggester (Dhan API)
---------------------------------
Pehla NIFTY nu analysis (v1 score + v2 EMA200 filter) kare, pachhi:
  BUY signal  -> CALL (CE) kharidvano suggestion
  SELL signal -> PUT  (PE) kharidvano suggestion
ane aape:
  * Strike price + expiry
  * Buy price (premium)
  * Stop loss (premium + NIFTY level)
  * Target 1 / Target 2 (premium + NIFTY level)
  * 1 lot par risk / reward (Rs.)

Usage:
  python nifty_options.py                # daily candles par signal
  python nifty_options.py intraday 15    # 15-min candles par signal

Env variables: DHAN_CLIENT_ID, DHAN_ACCESS_TOKEN  (Dhan Data API subscription joie)

DISCLAIMER: Education / research mate. Financial advice nathi. Option buying ma
premium zero pan thai shake chhe. Pehla paper trading karo.
"""

import math
import sys
import time
import datetime as dt

import requests

import nifty_analyzer as v1
import nifty_analyzer_v2 as v2

# ------------------------------------------------------------------ Settings
LOT_SIZE = 65               # NIFTY lot (Jan 2026 thi). Badlay to ahi update karo.
STRIKE_STEP = 50
TARGET_DELTA = 0.55         # 0.5 = ATM, 0.6+ = thodu ITM. ATM/thodu ITM theta ochhu khay.
MIN_DAYS_TO_EXPIRY = 2      # expiry na divase / aagla divase na kharido (theta bahu fast)
MIN_PREMIUM = 20.0
MIN_OI = 50_000             # liquidity filter (contracts * lot nahi, Dhan nu OI number)
MAX_SPREAD_PCT = 3.0        # bid-ask spread premium na % ma
MAX_PREMIUM_SL_PCT = 40.0   # premium par max 40% loss, enathi vadhu SL nahi
HOLD_DAYS = {"daily": 2, "intraday": 0}   # target ma theta decay gani levu

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


# ------------------------------------------------------------------ Dhan option chain
def _post(path, body):
    r = requests.post(f"{v1.DHAN_BASE}{path}", headers=v1._headers(), json=body, timeout=30)
    r.raise_for_status()
    js = r.json()
    if js.get("status") not in (None, "success"):
        sys.exit(f"Dhan API error ({path}): {js}")
    return js["data"]


def pick_expiry():
    body = {"UnderlyingScrip": int(v1.NIFTY_SECURITY_ID), "UnderlyingSeg": v1.NIFTY_SEGMENT}
    expiries = sorted(_post("/optionchain/expirylist", body))
    today = dt.datetime.now(IST).date()
    for e in expiries:
        if (dt.date.fromisoformat(e) - today).days >= MIN_DAYS_TO_EXPIRY:
            return e
    return expiries[-1]


def fetch_chain(expiry):
    time.sleep(3)  # Dhan rate limit: 1 option-chain request / 3 sec
    body = {"UnderlyingScrip": int(v1.NIFTY_SECURITY_ID),
            "UnderlyingSeg": v1.NIFTY_SEGMENT, "Expiry": expiry}
    return _post("/optionchain", body)   # {"last_price": spot, "oc": {"25000.000000": {"ce":..,"pe":..}}}


# ------------------------------------------------------------------ Strike selection
def choose_strike(chain, opt):
    """opt = 'ce' or 'pe'. Liquid strike jeno |delta| TARGET_DELTA ni sauthi najik hoy."""
    spot = chain["last_price"]
    atm = round(spot / STRIKE_STEP) * STRIKE_STEP
    best, best_gap = None, 9e9
    for k, row in chain["oc"].items():
        strike = float(k)
        if abs(strike - atm) > 10 * STRIKE_STEP:
            continue
        o = row.get(opt) or {}
        ltp = o.get("last_price") or 0
        g = o.get("greeks") or {}
        delta = g.get("delta")
        if ltp < MIN_PREMIUM or delta is None or (o.get("oi") or 0) < MIN_OI:
            continue
        bid, ask = o.get("top_bid_price") or 0, o.get("top_ask_price") or 0
        if bid > 0 and ask > 0 and (ask - bid) / ltp * 100 > MAX_SPREAD_PCT:
            continue
        gap = abs(abs(delta) - TARGET_DELTA)
        if gap < best_gap:
            best, best_gap = (strike, o), gap
    if best is None:  # filter ma kai na malyu -> ATM
        o = (chain["oc"].get(f"{atm:.6f}") or {}).get(opt)
        if not o:
            sys.exit("Option chain ma yogya strike na malyo.")
        best = (float(atm), o)
    return best


RISK_FREE = 0.065           # India risk-free rate approx


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(spot, strike, years, iv_pct, opt):
    """Black-Scholes premium. iv_pct = 12.7 jevu (percent)."""
    intrinsic = max(spot - strike, 0) if opt == "ce" else max(strike - spot, 0)
    if years <= 0 or iv_pct <= 0:
        return intrinsic
    s = iv_pct / 100
    d1 = (math.log(spot / strike) + (RISK_FREE + 0.5 * s * s) * years) / (s * math.sqrt(years))
    d2 = d1 - s * math.sqrt(years)
    if opt == "ce":
        return spot * _ncdf(d1) - strike * math.exp(-RISK_FREE * years) * _ncdf(d2)
    return strike * math.exp(-RISK_FREE * years) * _ncdf(-d2) - spot * _ncdf(-d1)


class Pricer:
    """Option nu premium koi pan NIFTY level / time par andaaje.
    Market LTP sathe match karva mate model ane LTP vachche no farak (offset) umeray chhe."""

    def __init__(self, o, opt, strike, spot, expiry):
        self.opt, self.strike = opt, strike
        exp_dt = dt.datetime.combine(dt.date.fromisoformat(expiry), dt.time(15, 30), IST)
        now = dt.datetime.now(IST)
        self.days_left = max((exp_dt - now).total_seconds() / 86400, 0.01)
        self.iv = o.get("implied_volatility") or 15.0
        self.offset = o["last_price"] - bs_price(spot, strike, self.days_left / 365, self.iv, opt)

    def price(self, nifty, days_passed=0.0):
        d = max(self.days_left - days_passed, 0)
        p = bs_price(nifty, self.strike, d / 365, self.iv, self.opt) + self.offset * (d / self.days_left)
        return max(p, 0.05)

    def level_for(self, premium, side, direction, max_move, days_passed=0.0):
        """Kaya NIFTY level par premium = 'premium' thay (bisection). direction +1 favour, -1 against."""
        lo, hi = 0.0, max_move
        for _ in range(60):
            mid = (lo + hi) / 2
            p = self.price(self.spot0 + side * direction * mid, days_passed)
            if (p < premium) == (direction == 1):
                lo = mid
            else:
                hi = mid
        return self.spot0 + side * direction * hi, hi < max_move * 0.999


# ------------------------------------------------------------------ Main
def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if mode == "intraday":
        iv = sys.argv[2] if len(sys.argv) > 2 else "15"
        df = v2.add_trend(v1.fetch_intraday(iv, days=30))
    elif mode == "daily":
        df = v2.add_trend(v1.fetch_daily(days=1000))   # EMA200 mate puratu data
    else:
        sys.exit("Usage: python nifty_options.py [daily | intraday <minutes>]")
    if len(df) < 210:
        sys.exit("Data ochho chhe (EMA200 mate 210+ candles joie).")

    i = len(df) - 1
    sig = v1.latest_signal(df)
    s = sig["score"]
    side = 1 if s >= v1.SCORE_THRESHOLD else (-1 if s <= -v1.SCORE_THRESHOLD else 0)

    print("=" * 56)
    print(f" NIFTY ANALYSIS ({mode})   score={s}   RSI={sig['rsi14']}   ST={sig['supertrend']}")
    print("=" * 56)
    if side == 0:
        sys.exit(" Signal: NO TRADE (score nabdo chhe). Aaje option na lo.")
    if not v2.allowed(df, i, side):
        sys.exit(" Signal: NO TRADE (EMA200 trend filter viruddh chhe).")

    opt = "ce" if side == 1 else "pe"
    expiry = pick_expiry()
    chain = fetch_chain(expiry)
    spot = chain["last_price"]
    strike, o = choose_strike(chain, opt)

    ltp = o["last_price"]
    ask = o.get("top_ask_price") or 0
    buy = ask if 0 < ask <= ltp * 1.02 else ltp
    hold = HOLD_DAYS["intraday" if mode == "intraday" else "daily"]
    pr = Pricer(o, opt, strike, spot, expiry)
    pr.spot0 = spot

    # ---- Stop loss: 1.5 x ATR NIFTY move, pan premium par max 40% loss
    atr_risk = v1.ATR_SL_MULT * df.atr14.iloc[i]
    idx_sl = spot - side * atr_risk
    sl_p = pr.price(idx_sl)
    capped = False
    if sl_p < buy * (1 - MAX_PREMIUM_SL_PCT / 100):
        sl_p, capped = buy * (1 - MAX_PREMIUM_SL_PCT / 100), True
        idx_sl, _ = pr.level_for(sl_p, side, -1, atr_risk)

    # ---- Targets: premium par 1:2 ane 1:3 risk-reward (sachu risk = buy - SL)
    prem_risk = buy - sl_p
    t1_p = buy + 2 * prem_risk
    t2_p = buy + 3 * prem_risk
    # aa premium aavva NIFTY ketle javu pade (hold days pachhi, theta gani ne)
    idx_t1, ok1 = pr.level_for(t1_p, side, +1, 4 * atr_risk, hold)
    idx_t2, ok2 = pr.level_for(t2_p, side, +1, 4 * atr_risk, hold)
    need1 = abs(idx_t1 - spot)
    realistic = need1 <= 1.5 * df.atr14.iloc[i] * max(hold, 1)

    g = o.get("greeks") or {}
    name = f"NIFTY {expiry} {int(strike)} {opt.upper()}"
    print(f" Signal      : {'BULLISH -> CALL BUY' if side == 1 else 'BEARISH -> PUT BUY'}")
    print(f" NIFTY spot  : {spot:.2f}")
    print("-" * 56)
    print(f" Option      : {name}")
    print(f" Delta / IV  : {g.get('delta', 'NA')} / {pr.iv:.2f}%   (expiry ma {pr.days_left:.1f} divas)")
    print(f" OI / Volume : {o.get('oi', 'NA')} / {o.get('volume', 'NA')}")
    print("-" * 56)
    print(f" BUY price   : {buy:.2f}   (limit order, LTP {ltp:.2f})")
    print(f" STOP LOSS   : {sl_p:.2f}   | NIFTY {idx_sl:.0f} {'ni niche' if side == 1 else 'ni upar'} close thay to exit")
    print(f" TARGET 1    : {t1_p:.2f}   | NIFTY ~{idx_t1:.0f} ({need1:.0f} pts)  (adhi qty book, SL cost par lavo)")
    print(f" TARGET 2    : {t2_p:.2f}   | NIFTY ~{idx_t2:.0f}")
    print("-" * 56)
    print(f" 1 lot ({LOT_SIZE}) : risk Rs.{(buy - sl_p) * LOT_SIZE:,.0f} | "
          f"T1 Rs.{(t1_p - buy) * LOT_SIZE:,.0f} | T2 Rs.{(t2_p - buy) * LOT_SIZE:,.0f}")
    if capped:
        print(f" NOTE: Premium SL {MAX_PREMIUM_SL_PCT:.0f}% par cap karyo (ATR SL bahu door hato).")
    if not realistic:
        print(f" NOTE: T1 mate NIFTY ne {need1:.0f} pts javu pade - {hold or 1} divas ma mushkel. Qty ochhi rakho.")

    now = dt.datetime.now(IST)
    if now.weekday() >= 5 or not (dt.time(9, 15) <= now.time() <= dt.time(15, 30)):
        print(" WARNING: Market band chhe - premium chhello bhav chhe. "
              "Market khule tyare fari chalavo (gap thi bhav badlashe).")
    print(" Premium SL/target Black-Scholes (IV+theta) par andaaj chhe; NIFTY level ne mukhya gano.")
    print("=" * 56)


if __name__ == "__main__":
    main()
