"""
"12 BAJE EXPIRY SETUP" (liquidity sweep) - video no niyam, SACHA data par test.

Niyam (video mujab):
  1) 12:00 sudhi koi trade nahi
  2) 12:00 e aaj no Day High (H) ane Day Low (L) nondho
  3) 12:00 pachhi bhav H upar jaay (sweep) ane 5-min candle paachhi H NICHE close thaay -> PE buy
     (L niche jaay ane paachhi L UPAR close -> CE buy)
  4) SL = sweep no high/low (+2 point), Target = saame ni baaju (L ke H)

Test:
  EXP_*  = fakt expiry divase (video mujab)      ALL_* = badha divas
  *_L    = target saame ni baaju (L/H)            *_2R = target 2R      *_EOD = 15:15 sudhi pakdo
  *_rr15 = fakt jya target >= 1.5 x risk hoy
Option P&L: ATM option, SACHA bhav (opt_hist). NOTE: expiry divase aapda data ma AAGLA week ni expiry na
option chhe (0-DTE nahi) - etle sauthi bharosa vaalo aakdo PF_pts (NIFTY points) chhe.

Chalavo:  venv/bin/python backtest_sweep.py
"""
import datetime as dt

import pandas as pd

import backtest_options as bo
from backtest_entries import pf, simulate
from backtest_real import load_books

SPLIT = pd.Timestamp("2025-12-01")
SETUPS = {
    "EXP_L":      dict(only_exp=True, tgt="L"),
    "EXP_L_rr15": dict(only_exp=True, tgt="L", min_rr=1.5),
    "EXP_2R":     dict(only_exp=True, tgt="2R"),
    "EXP_EOD":    dict(only_exp=True, tgt=None),
    "ALL_L":      dict(only_exp=False, tgt="L"),
    "ALL_L_rr15": dict(only_exp=False, tgt="L", min_rr=1.5),
    "ALL_2R":     dict(only_exp=False, tgt="2R"),
}
WAIT_BARS = 6          # H tutya pachhi 30 minute ma paachhu andar close thavu joie
LAST_ENTRY = dt.time(14, 30)
MAX_RISK = 60


def bars5(nd):
    return nd.resample("5min", origin="start_day", offset="15min").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()


def find_sweep(nd, d):
    """Return (side, entry_ts, sweep_extreme, H, L) ke None. Divas ma pehlo sweep j."""
    noon = dt.datetime.combine(d, dt.time(12, 0))
    morning = nd.loc[:noon - dt.timedelta(minutes=1)]
    if len(morning) < 100:
        return None
    H, L = morning.high.max(), morning.low.min()
    b5 = bars5(nd.loc[noon:])
    up = dn = None           # (bar index of first break, extreme)
    for i, (ts, b) in enumerate(b5.iterrows()):
        end = ts + dt.timedelta(minutes=5)
        if end.time() > LAST_ENTRY:
            return None
        if up is None and b.high > H:
            up = [i, b.high]
        if dn is None and b.low < L:
            dn = [i, b.low]
        if up is not None:
            up[1] = max(up[1], b.high)
            if b.close < H and i - up[0] <= WAIT_BARS:
                return -1, end, up[1], H, L
        if dn is not None:
            dn[1] = min(dn[1], b.low)
            if b.close > L and i - dn[0] <= WAIT_BARS:
                return 1, end, dn[1], H, L
    return None


def run(cfg, books, nifty, exp_days, is_exp):
    rows, stats = [], {"divas": 0, "sweep": 0}
    for d in sorted(books):
        if d not in nifty or (cfg["only_exp"] and not is_exp[d]):
            continue
        stats["divas"] += 1
        s = find_sweep(nifty[d], d)
        if not s:
            continue
        side, ets, ext, H, L = s
        if ets not in nifty[d].index:
            continue
        stats["sweep"] += 1
        ep = float(nifty[d].loc[ets, "open"])
        sl = ext + 2 if side == -1 else ext - 2
        risk = abs(ep - sl)
        if side * (ep - sl) <= 0 or risk > MAX_RISK:
            continue
        risk = max(risk, 8)
        sl = ep - side * risk
        if cfg["tgt"] == "L":
            tgt = L if side == -1 else H
        elif cfg["tgt"] == "2R":
            tgt = ep + side * 2 * risk
        else:
            tgt = None
        if tgt is not None and side * (tgt - ep) <= 0:
            continue
        if cfg.get("min_rr") and tgt is not None and abs(tgt - ep) < cfg["min_rr"] * risk:
            continue
        r = simulate(books[d], nifty[d], d, side, ets, sl, tgt, exp_days[d], last_entry=LAST_ENTRY)
        if r:
            r["expiry_day"] = is_exp[d]
            r["rr"] = round(abs(tgt - ep) / risk, 2) if tgt is not None else None
            rows.append(r)
    return pd.DataFrame(rows), stats


def summary(name, t, st):
    base = {"setup": name, "divas": st["divas"], "sweep_malyo": st["sweep"]}
    if t.empty:
        return dict(base, trades=0)
    p, pts = t.net_rs_1lot, t.nifty_pts
    dd = pd.to_datetime(t.date)
    m = p.groupby(dd.dt.to_period("M")).sum()
    eq = p.cumsum()
    return dict(base, trades=len(t), **{
        "win%": round(100 * (p > 0).mean(), 1), "target%": round(100 * (t.why == "TGT").mean(), 1),
        "total_Rs": int(p.sum()), "PF": pf(p), "PF_v1": pf(p[dd < SPLIT]), "PF_v2": pf(p[dd >= SPLIT]),
        "PF_pts": pf(pts), "pts_v1": pf(pts[dd < SPLIT]), "pts_v2": pf(pts[dd >= SPLIT]),
        "max_DD": int((eq - eq.cummax()).min()), "Rs/mahino": int(m.mean())})


def claim_check(nifty, is_exp):
    """Video no daavo: expiry divase 12 pachhi High tute to 10 ma thi 8 vaar FAIL thaay. Saachu?"""
    brk = fail = 0
    for d, nd in nifty.items():
        if not is_exp.get(d):
            continue
        noon = dt.datetime.combine(d, dt.time(12, 0))
        morning, after = nd.loc[:noon - dt.timedelta(minutes=1)], nd.loc[noon:]
        if len(morning) < 100 or after.empty:
            continue
        H = morning.high.max()
        if after.high.max() > H:
            brk += 1
            if after.close.iloc[-1] < H:
                fail += 1
    return brk, fail


def main():
    books = load_books(dt.date(2000, 1, 1))
    days = sorted(books)
    from notify import load_env
    load_env()
    import dhan_token
    dhan_token.generate_token(notify_on_fail=False)
    one = bo._ist(bo.cached_intraday(days[0] - dt.timedelta(days=5), days[-1] + dt.timedelta(days=1), "1"))
    one = one.set_index("ts")[["open", "high", "low", "close"]].sort_index()
    nifty = {d: g for d, g in one.groupby(one.index.date)}
    fe = bo.make_expiry_finder(days)
    exp_days, is_exp = {}, {}
    for d in days:
        e = fe(d, 0)
        is_exp[d] = e == d
        e = fe(d, 1) if e == d else e
        exp_days[d] = max(((e - d).days if e else 3) + 0.25, 0.25)
    print(f"{len(days)} divas, emaa expiry divas: {sum(is_exp.values())}", flush=True)
    res = []
    for name, cfg in SETUPS.items():
        print("Backtest", name, "...", flush=True)
        t, st = run(cfg, books, nifty, exp_days, is_exp)
        t.to_csv(f"trades_sweep_{name}.csv", index=False)
        res.append(summary(name, t, st))
    pd.set_option("display.width", 250)
    print("\n" + "=" * 140)
    print("12 BAJE LIQUIDITY SWEEP - SACHA DATA. PF_pts = NIFTY points (sauthi bharosa vaalo). Banne varsh 1.2+ hoy to j kaam nu.")
    print("=" * 140)
    print(pd.DataFrame(res).to_string(index=False))
    brk, fail = claim_check(nifty, is_exp)
    print(f"\nVideo no daavo tapaso: expiry divase 12 pachhi Day High tutyo {brk} vaar, emaa divas na ante "
          f"paachho High niche band thayo {fail} vaar = {100 * fail / max(brk, 1):.0f}% (video kahe chhe 80%)")


if __name__ == "__main__":
    main()
