"""
STRADDLE SUDHARO - sacha option bhav par. NIFTY / BANKNIFTY / SENSEX (jeno data hoy e).

1) Variant: entry samay (9:20 / 9:45 / 10:15) x leg SL (30 / 50 / 70%)
2) Mukhya (9:20 leg50) ne todi ne juo: expiry sudhi na divas, India VIX, gap, weekday
   -> kya divase straddle NA vechvu e shodhva
3) Filter test (banne varsh alag PF sathe - fakt 1 varsh ma saaru e bharosa nu nathi)
4) Badha index saathe (portfolio): roj no total

Chalavo:  venv/bin/python backtest_straddle.py                (badha index jeno data chhe)
          venv/bin/python backtest_straddle.py NIFTY
"""
import datetime as dt
import os
import sys

import pandas as pd

import backtest_sell as bs
from backtest_real import load_books
from indices import INDEX, VIX_ID, make_finder

HERE = os.path.dirname(os.path.abspath(__file__))
SPLIT = dt.date(2025, 12, 1)

VARIANTS = {
    "920_leg30":  dict(entry=dt.time(9, 20), wing=None, sl=("leg", 30)),
    "920_leg50":  dict(entry=dt.time(9, 20), wing=None, sl=("leg", 50)),
    "920_leg70":  dict(entry=dt.time(9, 20), wing=None, sl=("leg", 70)),
    "945_leg50":  dict(entry=dt.time(9, 45), wing=None, sl=("leg", 50)),
    "1015_leg50": dict(entry=dt.time(10, 15), wing=None, sl=("leg", 50)),
    "1015_leg70": dict(entry=dt.time(10, 15), wing=None, sl=("leg", 70)),
}
BASE = "920_leg50"


def pf(p):
    w, l = p[p > 0].sum(), -p[p <= 0].sum()
    return round(w / l, 2) if l else None


def stats(name, t):
    if t.empty:
        return {"setup": name, "divas": 0}
    p = t.net_rs_1lot
    d = pd.to_datetime(t.date)
    eq = p.cumsum()
    m = p.groupby(d.dt.to_period("M")).sum()
    return {"setup": name, "divas": len(t), "win%": round(100 * (p > 0).mean(), 1),
            "avg_win": int(p[p > 0].mean()) if (p > 0).any() else 0,
            "avg_loss": int(p[p <= 0].mean()) if (p <= 0).any() else 0,
            "worst": int(p.min()), "total_Rs": int(p.sum()), "PF": pf(p),
            "PF_v1": pf(p[d < pd.Timestamp(SPLIT)]), "PF_v2": pf(p[d >= pd.Timestamp(SPLIT)]),
            "max_DD": int((eq - eq.cummax()).min()), "Rs/mahino": int(m.mean()),
            "+mahina": f"{(m > 0).sum()}/{len(m)}"}


def daily_close(sid, d0, d1):
    import backtest_options as bo
    df = bo._ist(bo._hist(sid, d0, d1))
    return df.groupby("date").agg(open=("open", "first"), close=("close", "last"))


def bucket_table(t, col, bins, labels):
    t = t.copy()
    t["b"] = pd.cut(t[col], bins=bins, labels=labels, right=False)
    rows = []
    for b, g in t.groupby("b", observed=True):
        p = g.net_rs_1lot
        dd = pd.to_datetime(g.date)
        rows.append({col: b, "divas": len(g), "win%": round(100 * (p > 0).mean(), 1), "sarerash_Rs": int(p.mean()),
                     "PF": pf(p), "PF_v1": pf(p[dd < pd.Timestamp(SPLIT)]), "PF_v2": pf(p[dd >= pd.Timestamp(SPLIT)])})
    return pd.DataFrame(rows).to_string(index=False)


def run_index(name, vix):
    cfg_i = INDEX[name]
    opt_dir = os.path.join(HERE, cfg_i["dir"])
    if not os.path.isdir(opt_dir) or not os.listdir(opt_dir):
        print(f"\n{name}: data nathi ({cfg_i['dir']}/) - pehla: venv/bin/python fetch_options_hist.py 2 {name}")
        return None
    books = load_books(dt.date(2000, 1, 1), opt_dir)
    days = sorted(books)
    bs.STEP, bs.LOT_SIZE, bs.SLIP = cfg_i["step"], cfg_i["lot"], cfg_i["slip"]
    fe = make_finder(name, days)
    exp_days = {}
    for d in days:
        e = fe(d, 0)
        e = fe(d, 1) if e == d else e
        exp_days[d] = max(((e - d).days if e else 3) + 0.25, 0.25)
    print(f"\n##### {name}: {len(days)} divas ({days[0]} -> {days[-1]}), lot {cfg_i['lot']}, step {cfg_i['step']}", flush=True)
    res, all_t = [], {}
    for vname, cfg in VARIANTS.items():
        cfg = dict(cfg, _exp_days=exp_days)
        rows = [r for d in days if (r := bs.run_day(books[d], d, cfg)) is not None]
        t = pd.DataFrame(rows)
        all_t[vname] = t
        res.append(stats(vname, t))
        print("  ", vname, "puru", flush=True)
    pd.set_option("display.width", 230)
    print(pd.DataFrame(res).to_string(index=False))

    # ---- mukhya setup ne todi ne juo
    t = all_t[BASE].copy()
    if t.empty:
        return None
    t["dte"] = [exp_days[d] - 0.25 for d in t.date]
    t["weekday"] = [d.weekday() for d in t.date]
    ix = daily_close(cfg_i["sid"], days[0] - dt.timedelta(days=10), days[-1] + dt.timedelta(days=1))
    prev_close = ix.close.shift(1)
    t["gap%"] = [abs((ix.open.get(d) - prev_close.get(d)) / prev_close.get(d) * 100) if d in ix.index else None
                 for d in t.date]
    vprev = vix.close.shift(1)
    t["vix"] = [vprev.get(d) for d in t.date]
    t["vix_jump"] = [(vix.open.get(d) - vprev.get(d)) if d in vix.index else None for d in t.date]
    t.to_csv(f"trades_straddle_{name}.csv", index=False)

    print(f"\n{name} {BASE} - EXPIRY SUDHI NA DIVAS (0 = expiry divas, pan te divase aagli expiry vechiye chhie):")
    print(bucket_table(t, "dte", [0, 1, 2, 3, 4, 7, 15, 40], ["0", "1", "2", "3", "4-6", "7-14", "15+"]))
    print(f"\n{name} {BASE} - WEEKDAY (0=Som ... 4=Shukra):")
    print(bucket_table(t, "weekday", [0, 1, 2, 3, 4, 5], ["Som", "Mangal", "Budh", "Guru", "Shukra"]))
    print(f"\n{name} {BASE} - INDIA VIX (aagla divas no close):")
    print(bucket_table(t, "vix", [0, 11, 12.5, 14, 16, 19, 100], ["<11", "11-12.5", "12.5-14", "14-16", "16-19", "19+"]))
    print(f"\n{name} {BASE} - GAP (savare open vs kaal close, %):")
    print(bucket_table(t, "gap%", [0, 0.25, 0.5, 1, 10], ["<0.25", "0.25-0.5", "0.5-1", "1+"]))

    # ---- simple filter (VIX vadhyo hoy / moto gap) - banne varsh juo
    filt = {
        "badha divas": t,
        "gap<0.5% j": t[t["gap%"] < 0.5],
        "gap<1% j": t[t["gap%"] < 1],
        "VIX 11-19 j": t[(t.vix >= 11) & (t.vix < 19)],
        "VIX jump<1 j": t[t.vix_jump < 1],
        "gap<1 + VIX jump<1": t[(t["gap%"] < 1) & (t.vix_jump < 1)],
    }
    print(f"\n{name} {BASE} - FILTER TEST:")
    print(pd.DataFrame([stats(k, v) for k, v in filt.items()]).to_string(index=False))
    print("\nSauthi kharab 5 divas:")
    print(t.nsmallest(5, "net_rs_1lot")[["date", "spot", "max_move", "credit_pts", "gap%", "vix", "why", "net_rs_1lot"]]
          .to_string(index=False))
    return t


def main():
    names = [a.upper() for a in sys.argv[1:]] or list(INDEX)
    from notify import load_env
    load_env()
    import dhan_token
    dhan_token.generate_token(notify_on_fail=False)
    vix = daily_close(VIX_ID, dt.date(2024, 11, 1), dt.date.today() + dt.timedelta(days=1))
    out = {}
    for n in names:
        t = run_index(n, vix)
        if t is not None:
            out[n] = t
    if len(out) > 1:
        print("\n" + "=" * 100)
        print(f"BADHA INDEX SAATHE ({BASE}, dar index 1 lot) - roj no total:")
        daily = pd.concat([v.set_index("date").net_rs_1lot.rename(k) for k, v in out.items()], axis=1)
        print("Index vachche sambandh (correlation - ochho = saaru, risk vahechay):")
        print(daily.corr().round(2).to_string())
        both = daily.dropna()
        tot = both.sum(axis=1).rename("net_rs_1lot").reset_index().rename(columns={"index": "date"})
        print(pd.DataFrame([stats("SAATHE (jya badha no data)", tot)]).to_string(index=False))


if __name__ == "__main__":
    main()
