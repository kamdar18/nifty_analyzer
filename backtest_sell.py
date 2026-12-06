"""
OPTION SELLING backtest - SACHA option bhav (opt_hist/) par. Intraday: entry savare, 15:15 e badhu bandh.

Strategies:
  STRADDLE   : ATM CE + ATM PE vecho (hedge vagar - margin vadhu, ~1.5-2 lakh / lot)
  IRONFLY    : ATM CE + ATM PE vecho, ATM+150 CE ane ATM-150 PE kharido (hedge - margin ~40-60k)
SL rit:
  leg  X%    : dar vechela leg nu potanu SL (premium X% vadhe tyare e leg bandh)
  combo Rs   : aakhi position nu nuksan Rs. X thay tyare badhu bandh (target pan optional)

Chalavo (server par):  venv/bin/python backtest_sell.py
NOTE: expiry na divase data AAGLA week ni expiry nu chhe (fetch tem karyu hatu).
"""
import datetime as dt
import sys

import numpy as np
import pandas as pd

from backtest_real import load_books
from nifty_options import LOT_SIZE, bs_price

EXIT_AT = dt.time(15, 15)
STEP = 50
SLIP = 0.5            # dar leg, dar baaju (ATM option liquid chhe)
BROKER_PER_ORDER = 20.0
OTHER_PCT = 0.05      # exchange + GST + stamp (premium turnover na %), andaaj
STT_SELL_PCT = 0.10   # sell side premium par


STATS = {"leg_min": 0, "model_min": 0, "model_days": set()}


def day_spot(book, t0, t1):
    """Dar minute no NIFTY spot (option data na 'spot' column thi)."""
    parts = [ser.spot for side in ("ce", "pe") for ser in book[side].values()]
    sp = pd.concat(parts)
    sp = sp[(sp.index >= t0) & (sp.index <= t1) & (sp > 0)]
    sp = sp.groupby(level=0).median()
    return sp.reindex(pd.date_range(t0, t1, freq="1min")).ffill()


def leg_series(book, opt, k, t0, t1, spot, expiry_days):
    """Leg na 1-min bhav. Strike ATM+-3 window bahar jaay tyare bhav THIJAVVO nahi:
    sacha NIFTY + chhello IV thi Black-Scholes bhav (ITM/OTM mujab sacho vadhe/ghate)."""
    ser = book[opt].get(float(k))
    if ser is None:
        return None
    s = ser[(ser.index >= t0) & (ser.index <= t1)]
    if s.empty or s.index[0] > t0 + dt.timedelta(minutes=2):
        return None
    idx = pd.date_range(t0, t1, freq="1min")
    s = s.reindex(idx)
    have = s.close.notna()
    last_iv = s.iv.where(s.iv > 1).ffill().bfill().fillna(15.0)
    # chhella SACHA bhav vakhte model vs market no farak (offset) - model bhav ne market sathe jodi rakhe
    obs_close = s.close.ffill()
    obs_spot = s.spot.where(s.close.notna()).ffill()
    obs_ts = pd.Series(np.where(have.values, idx, pd.NaT), index=idx).ffill()
    for i in np.where(~have.values)[0]:
        ts = idx[i]
        T = max((expiry_days - (ts - t0).total_seconds() / 86400), 0.001) / 365
        iv = float(last_iv.iloc[i])
        px = bs_price(float(spot.iloc[i]), float(k), T, iv, opt)
        lc, ls, lt = obs_close.iloc[i], obs_spot.iloc[i], obs_ts.iloc[i]
        if lc == lc and ls == ls and ls > 0 and lt == lt:
            T0 = max((expiry_days - (lt - t0).total_seconds() / 86400), 0.001) / 365
            offset = float(lc) - bs_price(float(ls), float(k), T0, iv, opt)
            px += offset * (T / T0 if T0 > 0 else 0)
        intrinsic = max(float(spot.iloc[i]) - k, 0) if opt == "ce" else max(k - float(spot.iloc[i]), 0)
        px = max(px, intrinsic, 0.05)
        for c in ("open", "high", "low", "close"):
            s.iloc[i, s.columns.get_loc(c)] = px
    STATS["leg_min"] += len(idx)
    STATS["model_min"] += int((~have).sum())
    return s


def run_day(book, d, cfg):
    t0 = dt.datetime.combine(d, cfg["entry"])
    t1 = dt.datetime.combine(d, EXIT_AT)
    # entry vakhte spot
    spot = None
    for opt in ("ce", "pe"):
        for ser in book[opt].values():
            if t0 in ser.index and ser.loc[t0, "spot"] == ser.loc[t0, "spot"]:
                spot = float(ser.loc[t0, "spot"])
                break
        if spot:
            break
    if not spot:
        return None
    atm = round(spot / STEP) * STEP
    sp_series = day_spot(book, t0, t1)
    # expiry sudhi na divas (andaaj): ATM CE+PE bhav thi IV no use nathi, etle weekly na divas gano
    exp_days = cfg.get("_exp_days", {}).get(d, 3.0)
    w = cfg.get("wing")
    legs = [("ce", atm, -1), ("pe", atm, -1)]
    if w:
        legs += [("ce", atm + w, +1), ("pe", atm - w, +1)]
    data = []
    for opt, k, sgn in legs:
        s = leg_series(book, opt, k, t0, t1, sp_series, exp_days)
        if s is None:
            return None
        data.append(s)
    n = len(data[0])
    entry = [float(s.open.iloc[0]) - sgn * SLIP for s, (_, _, sgn) in zip(data, legs)]  # vechie ochhu, kharidie vadhu
    open_ = [True] * len(legs)
    exit_px = [None] * len(legs)
    why = "EOD"

    if any(s.close.isna().any() for s in data):
        return None
    before = STATS["model_min"]
    for i in range(n):
        last = i == n - 1
        # --- leg SL (fakt vechela legs)
        if cfg["sl"][0] == "leg":
            for j, (opt, k, sgn) in enumerate(legs):
                if sgn == -1 and open_[j]:
                    lvl = entry[j] * (1 + cfg["sl"][1] / 100)
                    if data[j].high.iloc[i] >= lvl:
                        exit_px[j] = max(lvl, data[j].open.iloc[i]) + SLIP
                        open_[j] = False
                        why = "LEG-SL"
                        # e baaju no hedge pan bandh
                        for h, (o2, k2, s2) in enumerate(legs):
                            if s2 == 1 and o2 == opt and open_[h]:
                                exit_px[h] = data[h].close.iloc[i] - SLIP
                                open_[h] = False
        # --- combo MTM
        if cfg["sl"][0] == "combo":
            mtm = 0.0
            for j, (opt, k, sgn) in enumerate(legs):
                px = data[j].close.iloc[i] if open_[j] else exit_px[j]
                mtm += sgn * (px - entry[j])
            mtm_rs = mtm * LOT_SIZE
            tgt = cfg["sl"][2] if len(cfg["sl"]) > 2 else None
            if mtm_rs <= -cfg["sl"][1] or (tgt and mtm_rs >= tgt):
                for j, (opt, k, sgn) in enumerate(legs):
                    if open_[j]:
                        exit_px[j] = data[j].close.iloc[i] + (SLIP if sgn == -1 else -SLIP)
                        open_[j] = False
                why = "SL" if mtm_rs < 0 else "TGT"
                break
        if not any(open_):
            break
    for j, (opt, k, sgn) in enumerate(legs):
        if open_[j]:
            exit_px[j] = data[j].close.iloc[-1] + (SLIP if sgn == -1 else -SLIP)

    gross = sum(sgn * (ex - en) for (o, k, sgn), en, ex in zip(legs, entry, exit_px)) * LOT_SIZE
    turnover = sum(en + ex for en, ex in zip(entry, exit_px)) * LOT_SIZE
    sold = sum((en if sgn == -1 else ex) for (o, k, sgn), en, ex in zip(legs, entry, exit_px)) * LOT_SIZE
    cost = BROKER_PER_ORDER * 2 * len(legs) + turnover * OTHER_PCT / 100 + sold * STT_SELL_PCT / 100
    credit = sum(-sgn * en for (o, k, sgn), en in zip(legs, entry))
    move = float((sp_series - spot).abs().max())
    return {"date": d, "atm": atm, "spot": round(spot, 1), "max_move": round(move),
            "credit_pts": round(credit, 1),
            "why": why, "net_rs_1lot": round(gross - cost)}


def summary(name, t):
    if t.empty:
        return {"setup": name, "days": 0}
    p = t.net_rs_1lot
    w, l = p[p > 0], p[p <= 0]
    eq = p.cumsum()
    m = p.groupby(pd.to_datetime(t.date).dt.to_period("M")).sum()
    return {"setup": name, "days": len(t), "win%": round(100 * len(w) / len(t), 1),
            "avg_win": int(w.mean()) if len(w) else 0, "avg_loss": int(l.mean()) if len(l) else 0,
            "worst_day": int(p.min()), "total_Rs": int(p.sum()),
            "PF": round(w.sum() / abs(l.sum()), 2) if l.sum() else None,
            "max_DD": int((eq - eq.cummax()).min()), "Rs/mahino": int(m.mean()),
            "+mahina": f"{(m > 0).sum()}/{len(m)}"}


SETUPS = {
    "STRADDLE_920_leg30":   dict(entry=dt.time(9, 20), wing=None, sl=("leg", 30)),
    "STRADDLE_920_leg50":   dict(entry=dt.time(9, 20), wing=None, sl=("leg", 50)),
    "STRADDLE_920_combo3k": dict(entry=dt.time(9, 20), wing=None, sl=("combo", 3000)),
    "IRONFLY_920_leg30":    dict(entry=dt.time(9, 20), wing=150, sl=("leg", 30)),
    "IRONFLY_920_leg50":    dict(entry=dt.time(9, 20), wing=150, sl=("leg", 50)),
    "IRONFLY_920_combo2k":  dict(entry=dt.time(9, 20), wing=150, sl=("combo", 2000)),
    "IRONFLY_920_combo3k":  dict(entry=dt.time(9, 20), wing=150, sl=("combo", 3000)),
    "IRONFLY_920_c2k_t2k":  dict(entry=dt.time(9, 20), wing=150, sl=("combo", 2000, 2000)),
    "IRONFLY_920_noSL":     dict(entry=dt.time(9, 20), wing=150, sl=("none",)),
    "IRONFLY_1000_leg30":   dict(entry=dt.time(10, 0), wing=150, sl=("leg", 30)),
    "IRONFLY_1000_combo2k": dict(entry=dt.time(10, 0), wing=150, sl=("combo", 2000)),
    "IRONFLY_1100_combo2k": dict(entry=dt.time(11, 0), wing=150, sl=("combo", 2000)),
}


def main():
    from_date = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date(2000, 1, 1)
    books = load_books(from_date)
    days = sorted(books)
    import backtest_options as bo
    fe = bo.make_expiry_finder(days)
    exp_days = {}
    for d in days:
        e = fe(d, 0)
        e = fe(d, 1) if e == d else e      # expiry na divase data aagla week nu chhe
        exp_days[d] = max(((e - d).days if e else 3) + 0.25, 0.25)
    for cfg in SETUPS.values():
        cfg["_exp_days"] = exp_days
    print(f"Sacha option data: {len(days)} divas ({days[0]} -> {days[-1]})", flush=True)
    res, all_t = [], {}
    for name, cfg in SETUPS.items():
        print("Backtest", name, "...", flush=True)
        rows = [r for d in days if (r := run_day(books[d], d, cfg)) is not None]
        t = pd.DataFrame(rows)
        t.to_csv(f"trades_sell_{name}.csv", index=False)
        all_t[name] = t
        res.append(summary(name, t))
    pd.set_option("display.width", 230)
    print("\n" + "=" * 120)
    print(f"OPTION SELLING - SACHA BHAV  {days[0]} -> {days[-1]}  (1 lot = {LOT_SIZE}, brokerage+STT+charges+slippage sathe)")
    print("=" * 120)
    out = pd.DataFrame(res)
    print(out.to_string(index=False))
    print("=" * 120)
    best = out.sort_values("total_Rs", ascending=False).iloc[0]["setup"]
    t = all_t[best]
    print(f"\nSauthi saro: {best} - quarter mujab:")
    q = t.groupby(pd.to_datetime(t.date).dt.to_period("Q")).net_rs_1lot.agg(["count", "sum"])
    print(q.to_string())
    print("\nSauthi kharab 5 divas:")
    print(t.nsmallest(5, "net_rs_1lot")[["date", "spot", "max_move", "credit_pts", "why", "net_rs_1lot"]].to_string(index=False))
    print(f"\nData nondh: {100 * STATS['model_min'] / max(STATS['leg_min'], 1):.1f}% leg-minute ATM+-3 bahar hata "
          f"(e Black-Scholes thi ganya, thijavya nahi).")
    for name in ("IRONFLY_920_noSL", "IRONFLY_920_combo2k"):
        t = all_t[name]
        big = t[t.max_move >= 150]
        print(f"{name}: NIFTY 150+ point chaalyo e divas {len(big)} -> sarerash Rs.{int(big.net_rs_1lot.mean()) if len(big) else 0}, "
              f"baaki divas sarerash Rs.{int(t[t.max_move < 150].net_rs_1lot.mean())}")


if __name__ == "__main__":
    main()
