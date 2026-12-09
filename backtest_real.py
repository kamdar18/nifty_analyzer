"""
SACHA OPTION BHAV par backtest (Black-Scholes andaaj nahi).

Pehla fetch_options_hist.py thi opt_hist/ ma data download karo. Pachhi:
  venv/bin/python backtest_real.py            # badha divas je opt_hist ma chhe
  venv/bin/python backtest_real.py 2026-11-30 # aa taarikh thi j

Signal e j chhe (15-min score + EMA200, Setup E). Option kharidi/vechaan sacha 1-min
option candle par: buy = candle open + SLIP, exit = SL/target - SLIP (ke candle close - SLIP).
Be exit rit sarkhaave chhe:
  premium = SL/T1/T2 option na bhav par (juni paper rit)
  nifty   = SL/T1/T2 NIFTY level par (navi paper rit; option exit e minute na close par)
"""
import datetime as dt
import glob
import math
import os
import sys

import numpy as np
import pandas as pd

import backtest_options as bo
import nifty_analyzer as v1
import nifty_analyzer_v2 as v2
from nifty_options import bs_price, LOT_SIZE

HERE = os.path.dirname(os.path.abspath(__file__))
OPT_DIR = os.path.join(HERE, "opt_hist")
DELTA = 0.55
SL_CAP = 40.0
RR = (2, 3)
COOLDOWN_BARS = 4
HARD_SL_PCT = 55.0
ENTRY_FROM, ENTRY_TO, EXIT_AT = dt.time(9, 30), dt.time(14, 30), dt.time(15, 15)
BROKER_RS = 60.0
STT_PCT = 0.10


# ------------------------------------------------------------------ data
def load_books(from_date, opt_dir=None):
    books = {}
    for fn in sorted(glob.glob(os.path.join(opt_dir or OPT_DIR, "*.pkl"))):
        d = dt.date.fromisoformat(os.path.basename(fn)[:10])
        if d < from_date:
            continue
        df = pd.read_pickle(fn)
        if df.empty:
            continue
        df = df.dropna(subset=["open", "close", "strike"])
        df["strike"] = df["strike"].astype(float).round(0)
        df = df.sort_values(["ts", "rel"]).drop_duplicates(["opt", "strike", "ts"])
        day = {"ce": {}, "pe": {}}
        for (opt, k), g in df.groupby(["opt", "strike"]):
            day[opt][k] = g.set_index("ts")[["open", "high", "low", "close", "iv", "spot"]].sort_index()
        books[d] = day
    return books


def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_delta(spot, k, days, iv, opt):
    t = max(days, 0.01) / 365
    s = max(iv, 1.0) / 100
    d1 = (math.log(spot / k) + (0.065 + 0.5 * s * s) * t) / (s * math.sqrt(t))
    return ncdf(d1) if opt == "ce" else ncdf(d1) - 1


def days_to(ts, expiry):
    end = dt.datetime.combine(expiry, dt.time(15, 30))
    return max((end - ts).total_seconds() / 86400, 0.0)


# ------------------------------------------------------------------ one trade
def run_trade(side, entry_ts, sig_row, book, nifty_hl, find_exp, basis, slip, tgt=None):
    """tgt: None = T1 lock -> T2 (haal ni rit); ("prem", X) = option +X point par aakho lot vecho;
    ("nifty", X) = NIFTY +X point favour ma jaay tyare aakho lot vecho."""
    opt = "ce" if side == 1 else "pe"
    d = entry_ts.date()
    expiry = find_exp(d, 1)
    if expiry is None:
        return None
    T0 = days_to(entry_ts, expiry)
    cands = []
    for k, ser in book[opt].items():
        if entry_ts in ser.index:
            r = ser.loc[entry_ts]
            iv = r.iv if (r.iv == r.iv and r.iv > 1) else 15.0
            sp = r.spot if r.spot == r.spot and r.spot > 0 else None
            cands.append((k, r, iv, sp))
    if not cands:
        return None
    spot = next((c[3] for c in cands if c[3]), None)
    if spot is None:
        return None
    k, r, iv, _ = min(cands, key=lambda c: abs(abs(bs_delta(spot, c[0], T0, c[2], opt)) - DELTA))
    buy = float(r.open) + slip
    offset = float(r.open) - bs_price(spot, k, T0 / 365, iv, opt)

    def model(nifty, T):
        frac = T / T0 if T0 > 0 else 0
        return max(bs_price(nifty, k, T / 365, iv, opt) + offset * frac, 0.05)

    atr_risk = v1.ATR_SL_MULT * float(sig_row.atr14)
    sl_p = max(model(spot - side * atr_risk, T0), buy * (1 - SL_CAP / 100))
    if tgt is not None and tgt[0] == "prem" and len(tgt) > 2:      # scalp: nanu fixed SL (option point)
        sl_p = buy - tgt[2]
    risk = buy - sl_p
    t1, t2 = buy + RR[0] * risk, buy + RR[1] * risk

    cache = {}

    def level(prem, T):
        key = (round(prem, 1), round(T, 3))
        if key in cache:
            return cache[key]
        g = lambda x: model(spot + side * x, T)
        lo, hi = -3000.0, 3000.0
        if g(lo) > prem or g(hi) < prem:
            cache[key] = None
            return None
        for _ in range(40):
            mid = (lo + hi) / 2
            if g(mid) < prem:
                lo = mid
            else:
                hi = mid
        cache[key] = spot + side * hi
        return cache[key]

    ser = book[opt][k]
    ser = ser[(ser.index >= entry_ts) & (ser.index.date == d)]
    phase, stop = 1, sl_p
    exit_p = why = exit_ts = None
    mfe_prem = 0.0
    mfe_nifty = 0.0
    trail = tgt is not None and tgt[0] == "trail"
    t_lock = None
    for ts, b in ser.iterrows():
        T = days_to(ts + dt.timedelta(minutes=1), expiry)
        hl0 = nifty_hl.get(ts)
        if basis == "premium":
            hit_stop = b.low <= stop
            stop_px = min(stop, b.open) - slip
            hit_t1, hit_t2 = b.high >= t1, b.high >= t2
            t1_px, t2_px = t1 - slip, t2 - slip
        else:
            hl = nifty_hl.get(ts)
            if hl is None:
                continue
            nh, nl = hl
            fav, adv = (nh, nl) if side == 1 else (nl, nh)
            lv_s, lv_1, lv_2 = level(stop, T), level(t1, T), level(t2, T)
            hard = b.low <= buy * (1 - HARD_SL_PCT / 100)
            hit_stop = (lv_s is not None and side * (adv - lv_s) <= 0) or hard
            stop_px = (min(buy * (1 - HARD_SL_PCT / 100), b.open) if hard else b.close) - slip
            hit_t1 = lv_1 is not None and side * (fav - lv_1) >= 0
            hit_t2 = lv_2 is not None and side * (fav - lv_2) >= 0
            t1_px = t2_px = b.close - slip
        if trail and t_lock is not None and b.low <= buy + t_lock / LOT_SIZE and not hit_stop:
            exit_p, why, exit_ts = min(buy + t_lock / LOT_SIZE, float(b.open)) - slip, "TRAIL", ts
            break
        if hit_stop:
            exit_p, why, exit_ts = stop_px, ("SL" if phase == 1 else "T1-lock"), ts
            break
        if trail:   # aa minute na high thi aagli minute mate trail
            pk = (float(b.high) - buy) * LOT_SIZE
            lk = None
            for reach, keep in tgt[1]:
                if pk >= reach:
                    lk = keep
            if pk > tgt[1][-1][0]:
                lk = max(lk or 0, pk - tgt[2])
            if lk is not None:
                t_lock = max(t_lock if t_lock is not None else -1e9, lk)
        mfe_prem = max(mfe_prem, float(b.high) - buy)
        if hl0 is not None:
            mfe_nifty = max(mfe_nifty, side * ((hl0[0] if side == 1 else hl0[1]) - spot))
        if tgt is not None and not trail:
            if tgt[0] == "prem" and b.high >= buy + tgt[1]:
                exit_p, why, exit_ts = buy + tgt[1] - slip, "TGT", ts
                break
            if tgt[0] == "nifty" and mfe_nifty >= tgt[1]:
                exit_p, why, exit_ts = float(b.close) - slip, "TGT", ts
                break
            if ts.time() >= EXIT_AT:
                exit_p, why, exit_ts = float(b.close) - slip, "EOD", ts
                break
            continue
        if phase == 1 and hit_t1:
            phase, stop = 2, t1
            if hit_t2:
                exit_p, why, exit_ts = t2_px, "T2", ts
                break
            continue
        if phase == 2 and hit_t2:
            exit_p, why, exit_ts = t2_px, "T2", ts
            break
        if ts.time() >= EXIT_AT:
            exit_p, why, exit_ts = b.close - slip, ("T1+EOD" if phase == 2 else "EOD"), ts
            break
    if exit_p is None:
        if ser.empty:
            return None
        exit_p, why, exit_ts = float(ser.close.iloc[-1]) - slip, "DATA", ser.index[-1]
    exit_p = max(exit_p, 0.05)
    net = (exit_p - buy) * LOT_SIZE - BROKER_RS - exit_p * LOT_SIZE * STT_PCT / 100
    return {"entry": entry_ts, "exit": exit_ts, "option": f"{expiry} {int(k)} {opt.upper()}",
            "buy": round(buy, 2), "sl": round(sl_p, 2), "t1": round(t1, 2), "exit_prem": round(exit_p, 2),
            "why": why, "net_rs_1lot": round(net),
            "mfe_prem": round(mfe_prem, 1), "mfe_nifty": round(mfe_nifty, 1)}


# ------------------------------------------------------------------ strategy loop
def run(df15, books, nifty_hl, basis="nifty", reverse=True, slip=1.0, tgt=None):
    find_exp = bo.make_expiry_finder(sorted(set(df15["date"])))
    S = bo.Bars(df15, 15)
    days = set(books)
    trades = []
    i = 210
    n = len(df15)
    while i < n - 1:
        r = df15.iloc[i]
        if r.date not in days:
            i += 1
            continue
        s = v1.score_row(df15, i)
        side = 1 if s >= v1.SCORE_THRESHOLD else (-1 if s <= -v1.SCORE_THRESHOLD else 0)
        e_i = i + 1
        ok = side != 0 and v2.allowed(df15, i, side) and S.date[e_i] == r.date \
            and ENTRY_FROM <= S.ts[e_i].time() <= ENTRY_TO
        if not ok:
            i += 1
            continue
        entry_ts = S.ts[e_i]
        t = run_trade(side, entry_ts, r, books[r.date], nifty_hl, find_exp, basis, slip, tgt)
        if t is None:
            i += 1
            continue
        t.update(kind="main", score=s)
        trades.append(t)
        last = t
        if reverse and t["why"] == "SL":
            rts = t["exit"] + dt.timedelta(minutes=1)
            if rts.time() <= ENTRY_TO:
                ci = int(np.searchsorted(S._ts64, np.datetime64(rts - dt.timedelta(minutes=15)), side="right")) - 1
                t2 = run_trade(-side, rts, df15.iloc[ci], books[r.date], nifty_hl, find_exp, basis, slip, tgt)
                if t2 is not None:
                    t2.update(kind="reverse", score=-s)
                    trades.append(t2)
                    last = t2
        nxt = S.first_at_or_after(last["exit"] + dt.timedelta(minutes=1) - dt.timedelta(minutes=15))
        i = max(nxt, i + 1)
        if last["why"] == "SL":
            i += COOLDOWN_BARS
    return pd.DataFrame(trades)


def summary(name, t):
    if t.empty:
        return {"setup": name, "trades": 0}
    p = t.net_rs_1lot
    w, l = p[p > 0], p[p <= 0]
    eq = p.cumsum()
    m = p.groupby(pd.to_datetime(t.entry).dt.to_period("M")).sum()
    return {"setup": name, "trades": len(t), "win%": round(100 * len(w) / len(t), 1),
            "avg_win": int(w.mean()) if len(w) else 0, "avg_loss": int(l.mean()) if len(l) else 0,
            "total_Rs": int(p.sum()), "PF": round(w.sum() / abs(l.sum()), 2) if l.sum() else None,
            "max_DD": int((eq - eq.cummax()).min()), "Rs/mahino": int(m.mean()),
            "+mahina": f"{(m > 0).sum()}/{len(m)}"}


def mfe_report(df15, books, nifty_hl):
    base = run(df15, books, nifty_hl, "premium", False, 1.0)
    base.to_csv("trades_real_mfe_base.csv", index=False)
    sl = base[base.why == "SL"]
    print("\n===== SL vaagya PEHLA trade ketlo nafa ma gayo hato? (sacha bhav) =====")
    print(f"Kul trades {len(base)}, SL vaala {len(sl)}")
    for x in (5, 10, 15, 20, 25, 30, 40):
        print(f"  option +{x:>2} point sudhi gayo: {100 * (sl.mfe_prem >= x).mean():5.1f}% SL trades | "
              f"{100 * (base.mfe_prem >= x).mean():5.1f}% badha trades")
    for x in (10, 15, 25, 40):
        print(f"  NIFTY  +{x:>2} point sudhi gayo: {100 * (sl.mfe_nifty >= x).mean():5.1f}% SL trades | "
              f"{100 * (base.mfe_nifty >= x).mean():5.1f}% badha trades")
    res = [summary("haal ni rit (T1 lock->T2)", base)]
    TR = ("trail", [(700, 500), (1000, 700), (1200, 900)], 300)
    for rev in (False, True):
        for slip in (1.0, 2.5):
            name = f"TRAIL_700-500_1000-700_1200-900{'_rev' if rev else ''}_slip{slip}"
            print("Backtest", name, "...", flush=True)
            t = run(df15, books, nifty_hl, "premium", rev, slip, TR)
            t.to_csv(f"trades_real_{name}.csv", index=False)
            res.append(summary(name, t))
    if len(sys.argv) > 2 and sys.argv[-1] == "trail" or sys.argv[-1] == "trail":
        pd.set_option("display.width", 220)
        print(pd.DataFrame(res).to_string(index=False))
        return
    # SCALP: nano target + nanu SL (option point) - aakho lot
    for rev in (False, True):
        for slip in (1.0, 2.5):
            for tp, slp in ((10, 10), (15, 10), (20, 10), (15, 15), (20, 15), (25, 15), (30, 20)):
                name = f"scalp_T{tp}_SL{slp}{'_rev' if rev else ''}_slip{slip}"
                print("Backtest", name, "...", flush=True)
                t = run(df15, books, nifty_hl, "premium", rev, slip, ("prem", tp, slp))
                t.to_csv(f"trades_real_{name}.csv", index=False)
                res.append(summary(name, t))
    for rev in (False, True):
        for slip in (1.0, 2.5):
            for tg in (("prem", 10), ("prem", 15), ("prem", 20), ("prem", 25), ("prem", 30),
                       ("nifty", 15), ("nifty", 25), ("nifty", 40)):
                name = f"{tg[0]}+{tg[1]}{'_rev' if rev else ''}_slip{slip}"
                print("Backtest", name, "...", flush=True)
                t = run(df15, books, nifty_hl, "premium", rev, slip, tg)
                t.to_csv(f"trades_real_{name}.csv", index=False)
                res.append(summary(name, t))
    pd.set_option("display.width", 220)
    print("\n" + "=" * 110)
    print("JALDI TARGET (aakho lot) - SACHA OPTION BHAV, SL e j (1.5 ATR / max 40%)")
    print("=" * 110)
    print(pd.DataFrame(res).to_string(index=False))


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] not in ("mfe", "trail") else "2000-01-01"
    from_date = dt.date.fromisoformat(arg)
    books = load_books(from_date)
    if not books:
        sys.exit("opt_hist ma data nathi. Pehla fetch_options_hist.py chalavo.")
    d0, d1 = min(books), max(books)
    print(f"Sacha option data: {len(books)} divas ({d0} -> {d1})")

    from notify import load_env
    load_env()
    import dhan_token
    dhan_token.generate_token(notify_on_fail=False)
    df15 = bo.prepare(bo.cached_intraday(d0 - dt.timedelta(days=40), d1 + dt.timedelta(days=1), "15"))
    one = bo._ist(bo.cached_intraday(d0 - dt.timedelta(days=2), d1 + dt.timedelta(days=1), "1"))
    nifty_hl = {ts.to_pydatetime(): (h, l) for ts, h, l in zip(one["ts"], one["high"], one["low"])}

    if "mfe" in sys.argv[1:] or "trail" in sys.argv[1:]:
        return mfe_report(df15, books, nifty_hl)
    res = []
    for basis in ("premium", "nifty"):
        for rev in (False, True):
            for slip in (1.0, 2.5):
                name = f"{basis}_{'rev' if rev else 'norev'}_slip{slip}"
                print("Backtest", name, "...", flush=True)
                t = run(df15, books, nifty_hl, basis, rev, slip)
                t.to_csv(f"trades_real_{name}.csv", index=False)
                res.append(summary(name, t))
    pd.set_option("display.width", 220)
    print("\n" + "=" * 110)
    print(f"SACHA OPTION BHAV BACKTEST  {d0} -> {d1}  (1 lot = {LOT_SIZE}, brokerage+STT+slippage sathe)")
    print("=" * 110)
    print(pd.DataFrame(res).to_string(index=False))
    print("=" * 110)


if __name__ == "__main__":
    main()
