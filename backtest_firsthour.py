"""
"PEHLI CANDLE = DIN KA PLAN" (video) - sacha data par test.

Niyam (video mujab):
  1) 9:15-10:15 ni pehli 1-kalak candle puri thay tya sudhi trade nahi
  2) CHHAT box (sellers) = body na upar thi upar ni wick sudhi. ZAMEEN box (buyers) = body na niche thi niche ni wick sudhi
     (wick body karta 1.5x thi lambi hoy to fakt wick ni toch par patli line)
  3) 5-min ma bhav CHHAT box ma aave + MAZBOOT laal candle (body >= 50% range) = signal
     aagli candle signal na low niche close = confirm -> PE.  ZAMEEN ma ulṭu -> CE
  4) SL 20 point, Target 40 point (2x)
Variants: FIX20_40 (video), BOX_2R (SL box ni bahar, target 2R), FIX20_EOD (15:15 sudhi)

Chalavo:  venv/bin/python backtest_firsthour.py
"""
import datetime as dt

import pandas as pd

import backtest_options as bo
from backtest_entries import pf, simulate
from backtest_real import load_books
from backtest_sweep import bars5

SPLIT = pd.Timestamp("2025-12-01")
LAST_ENTRY = dt.time(14, 30)
SETUPS = {
    "FIX20_40":  dict(sl="fix", risk=20, tgt=40),
    "FIX20_EOD": dict(sl="fix", risk=20, tgt=None),
    "BOX_2R":    dict(sl="box", rr=2),
    "FIX30_60":  dict(sl="fix", risk=30, tgt=60),
}


def boxes(h1):
    o, h, l, c = h1.open.iloc[0], h1.high.max(), h1.low.min(), h1.close.iloc[-1]
    bh, bl = max(o, c), min(o, c)
    body = max(bh - bl, 1)
    up = (h - 5, h) if (h - bh) > 1.5 * body else (bh, h)
    dn = (l, l + 5) if (bl - l) > 1.5 * body else (l, bl)
    return up, dn


def find(nd, d):
    t0 = dt.datetime.combine(d, dt.time(9, 15))
    h1 = nd.loc[t0:t0 + dt.timedelta(minutes=59)]
    if len(h1) < 50:
        return None
    up, dn = boxes(h1)
    b = bars5(nd.loc[t0 + dt.timedelta(minutes=60):])
    rows = list(b.iterrows())
    for i in range(len(rows) - 1):
        ts, s = rows[i]
        nts, n = rows[i + 1]
        entry = nts + dt.timedelta(minutes=5)
        if entry.time() > LAST_ENTRY:
            return None
        rng = max(s.high - s.low, 0.5)
        strong = abs(s.close - s.open) >= 0.5 * rng
        if s.high >= up[0] and s.close < s.open and strong and n.close < s.low:
            return -1, entry, up
        if s.low <= dn[1] and s.close > s.open and strong and n.close > s.high:
            return 1, entry, dn
    return None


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
    exp_days = {}
    for d in days:
        e = fe(d, 0)
        e = fe(d, 1) if e == d else e
        exp_days[d] = max(((e - d).days if e else 3) + 0.25, 0.25)
    sig = {d: find(nifty[d], d) for d in days if d in nifty}
    print(f"{len(days)} divas, signal malya {sum(1 for v in sig.values() if v)} divase", flush=True)
    res = []
    for name, cfg in SETUPS.items():
        rows = []
        for d, s in sig.items():
            if not s or s[1] not in nifty[d].index:
                continue
            side, ets, box = s
            ep = float(nifty[d].loc[ets, "open"])
            if cfg["sl"] == "fix":
                sl = ep - side * cfg["risk"]
                tgt = None if cfg["tgt"] is None else ep + side * cfg["tgt"]
            else:
                sl = (box[1] + 2) if side == -1 else (box[0] - 2)
                risk = abs(ep - sl)
                if side * (ep - sl) <= 0 or risk > 60:
                    continue
                tgt = ep + side * cfg["rr"] * max(risk, 8)
            r = simulate(books[d], nifty[d], d, side, ets, sl, tgt, exp_days[d], last_entry=LAST_ENTRY)
            if r:
                rows.append(r)
        t = pd.DataFrame(rows)
        t.to_csv(f"trades_firsthour_{name}.csv", index=False)
        p, pts, dd = t.net_rs_1lot, t.nifty_pts, pd.to_datetime(t.date)
        res.append({"setup": name, "trades": len(t), "win%": round(100 * (p > 0).mean(), 1),
                    "target%": round(100 * (t.why == "TGT").mean(), 1), "total_Rs": int(p.sum()),
                    "PF": pf(p), "PF_v1": pf(p[dd < SPLIT]), "PF_v2": pf(p[dd >= SPLIT]),
                    "PF_pts": pf(pts), "pts_v1": pf(pts[dd < SPLIT]), "pts_v2": pf(pts[dd >= SPLIT])})
    pd.set_option("display.width", 220)
    print("\nPEHLI CANDLE = DIN KA PLAN - sacha data (ATM option, aagli weekly expiry). Banne varsh 1.2+ hoy to j kaam nu.")
    print(pd.DataFrame(res).to_string(index=False))


if __name__ == "__main__":
    main()
