"""
NIFTY OPTION BACKTEST - 1-2 varsh na data par, ghana setups ni sarkhamani.

Usage:
  python backtest_options.py            # daily setups, chhella 2 varsh
  python backtest_options.py 1          # daily setups, chhellu 1 varsh
  python backtest_options.py 1 intra    # daily + 15-min intraday setups (intraday data vadhu time le)
  python backtest_options.py 2 intra1m  # upar mujab + trade chalu hoy tyare DAR 1-MIN CANDLE check
                                        # (SL/target ma kayu pehla aavyu e sachu khabar pade)
  python backtest_options.py 2 intra1m E I J   # fakt E, I, J setups (jaldi)

Rules (badha setups ma):
  * Ek samaye fakt EK trade. SL pachhi COOLDOWN bars rah jovi.
  * Signal bar na close par, entry pachhi na bar na OPEN par.
  * Premium = Black-Scholes, IV = INDIA VIX x IV_SCALE (junu option chain Dhan nathi aapatu).
  * T1 par adhi qty book, baaki SL cost par, T2 sudhi.
  * Ek bar ma SL ane target banne aave to SL ganyo (conservative).
  * Brokerage + STT + slippage minus karyu chhe.

Output: dar setup nu summary + trades_<setup>.csv (dar trade ni vigat).
NOTE: Premium andaaj chhe. Numbers "kayo setup saro" samajva mate chhe, exact Rs. mate nahi.
"""

import sys
import math
import time
import datetime as dt

import numpy as np
import pandas as pd
import requests

import nifty_analyzer as v1
import nifty_analyzer_v2 as v2
from nifty_options import bs_price, RISK_FREE, LOT_SIZE, STRIKE_STEP

VIX_SECURITY_ID = "21"
IV_SCALE = 1.00               # paper trading ma sacho IV lagbhag VIX jetlo malyo (0.8 vadhu sasto hato)
BROKERAGE_PER_LOT = 60.0      # Rs. round trip (brokerage + exchange + GST approx)
SLIPPAGE_PTS = 1.0            # premium points, entry + exit total
STT_PCT = 0.10                # sell side premium par

TUESDAY_FROM = dt.date(2025, 9, 1)   # aa pehla NIFTY weekly expiry Thursday hati

SETUPS = {
    # name: settings
    "A_current":       dict(tf="daily", delta=0.55, min_dte=2, sl_cap=40, rr=(2, 3), adx=None, cooldown=0, max_hold=None),
    "B_far_expiry":    dict(tf="daily", delta=0.65, min_dte=7, sl_cap=60, rr=(2, 3), adx=None, cooldown=0, max_hold=5),
    "C_adx_filter":    dict(tf="daily", delta=0.55, min_dte=2, sl_cap=40, rr=(2, 3), adx=22,   cooldown=2, max_hold=None),
    "D_far_adx":       dict(tf="daily", delta=0.65, min_dte=7, sl_cap=60, rr=(2, 3), adx=22,   cooldown=2, max_hold=5),
    "E_intra15":       dict(tf="15",    delta=0.55, min_dte=1, sl_cap=40, rr=(2, 3), adx=None, cooldown=4, max_hold=None),
    "F_intra15_adx":   dict(tf="15",    delta=0.55, min_dte=1, sl_cap=40, rr=(2, 3), adx=22,   cooldown=4, max_hold=None),
    "G_intra15_dte2":  dict(tf="15",    delta=0.55, min_dte=2, sl_cap=40, rr=(2, 3), adx=None, cooldown=4, max_hold=None),
    "H_intra15_adx_dte2": dict(tf="15", delta=0.55, min_dte=2, sl_cap=40, rr=(2, 3), adx=22,   cooldown=4, max_hold=None),
    # 1 LOT vaala exit (adhi qty vechi na shakay)
    "E_1lot_T1":       dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, rr=(2, 3), adx=None, cooldown=4, max_hold=None, exit_mode="t1_all"),
    "E_1lot_lockT1":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, rr=(2, 3), adx=None, cooldown=4, max_hold=None, exit_mode="lock_t1"),
    "E_1lot_cost":     dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, rr=(2, 3), adx=None, cooldown=4, max_hold=None, exit_mode="cost_full"),
    # ---- RESEARCH: vadhu win rate (najik target) ane reverse (SL pachhi ulṭi baaju)
    "W_T1at1R":        dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(1, 1.5), exit_mode="t1_all"),
    "W_T1at0.7R":      dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(0.7, 1.5), exit_mode="t1_all"),
    "W_lock1R_2R":     dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(1, 2), exit_mode="lock_t1"),
    "R_lock_rev":      dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="any"),
    "R_lock_revEMA":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="ema"),
    "R_lock_revSCORE": dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="score"),
    "R_lock_revRSI":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="rsi"),
    "R_lock_revBRK":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="brk"),
    # PROFIT LOCK: +trigger point par SL buy+lock point par (T1 pehla) - reverse "any" sathe
    "P_40_15":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="any", plock=dict(trigger=40, lock=15)),
    "P_40_25":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="any", plock=dict(trigger=40, lock=25)),
    "P_30_10":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="any", plock=dict(trigger=30, lock=10)),
    "P_50_30":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="any", plock=dict(trigger=50, lock=30)),
    "P_R075_025": dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="any", plock=dict(trigger=0.75, lock=0.25, unit="R")),
    "P_R1_05":   dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(2, 3), exit_mode="lock_t1", reverse="any", plock=dict(trigger=1.0, lock=0.5, unit="R")),
    "R_W1R_revEMA":    dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(1, 1.5), exit_mode="t1_all", reverse="ema"),
    "R_lock1R_revEMA": dict(tf="15", delta=0.55, min_dte=1, sl_cap=40, adx=None, cooldown=4, max_hold=None, rr=(1, 2), exit_mode="lock_t1", reverse="ema"),
    # E jevu j, fakt premium SL cap nano
    "E_intra15_sl30":  dict(tf="15",    delta=0.55, min_dte=1, sl_cap=30, rr=(2, 3), adx=None, cooldown=4, max_hold=None),
    "E_intra15_sl25":  dict(tf="15",    delta=0.55, min_dte=1, sl_cap=25, rr=(2, 3), adx=None, cooldown=4, max_hold=None),
    "E_intra15_sl20":  dict(tf="15",    delta=0.55, min_dte=1, sl_cap=20, rr=(2, 3), adx=None, cooldown=4, max_hold=None),
    "I_intra5":        dict(tf="5",     delta=0.55, min_dte=1, sl_cap=40, rr=(2, 3), adx=None, cooldown=12, max_hold=None),
    "J_intra5_adx":    dict(tf="5",     delta=0.55, min_dte=1, sl_cap=40, rr=(2, 3), adx=22,   cooldown=12, max_hold=None),
}
INTRA_ENTRY_FROM, INTRA_ENTRY_TO, INTRA_EXIT = dt.time(9, 30), dt.time(14, 30), dt.time(15, 15)


# ================================================================== data
def _hist(security_id, from_d, to_d):
    body = {"securityId": security_id, "exchangeSegment": "IDX_I", "instrument": "INDEX",
            "expiryCode": 0, "fromDate": from_d.isoformat(), "toDate": to_d.isoformat()}
    r = requests.post(f"{v1.DHAN_BASE}/charts/historical", headers=v1._headers(), json=body, timeout=60)
    r.raise_for_status()
    return v1._to_df(r.json())


def _ist(df):
    df = df.copy()
    df["ts"] = df["time"] + pd.Timedelta(hours=5, minutes=30)
    df["date"] = df["ts"].dt.date
    return df


def fetch_intraday_range(from_d, to_d, interval="15"):
    parts, s = [], from_d
    while s < to_d:
        e = min(s + dt.timedelta(days=85), to_d)
        body = {"securityId": v1.NIFTY_SECURITY_ID, "exchangeSegment": "IDX_I", "instrument": "INDEX",
                "interval": interval, "fromDate": f"{s} 09:15:00", "toDate": f"{e} 15:30:00"}
        r = requests.post(f"{v1.DHAN_BASE}/charts/intraday", headers=v1._headers(), json=body, timeout=60)
        r.raise_for_status()
        js = r.json()
        if js.get("close"):
            parts.append(v1._to_df(js))
        print(f"   intraday {s} -> {e}: {len(js.get('close', []))} bars")
        s = e + dt.timedelta(days=1)
        time.sleep(0.5)
    df = pd.concat(parts).drop_duplicates("time").sort_values("time").reset_index(drop=True)
    return df


def cached_intraday(from_d, to_d, interval):
    """Data ek vaar lavi ne file ma save kare; e j divase fari chalavo to file mathi vanche."""
    import os
    fn = f"cache_nifty_{interval}m_{from_d}_{to_d}.pkl"
    if os.path.exists(fn):
        print(f"   cache: {fn}")
        return pd.read_pickle(fn)
    df = fetch_intraday_range(from_d, to_d, interval)
    df.to_pickle(fn)
    return df


def adx(df, n=14):
    up, dn = df.high.diff(), -df.low.diff()
    plus = np.where((up > dn) & (up > 0), up, 0.0)
    minus = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = v1.atr(df, 1)
    atr_n = tr.ewm(alpha=1 / n, adjust=False).mean()
    pdi = 100 * pd.Series(plus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / atr_n
    mdi = 100 * pd.Series(minus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / atr_n
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def prepare(df):
    df = _ist(v2.add_trend(df))
    df["adx"] = adx(df)
    return df


# ================================================================== option math
def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_delta(spot, k, days, iv, opt):
    t = max(days, 0.01) / 365
    s = iv / 100
    d1 = (math.log(spot / k) + (RISK_FREE + 0.5 * s * s) * t) / (s * math.sqrt(t))
    return ncdf(d1) if opt == "ce" else ncdf(d1) - 1


def price(nifty, k, days, iv, opt):
    return max(bs_price(nifty, k, max(days, 0) / 365, iv, opt), 0.05)


def level_for(prem, k, days, iv, opt, lo, hi):
    f = lambda x: price(x, k, days, iv, opt) - prem
    flo, fhi = f(lo), f(hi)
    if flo * fhi > 0:
        return None
    for _ in range(50):
        m = (lo + hi) / 2
        fm = f(m)
        if flo * fm <= 0:
            hi = m
        else:
            lo, flo = m, fm
    return (lo + hi) / 2


def days_to(ts, expiry):
    end = dt.datetime.combine(expiry, dt.time(15, 30))
    return max((end - ts.to_pydatetime()).total_seconds() / 86400, 0.0)


def make_expiry_finder(trading_days):
    tdays = set(trading_days)
    last = max(trading_days)

    def find(d, min_dte):
        for k in range(0, 40):
            c = d + dt.timedelta(days=k)
            wd = 1 if c >= TUESDAY_FROM else 3
            if c.weekday() != wd:
                continue
            e = c
            while e <= last and e not in tdays and e > d:   # holiday -> aagla trading day
                e -= dt.timedelta(days=1)
            if (e - d).days >= min_dte:
                return e
        return None
    return find


def cost_pts(buy, sell):
    return SLIPPAGE_PTS + BROKERAGE_PER_LOT / LOT_SIZE + sell * STT_PCT / 100


# ================================================================== backtest
class Bars:
    """Fast access arrays (1-min data mate jaruri)."""
    def __init__(self, df, minutes):
        self.ts = [t.to_pydatetime() for t in df["ts"]]
        self.date = list(df["date"])
        self.open = df["open"].to_numpy()
        self.high = df["high"].to_numpy()
        self.low = df["low"].to_numpy()
        self.close = df["close"].to_numpy()
        self.minutes = minutes
        self.n = len(df)
        self._ts64 = df["ts"].to_numpy()

    def first_at_or_after(self, t):
        return int(np.searchsorted(self._ts64, np.datetime64(t)))


def manage(B, j0, side, k, iv, opt, expiry, buy, sl_p, t1_p, t2_p, rng, intra, cfg):
    """Trade ne bar-by-bar chalave. Return (exit_prem, why, exit_index, booked)."""
    phase, stop, booked = 1, sl_p, None
    hit = lambda lvl, x, good: lvl is not None and ((x >= lvl) if (side == 1) == good else (x <= lvl))
    cache = {}

    def lvl(prem, T):
        key = (round(prem, 2), round(T, 3))
        if key not in cache:
            cache[key] = level_for(prem, k, T, iv, opt, *rng)
        return cache[key]

    start_date = B.date[j0]
    days_held = 0
    for j in range(j0, B.n):
        d = B.date[j]
        if d > expiry:
            j -= 1
            T = days_to(pd.Timestamp(dt.datetime.combine(B.date[j], dt.time(15, 30))), expiry)
            return price(B.close[j], k, T, iv, opt), "expiry", j, booked
        if intra and d != start_date:   # intraday: same divas ma j exit
            j -= 1
            return price(B.close[j], k, days_to(pd.Timestamp(B.ts[j]), expiry), iv, opt), \
                ("T1+EOD" if phase == 2 else "EOD"), j, booked
        bar_end = (B.ts[j] + dt.timedelta(minutes=B.minutes)) if intra else \
            dt.datetime.combine(d, dt.time(15, 30))
        T = days_to(pd.Timestamp(bar_end), expiry)
        fav, adv = (B.high[j], B.low[j]) if side == 1 else (B.low[j], B.high[j])
        mode = cfg.get("exit_mode", "half")
        if hit(lvl(stop, T), adv, False):
            if phase == 1:
                why = "PLOCK" if stop > buy + 1e-9 else "SL"
            else:
                why = "T1-lock" if mode == "lock_t1" else "T1+cost"
            return stop, why, j, booked
        tgt = t1_p if phase == 1 else t2_p
        if hit(lvl(tgt, T), fav, True):
            if phase == 1:
                if mode == "t1_all":            # 1 lot: akho T1 par
                    return t1_p, "T1", j, None
                phase = 2
                if mode == "half":              # 2+ lot: adhu T1 par, baaki SL cost
                    booked, stop = t1_p, buy
                elif mode == "lock_t1":         # 1 lot: SL T1 par, T2 sudhi rakho
                    stop = t1_p
                else:                           # cost_full: 1 lot, SL cost par
                    stop = buy
                if hit(lvl(t2_p, T), fav, True):
                    return t2_p, "T2", j, booked
                continue
            return t2_p, "T2", j, booked
        # ---- PROFIT LOCK (T1 pehla): premium buy+trigger sudhi jaay to SL buy+lock par
        pl = cfg.get("plock")
        if pl and phase == 1:
            unit = (buy - sl_p) if pl.get("unit") == "R" else 1.0
            peak_now = price(fav, k, T, iv, opt)
            if peak_now >= buy + pl["trigger"] * unit:
                stop = max(stop, buy + pl["lock"] * unit)
        if d == expiry and (not intra or B.ts[j].time() >= INTRA_EXIT):
            return price(B.close[j], k, 0, iv, opt), ("T1+expiry" if phase == 2 else "expiry"), j, booked
        if intra and B.ts[j].time() >= INTRA_EXIT:
            return price(B.close[j], k, T, iv, opt), ("T1+EOD" if phase == 2 else "EOD"), j, booked
        if not intra and cfg["max_hold"] and (j - j0 + 1) >= cfg["max_hold"]:
            return price(B.close[j], k, T, iv, opt), ("T1+time" if phase == 2 else "time"), j, booked
    return None, None, B.n - 1, booked


def reverse_confirm(mode, df, ci, side, sig_row, spot):
    """SL pachhi ulṭo trade levo ke nahi - chart confirmation.
    side = je trade fail thayo te (+1 CE, -1 PE). ci = chhelli puri 15-min candle."""
    if mode == "any":
        return True
    if mode == "ema":       # ulṭi baaju EMA200 sathe hovi joie
        return v2.allowed(df, ci, -side)
    if mode == "score":     # 15-min score have juni baaju strong nathi (CE fail -> score <= 0)
        sc = v1.score_row(df, ci)
        return sc <= 0 if side == 1 else sc >= 0
    if mode == "rsi":       # RSI 50 ni ulṭi baaju (CE fail -> RSI < 50)
        rs = df.rsi14.iloc[ci]
        return rs < 50 if side == 1 else rs > 50
    if mode == "brk":       # NIFTY signal candle no low (CE) / high (PE) todi chukyo
        return spot < sig_row.low if side == 1 else spot > sig_row.high
    return False


def run(df, vix, cfg, start_date, fine=None):
    """df = signal candles. fine = 1-min Bars (intraday trade management mate, optional).
    cfg["reverse"]: None | "any" | "ema"  -> SL vaage tyare turant ulṭi baaju no trade (fakt 1-min mode ma)."""
    find_exp = make_expiry_finder(sorted(set(df["date"])))
    intra = cfg["tf"] != "daily"
    S = Bars(df, int(cfg["tf"]) if intra else 0)
    trades = []
    i = max(df.index[df["date"] >= start_date][0], 210)
    n = len(df)

    def get_iv(d):
        return vix.get(d, vix.get(min(vix, key=lambda x: abs((x - d).days)), 16) if vix else 16) * IV_SCALE

    def trade_once(side, B, j0, entry_ts, sig_row, score, kind):
        """Ek trade kholi ne bandh kare. Return (why, j) ke None (data puru)."""
        opt = "ce" if side == 1 else "pe"
        expiry = find_exp(B.date[j0], cfg["min_dte"])
        if expiry is None:
            return None
        spot = B.open[j0]
        iv = get_iv(sig_row.date)
        T0 = days_to(pd.Timestamp(entry_ts), expiry)
        atm = round(spot / STRIKE_STEP) * STRIKE_STEP
        k = min((atm + jj * STRIKE_STEP for jj in range(-10, 11)),
                key=lambda x: abs(abs(bs_delta(spot, x, T0, iv, opt)) - cfg["delta"]))
        buy = price(spot, k, T0, iv, opt)
        atr_risk = v1.ATR_SL_MULT * sig_row.atr14
        sl_p = max(price(spot - side * atr_risk, k, T0, iv, opt), buy * (1 - cfg["sl_cap"] / 100))
        risk = buy - sl_p
        t1_p, t2_p = buy + cfg["rr"][0] * risk, buy + cfg["rr"][1] * risk
        rng = (spot - 6 * atr_risk - 500, spot + 6 * atr_risk + 500)
        exit_p, why, j, booked = manage(B, j0, side, k, iv, opt, expiry, buy, sl_p, t1_p, t2_p, rng, intra, cfg)
        if exit_p is None:
            return None
        if booked is not None:
            gross = ((booked - buy) + (exit_p - buy)) / 2
            sell_avg = (booked + exit_p) / 2
        else:
            gross, sell_avg = exit_p - buy, exit_p
        net = gross - cost_pts(buy, sell_avg)
        trades.append({"signal_date": sig_row.date,
                       "entry": str(entry_ts) if intra else str(B.date[j0]),
                       "exit": str(B.ts[j]) if intra else str(B.date[j]),
                       "option": f"{expiry} {int(k)} {opt.upper()}", "score": score, "kind": kind,
                       "buy": round(buy, 1), "exit_prem": round(exit_p, 1), "why": why,
                       "net_rs_1lot": round(net * LOT_SIZE)})
        return why, j

    while i < n - 1:
        r = df.iloc[i]
        s = v1.score_row(df, i)
        side = 1 if s >= v1.SCORE_THRESHOLD else (-1 if s <= -v1.SCORE_THRESHOLD else 0)
        ok = side != 0 and v2.allowed(df, i, side)
        if ok and cfg["adx"] and not (r.adx >= cfg["adx"]):
            ok = False
        e_i = i + 1
        if ok and intra:
            et = S.ts[e_i].time()
            if S.date[e_i] != r.date or not (INTRA_ENTRY_FROM <= et <= INTRA_ENTRY_TO):
                ok = False
        if not ok:
            i += 1
            continue

        entry_ts = S.ts[e_i] if intra else dt.datetime.combine(S.date[e_i], dt.time(9, 15))
        if intra and fine is not None:
            B, j0 = fine, fine.first_at_or_after(entry_ts)
            if j0 >= fine.n or fine.date[j0] != S.date[e_i]:
                i += 1
                continue
        else:
            B, j0 = S, e_i
        res = trade_once(side, B, j0, entry_ts, r, s, "main")
        if res is None:
            break
        why, j = res

        # ---- REVERSE: SL vaagyo to turant ulṭi baaju (ek j vaar)
        rev = cfg.get("reverse")
        if why == "SL" and rev and intra and fine is not None:
            rj = j + 1
            if rj < B.n and B.date[rj] == B.date[j] and B.ts[rj].time() <= INTRA_ENTRY_TO:
                # chhelli PURI thayeli 15-min candle (ATR + EMA200 mate)
                ci = int(np.searchsorted(S._ts64, np.datetime64(B.ts[rj] - dt.timedelta(minutes=S.minutes)), side="right")) - 1
                go = ci >= 0 and reverse_confirm(rev, df, ci, side, r, B.open[rj])
                if go:
                    res2 = trade_once(-side, B, rj, B.ts[rj], df.iloc[ci], -s, "reverse")
                    if res2 is None:
                        break
                    why, j = res2

        if intra:
            nxt = S.first_at_or_after(B.ts[j] + dt.timedelta(minutes=B.minutes) - dt.timedelta(minutes=S.minutes))
            i = max(nxt, i + 1)
        else:
            i = j + 1
        if why == "SL":
            i += cfg["cooldown"]
    return pd.DataFrame(trades)


def summary(name, t):
    if t.empty:
        return {"setup": name, "trades": 0}
    pnl = t["net_rs_1lot"]
    eq = pnl.cumsum()
    w, l = pnl[pnl > 0], pnl[pnl <= 0]
    streak = mx = 0
    for x in pnl:
        streak = streak + 1 if x <= 0 else 0
        mx = max(mx, streak)
    return {"setup": name, "trades": len(t), "win%": round(100 * len(w) / len(t), 1),
            "avg_win": round(w.mean()) if len(w) else 0, "avg_loss": round(l.mean()) if len(l) else 0,
            "total_Rs": int(pnl.sum()),
            "PF": round(w.sum() / abs(l.sum()), 2) if l.sum() != 0 else None,
            "max_DD_Rs": int((eq - eq.cummax()).min()), "max_loss_streak": mx,
            "rev_trades/Rs": (f"{int((t['kind'] == 'reverse').sum())}/{int(t.loc[t['kind'] == 'reverse', 'net_rs_1lot'].sum())}"
                              if "kind" in t and (t["kind"] == "reverse").any() else "-")}


def main():
    years = float(sys.argv[1]) if len(sys.argv) > 1 else 2
    with_intra = len(sys.argv) > 2 and sys.argv[2].startswith("intra")
    with_1m = len(sys.argv) > 2 and sys.argv[2] == "intra1m"
    only = [a.upper() for a in sys.argv[3:]]          # e.g. "E I" -> fakt E ane I setups
    today = dt.date.today()
    start = today - dt.timedelta(days=int(365 * years))

    print("Daily data lavu chhu...")
    daily = prepare(_hist(v1.NIFTY_SECURITY_ID, start - dt.timedelta(days=500), today))
    try:
        vdf = _ist(_hist(VIX_SECURITY_ID, start - dt.timedelta(days=30), today))
        vix = dict(zip(vdf["date"], vdf["close"]))
    except Exception as e:
        print(f"INDIA VIX na malyo ({e}) -> IV 16 x {IV_SCALE}")
        vix = {}

    results = []
    for name, cfg in SETUPS.items():
        if cfg["tf"] != "daily" or only:
            continue
        print(f"Backtest {name} ...")
        t = run(daily, vix, cfg, start)
        t.to_csv(f"trades_{name}.csv", index=False)
        results.append(summary(name, t))

    if with_intra:
        fine_raw, fine = None, None
        if with_1m:
            print("1-min data lavu chhu (pehli vaar 3-5 minute lagshe, pachhi cache thi)...")
            fine_raw = cached_intraday(start - dt.timedelta(days=5), today, "1")
            fine = Bars(_ist(fine_raw), 1)
        tf_data = {}
        for name, cfg in SETUPS.items():
            tf = cfg["tf"]
            if tf == "daily" or (only and not any(name.upper().startswith(o) for o in only)):
                continue
            if tf not in tf_data:
                print(f"{tf}-min data lavu chhu...")
                tf_data[tf] = prepare(cached_intraday(start - dt.timedelta(days=30), today, tf))
            data = tf_data[tf]
            print(f"Backtest {name} ({tf}-min candles) ...")
            t = run(data, vix, cfg, start)
            t.to_csv(f"trades_{name}.csv", index=False)
            results.append(summary(name, t))
            if fine is not None:
                print(f"Backtest {name} (dar 1-min candle) ...")
                t = run(data, vix, cfg, start, fine=fine)
                t.to_csv(f"trades_{name}_1m.csv", index=False)
                results.append(summary(name + "_1m", t))

    out = pd.DataFrame(results)
    pd.set_option("display.width", 200)
    print("\n" + "=" * 100)
    print(f"NIFTY OPTION BACKTEST  {start} -> {today}   (1 lot = {LOT_SIZE}, costs minus karya pachhi)")
    print("=" * 100)
    print(out.to_string(index=False))
    print("=" * 100)
    print("PF = profit factor (1.3+ saru, 1 thi ochhu = nuksan). max_DD = sauthi motu ghatadu.")
    print("Dar setup na trades: trades_<setup>.csv")


if __name__ == "__main__":
    main()
