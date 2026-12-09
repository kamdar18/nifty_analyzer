"""
NAVA ENTRY LOGIC - SACHA OPTION BHAV par (opt_hist/) - ATM option BUY, NIFTY level par SL/target.

Entries:
  ORB     : 9:15 thi pehli N minute no high/low. Pachhi 1-min close high upar -> CE, low niche -> PE (divas ma 1 vaar)
  PDHL    : aagla divas no high/low breakout (aaj no open kaal na range ni andar hoy to j)
  GAPGO   : gap-up/down (>0.3%) pachhi pehli 15 min gap ni disha ma -> e j disha ma trade
  GAPFADE : gap-up/down (>0.3%) pachhi pehli 15 min ulṭi disha ma -> gap bharay e disha ma (target = kaal no close)
Exit: SL NIFTY level par (range ni bijji baaju), target R mujab ke 15:15 (EOD).

Server par:  venv/bin/python backtest_entries.py
"""
import datetime as dt
import sys

import numpy as np
import pandas as pd

import backtest_options as bo
from backtest_real import load_books
from backtest_sell import day_spot, leg_series
from nifty_options import LOT_SIZE

SLIP = 1.5
EXIT_AT = dt.time(15, 15)
STEP = 50


def cost_rs(buy, sell):
    return 40 + sell * LOT_SIZE * 0.001 + (buy + sell) * LOT_SIZE * 0.0005


def simulate(book, nday, d, side, entry_ts, sl, tgt, exp_days, last_entry=dt.time(14, 30), mode="buy"):
    """mode buy: signal ni disha nu option BUY (CE signal -> CE buy).
    mode sell: ulṭu option SELL (CE signal -> PE sell; theta aapna taraf)."""
    if entry_ts.time() > last_entry or entry_ts not in nday.index:
        return None
    opt = "ce" if side == 1 else "pe"
    if mode == "sell":
        opt = "pe" if side == 1 else "ce"
    spot0 = float(nday.loc[entry_ts, "open"])
    k = round(spot0 / STEP) * STEP
    t1 = dt.datetime.combine(d, EXIT_AT)
    sp = day_spot(book, entry_ts, t1)
    T0 = exp_days - (entry_ts - dt.datetime.combine(d, dt.time(9, 15))).total_seconds() / 86400
    ser = leg_series(book, opt, k, entry_ts, t1, sp, T0)
    if ser is None or ser.close.isna().all():
        return None
    first = float(ser.open.iloc[0])
    why, exit_ts = "EOD", None
    for ts, b in nday.loc[entry_ts:t1].iterrows():
        if side == 1:
            if b.low <= sl:
                why, exit_ts = "SL", ts
                break
            if tgt is not None and b.high >= tgt:
                why, exit_ts = "TGT", ts
                break
        else:
            if b.high >= sl:
                why, exit_ts = "SL", ts
                break
            if tgt is not None and b.low <= tgt:
                why, exit_ts = "TGT", ts
                break
        exit_ts = ts
    px = ser.close.loc[:exit_ts].dropna()
    if px.empty:
        return None
    last = float(px.iloc[-1])
    if mode == "sell":
        sell, buy = first - SLIP, last + SLIP
    else:
        buy, sell = first + SLIP, max(last - SLIP, 0.05)
    net = (sell - buy) * LOT_SIZE - cost_rs(buy, sell)
    spot_x = float(nday.loc[exit_ts, "close"])
    pts = side * (spot_x - spot0) - 2.0   # NIFTY futures jevu: 2 point kharch
    return {"date": d, "entry": entry_ts, "exit": exit_ts, "side": "CE" if side == 1 else "PE",
            "strike": k, "buy": round(buy, 2), "sell": round(sell, 2), "nifty_risk": round(abs(spot0 - sl), 1),
            "why": why, "net_rs_1lot": round(net), "nifty_pts": round(pts, 1)}


def first_break(nday, start, hi, lo):
    """start pachhi pehli 1-min CLOSE je hi upar ke lo niche jaay. Return (side, entry_ts) ke None."""
    seg = nday.loc[start:]
    for ts, b in seg.iterrows():
        if ts.time() > dt.time(14, 30):
            return None
        if b.close > hi:
            return 1, ts + dt.timedelta(minutes=1)
        if b.close < lo:
            return -1, ts + dt.timedelta(minutes=1)
    return None


def levels(side, entry_px, sl, R, max_risk):
    risk = abs(entry_px - sl)
    if max_risk and risk > max_risk:
        sl = entry_px - side * max_risk
        risk = max_risk
    risk = max(risk, 10)
    tgt = None if R is None else entry_px + side * R * risk
    return sl, tgt


def run(name, cfg, books, nifty, exp_days):
    rows = []
    days = sorted(books)
    for n, d in enumerate(days):
        if d not in nifty or n == 0 or days[n - 1] not in nifty:
            continue
        nd, pd_ = nifty[d], nifty[days[n - 1]]
        o0 = dt.datetime.combine(d, dt.time(9, 15))
        kind = cfg["kind"]
        sig = None
        if kind == "ORB":
            win = nd.loc[o0:o0 + dt.timedelta(minutes=cfg["mins"] - 1)]
            if len(win) < cfg["mins"] - 2:
                continue
            hi, lo = win.high.max(), win.low.min()
            br = first_break(nd, o0 + dt.timedelta(minutes=cfg["mins"]), hi, lo)
            if br:
                side, ets = br
                sl = (lo if side == 1 else hi) if cfg.get("sl") != "mid" else (hi + lo) / 2
                sig = (side, ets, sl)
        elif kind == "PDHL":
            ph, pl = pd_.high.max(), pd_.low.min()
            op = nd.open.iloc[0]
            if not (pl < op < ph):
                continue
            br = first_break(nd, o0 + dt.timedelta(minutes=5), ph, pl)
            if br:
                side, ets = br
                lvl = ph if side == 1 else pl
                sig = (side, ets, lvl - side * cfg["buf"])
        elif kind in ("GAPGO", "GAPFADE"):
            pc = pd_.close.iloc[-1]
            op = nd.open.iloc[0]
            gap = (op - pc) / pc * 100
            if abs(gap) < cfg["gap"]:
                continue
            win = nd.loc[o0:o0 + dt.timedelta(minutes=14)]
            if len(win) < 12:
                continue
            c15 = win.close.iloc[-1]
            gdir = 1 if gap > 0 else -1
            ets = o0 + dt.timedelta(minutes=15)
            if kind == "GAPGO" and np.sign(c15 - op) == gdir:
                side = gdir
                sl = win.low.min() if side == 1 else win.high.max()
                sig = (side, ets, sl)
            if kind == "GAPFADE" and np.sign(c15 - op) == -gdir:
                side = -gdir
                sl = win.high.max() if side == -1 else win.low.min()
                sig = (side, ets, sl, pc)
        if not sig or sig[1] not in nd.index:
            continue
        side, ets, sl = sig[0], sig[1], sig[2]
        ep = float(nd.loc[ets, "open"])
        if side * (ep - sl) <= 0:
            continue
        if kind == "GAPFADE" and cfg.get("fill"):
            sl, _ = levels(side, ep, sl, None, cfg.get("max_risk"))
            tgt = sig[3]
        else:
            sl, tgt = levels(side, ep, sl, cfg.get("R"), cfg.get("max_risk"))
        r = simulate(books[d], nd, d, side, ets, sl, tgt, exp_days[d], mode=cfg.get("mode", "buy"))
        if r:
            rows.append(r)
    return pd.DataFrame(rows)


def pf(p):
    w, l = p[p > 0].sum(), -p[p <= 0].sum()
    return round(w / l, 2) if l else None


def summary(name, t):
    if t.empty:
        return {"setup": name, "trades": 0}
    p = t.net_rs_1lot
    eq = p.cumsum()
    y = pd.to_datetime(t.date).dt.year
    m = p.groupby(pd.to_datetime(t.date).dt.to_period("M")).sum()
    split = pd.Timestamp("2025-12-01")
    first, second = p[pd.to_datetime(t.date) < split], p[pd.to_datetime(t.date) >= split]
    return {"setup": name, "trades": len(t), "win%": round(100 * (p > 0).mean(), 1),
            "avg_win": int(p[p > 0].mean()) if (p > 0).any() else 0,
            "avg_loss": int(p[p <= 0].mean()) if (p <= 0).any() else 0,
            "total_Rs": int(p.sum()), "PF": pf(p), "PF_varsh1": pf(first), "PF_varsh2": pf(second),
            "max_DD": int((eq - eq.cummax()).min()), "Rs/mahino": int(m.mean()),
            "+mahina": f"{(m > 0).sum()}/{len(m)}",
            "PF_pts": pf(t.nifty_pts), "pts_v1": pf(t.nifty_pts[pd.to_datetime(t.date) < split]),
            "pts_v2": pf(t.nifty_pts[pd.to_datetime(t.date) >= split])}


SETUPS = {
    "ORB15_R1":        dict(kind="ORB", mins=15, R=1, max_risk=60),
    "ORB15_R2":        dict(kind="ORB", mins=15, R=2, max_risk=60),
    "ORB15_EOD":       dict(kind="ORB", mins=15, R=None, max_risk=60),
    "ORB15_mid_R2":    dict(kind="ORB", mins=15, R=2, max_risk=60, sl="mid"),
    "ORB30_R2":        dict(kind="ORB", mins=30, R=2, max_risk=80),
    "ORB30_EOD":       dict(kind="ORB", mins=30, R=None, max_risk=80),
    "PDHL_R2":         dict(kind="PDHL", buf=30, R=2),
    "PDHL_EOD":        dict(kind="PDHL", buf=30, R=None),
    "GAPGO_0.3_R2":    dict(kind="GAPGO", gap=0.3, R=2, max_risk=80),
    "GAPGO_0.3_EOD":   dict(kind="GAPGO", gap=0.3, R=None, max_risk=80),
    "GAPFADE_0.3_fill": dict(kind="GAPFADE", gap=0.3, fill=True, max_risk=80),
    "GAPFADE_0.5_fill": dict(kind="GAPFADE", gap=0.5, fill=True, max_risk=100),
    "GAPFADE_0.3_R1":  dict(kind="GAPFADE", gap=0.3, R=1, max_risk=80),
}
for _n in ["ORB15_R1", "ORB15_EOD", "ORB30_R2", "PDHL_R2", "GAPGO_0.3_R2", "GAPFADE_0.3_R1"]:
    SETUPS["SELL_" + _n] = dict(SETUPS[_n], mode="sell")


def main():
    books = load_books(dt.date(2000, 1, 1))
    days = sorted(books)
    print(f"Sacha option data: {len(days)} divas ({days[0]} -> {days[-1]})", flush=True)
    from notify import load_env
    load_env()
    import dhan_token
    dhan_token.generate_token(notify_on_fail=False)
    one = bo._ist(bo.cached_intraday(days[0] - dt.timedelta(days=5), days[-1] + dt.timedelta(days=1), "1"))
    one = one.set_index("ts")[["open", "high", "low", "close"]].sort_index()
    nifty = {d: g for d, g in one.groupby(one.index.date)}
    fe = bo.make_expiry_finder(days)
    exp_days = {}
    for d in days:
        e = fe(d, 0)
        e = fe(d, 1) if e == d else e
        exp_days[d] = max(((e - d).days if e else 3) + 0.25, 0.25)
    only = [a.upper() for a in sys.argv[1:]]
    res = []
    for name, cfg in SETUPS.items():
        if only and not any(name.upper().startswith(o) for o in only):
            continue
        print("Backtest", name, "...", flush=True)
        t = run(name, cfg, books, nifty, exp_days)
        t.to_csv(f"trades_entry_{name}.csv", index=False)
        res.append(summary(name, t))
    pd.set_option("display.width", 240)
    print("\n" + "=" * 130)
    print(f"NAVA ENTRY - SACHA OPTION BHAV (ATM buy)  {days[0]} -> {days[-1]}  slip {SLIP}/baaju + charges")
    print("PF_varsh1 = Dec-2024..Nov-2025, PF_varsh2 = Dec-2025..Dec-2026 (banne 1.2+ hoy to j bharoso)")
    print("=" * 130)
    out = pd.DataFrame(res)
    print(out.drop(columns=["PF_pts", "pts_v1", "pts_v2"], errors="ignore").to_string(index=False))
    print("\nDISHA SACHI CHHE? - NIFTY points ma (futures jevu, 2 pt kharch). PF_pts 1.2+ = entry ma dam chhe")
    print(out[["setup", "trades", "PF", "PF_pts", "pts_v1", "pts_v2"]].to_string(index=False))


if __name__ == "__main__":
    main()
