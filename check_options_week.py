"""
Paachhla divaso par nifty_options.py shu trade aapat, ane te trade nu shu thayu - te check kare.

Usage:
  python check_options_week.py                                  # chhella 7 divas
  python check_options_week.py 2026-11-23 2026-11-24 2026-11-27  # chosen divaso

Dhare chhe ke tame te divase SAVARE 9:15 e script chalavi:
  * Signal = aagla divas sudhi na daily candles par (v1 score + EMA200 filter)
  * Entry  = te divas na NIFTY open par, option premium Black-Scholes thi
  * IV     = te divas pehla nu INDIA VIX (na male to 13%)
  * Pachhi na divaso na NIFTY High/Low thi SL / T1 / T2 check (ek j divas ma
    banne aave to SL pehlo ganyo - conservative)

NOTE: Junu option chain Dhan aapatu nathi, etle premium ANDAAJ chhe (real bhav
thi 5-15% farak aavi shake). NIFTY level vada SL/Target sacha data par chhe.
"""

import sys
import math
import datetime as dt

import pandas as pd
import requests

import nifty_analyzer as v1
import nifty_analyzer_v2 as v2
from nifty_options import (bs_price, LOT_SIZE, STRIKE_STEP, TARGET_DELTA,
                           MIN_DAYS_TO_EXPIRY, MAX_PREMIUM_SL_PCT, RISK_FREE)

VIX_SECURITY_ID = "21"      # INDIA VIX (Dhan IDX_I)
DEFAULT_IV = 13.0
EXPIRY_WEEKDAY = 1          # Tuesday (NIFTY weekly expiry). Holiday hoy to 1 divas aagal thay.


# ------------------------------------------------------------------ helpers
def ist_dates(df):
    df = df.copy()
    df["date"] = (df["time"] + pd.Timedelta(hours=5, minutes=30)).dt.date
    return df


def fetch_vix():
    try:
        body = {"securityId": VIX_SECURITY_ID, "exchangeSegment": "IDX_I", "instrument": "INDEX",
                "expiryCode": 0, "fromDate": (dt.date.today() - dt.timedelta(days=60)).isoformat(),
                "toDate": dt.date.today().isoformat()}
        r = requests.post(f"{v1.DHAN_BASE}/charts/historical", headers=v1._headers(), json=body, timeout=30)
        r.raise_for_status()
        vdf = ist_dates(v1._to_df(r.json()))
        return dict(zip(vdf["date"], vdf["close"]))
    except Exception as e:
        print(f"(INDIA VIX na malyo: {e} -> IV {DEFAULT_IV}% vaparyu)")
        return {}


def next_expiry(d):
    e = d + dt.timedelta(days=(EXPIRY_WEEKDAY - d.weekday()) % 7)
    if (e - d).days < MIN_DAYS_TO_EXPIRY:
        e += dt.timedelta(days=7)
    return e


def days_between(d_from, t_from, d_to, t_to):
    a = dt.datetime.combine(d_from, t_from)
    b = dt.datetime.combine(d_to, t_to)
    return max((b - a).total_seconds() / 86400, 0.0)


def delta(spot, k, days, iv, opt):
    t = max(days, 0.01) / 365
    s = iv / 100
    d1 = (math.log(spot / k) + (RISK_FREE + 0.5 * s * s) * t) / (s * math.sqrt(t))
    nd = 0.5 * (1 + math.erf(d1 / math.sqrt(2)))
    return nd if opt == "ce" else nd - 1


def price(nifty, k, days, iv, opt):
    return max(bs_price(nifty, k, days / 365, iv, opt), 0.05)


def level_for(prem, k, days, iv, opt, lo, hi):
    """NIFTY level [lo,hi] range ma jya premium = prem thay."""
    f = lambda x: price(x, k, days, iv, opt) - prem
    if f(lo) * f(hi) > 0:
        return None
    for _ in range(60):
        m = (lo + hi) / 2
        if f(lo) * f(m) <= 0:
            hi = m
        else:
            lo = m
    return (lo + hi) / 2


# ------------------------------------------------------------------ one day
def simulate(df, vix, day):
    rows = df.index[df["date"] == day]
    if len(rows) == 0:
        return {"date": day, "result": "Market band (holiday / weekend)"}
    e_i = rows[0]
    i = e_i - 1                                  # signal: aagla divas no close
    sig = v1.latest_signal(df.iloc[: i + 1])
    s = sig["score"]
    side = 1 if s >= v1.SCORE_THRESHOLD else (-1 if s <= -v1.SCORE_THRESHOLD else 0)
    if side == 0:
        return {"date": day, "score": s, "result": "NO TRADE (score nabdo)"}
    if not v2.allowed(df, i, side):
        return {"date": day, "score": s, "result": "NO TRADE (EMA200 filter)"}

    opt = "ce" if side == 1 else "pe"
    prev_day = df["date"].iloc[i]
    iv = vix.get(prev_day, DEFAULT_IV)
    spot = df.open.iloc[e_i]
    expiry = next_expiry(day)
    T0 = days_between(day, dt.time(9, 15), expiry, dt.time(15, 30))

    # strike: delta TARGET_DELTA ni najik
    atm = round(spot / STRIKE_STEP) * STRIKE_STEP
    strikes = [atm + n * STRIKE_STEP for n in range(-10, 11)]
    k = min(strikes, key=lambda x: abs(abs(delta(spot, x, T0, iv, opt)) - TARGET_DELTA))
    buy = price(spot, k, T0, iv, opt)

    atr_risk = v1.ATR_SL_MULT * df.atr14.iloc[i]
    sl_p = max(price(spot - side * atr_risk, k, T0, iv, opt), buy * (1 - MAX_PREMIUM_SL_PCT / 100))
    risk = buy - sl_p
    t1_p, t2_p = buy + 2 * risk, buy + 3 * risk

    rng = (spot - 5 * atr_risk, spot + 5 * atr_risk)
    res = {"date": day, "score": s, "option": f"{expiry} {int(k)} {opt.upper()}",
           "iv": round(iv, 1), "buy": round(buy, 1), "sl": round(sl_p, 1),
           "t1": round(t1_p, 1), "t2": round(t2_p, 1)}

    phase, stop, booked, log = 1, sl_p, 0.0, []
    exit_prem, outcome = None, None
    for j in range(e_i, len(df)):
        d = df["date"].iloc[j]
        if d > expiry:
            break
        T = days_between(d, dt.time(15, 30), expiry, dt.time(15, 30))
        hi, lo, cl = df.high.iloc[j], df.low.iloc[j], df.close.iloc[j]
        fav, adv = (hi, lo) if side == 1 else (lo, hi)
        stop_lvl = level_for(stop, k, T, iv, opt, *rng)
        tgt = t1_p if phase == 1 else t2_p
        tgt_lvl = level_for(tgt, k, T, iv, opt, *rng)
        hit_stop = stop_lvl is not None and (adv <= stop_lvl if side == 1 else adv >= stop_lvl)
        hit_tgt = tgt_lvl is not None and (fav >= tgt_lvl if side == 1 else fav <= tgt_lvl)
        if hit_stop:
            exit_prem = stop
            outcome = f"SL hit {d}" if phase == 1 else f"T1 pachhi cost par exit {d}"
            break
        if hit_tgt and phase == 1:
            booked, phase, stop = t1_p, 2, buy
            log.append(f"T1 hit {d}")
            # same divase T2 pan?
            t2_lvl = level_for(t2_p, k, T, iv, opt, *rng)
            if t2_lvl is not None and (fav >= t2_lvl if side == 1 else fav <= t2_lvl):
                exit_prem, outcome = t2_p, f"T1 + T2 hit {d}"
                break
            continue
        if hit_tgt and phase == 2:
            exit_prem, outcome = t2_p, f"T1 + T2 hit {d}"
            break
        if d == expiry:
            exit_prem = price(cl, k, 0, iv, opt)
            outcome = f"Expiry par exit {d}"
            break
    if outcome is None:  # haju chalu
        cl = df.close.iloc[-1]
        T = days_between(df["date"].iloc[-1], dt.time(15, 30), expiry, dt.time(15, 30))
        exit_prem = price(cl, k, T, iv, opt)
        outcome = "OPEN (haju SL/target nathi aavyu)"
    if log and not outcome.startswith("T1"):
        outcome = "; ".join(log) + " -> " + outcome

    if phase == 2:
        pnl = ((booked - buy) + (exit_prem - buy)) / 2
    else:
        pnl = exit_prem - buy
    res["result"] = outcome
    res["pnl_per_lot"] = round(pnl * LOT_SIZE)
    return res


# ------------------------------------------------------------------ main
def main():
    if len(sys.argv) > 1:
        days = [dt.date.fromisoformat(a) for a in sys.argv[1:]]
    else:
        today = dt.date.today()
        days = [today - dt.timedelta(days=n) for n in range(7, 0, -1)]

    df = ist_dates(v2.add_trend(v1.fetch_daily(days=1000)))
    vix = fetch_vix()

    total = 0
    print("=" * 70)
    for d in days:
        r = simulate(df, vix, d)
        print(f"{d}  ({d.strftime('%a')})")
        if "option" not in r:
            print(f"   {r['result']}" + (f"   score={r['score']}" if "score" in r else ""))
        else:
            print(f"   score={r['score']}  ->  BUY NIFTY {r['option']}   (IV {r['iv']}%)")
            print(f"   Buy {r['buy']} | SL {r['sl']} | T1 {r['t1']} | T2 {r['t2']}")
            print(f"   RESULT: {r['result']}   P&L 1 lot: Rs.{r['pnl_per_lot']:,}")
            total += r["pnl_per_lot"]
        print("-" * 70)
    print(f"TOTAL P&L (1 lot dar trade): Rs.{total:,}   (cost/brokerage minus nathi karyu)")
    print("Premium Black-Scholes andaaj chhe - real bhav thi thodo farak aavi shake.")
    print("=" * 70)


if __name__ == "__main__":
    main()
