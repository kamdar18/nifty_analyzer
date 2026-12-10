"""
MOMENTUM (lambe gaale stocks) BACKTEST - NIFTY 200 na stocks, Dhan daily data (2014 thi).

Vichaar: je stocks chhella 6-12 mahina ma sauthi mazboot chale chhe, e aagal pan saara chale chhe (20 varsh nu research).
Dar mahine (ke 6 mahine) top N stocks, sarkha bhaag ma. Kharcho (STT+charges+slippage) 0.3% dar baaju.

Setups:
  M12_TOP20      : 12-1 mahina return (chhello mahino chhodi ne), top 20, dar mahine
  M6_TOP20       : 6 mahina return, top 20, dar mahine
  NSE_TOP30_6M   : NSE jevu (6M ane 12M return / volatility), top 30, dar 6 mahine (Jun/Dec)
  *_TREND        : NIFTY 50 potani 200-divas average NICHE hoy to CASH (moṭa ghatada thi bachva)
  M12_TOP10_TREND: vadhu kendrit (10 stock)

CHETAVANI: universe = AAJNI NIFTY 200 list. Juna varsh ma je stocks pachhi list mathi nikli gaya
(kharab chalya) e aama nathi -> result thodu VADHAARE saaru dekhaay (survivorship bias).

Chalavo:  venv/bin/python backtest_momentum.py          (pehli vaar data download ~5-10 min)
"""
import datetime as dt
import io
import os
import sys
import time

import numpy as np
import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "momentum_data")
SCRIP_CSV = os.path.join(HERE, "cache_scrip_master.csv")
START = dt.date(2014, 1, 1)
COST = 0.003
LISTS = ["https://www.niftyindices.com/IndexConstituent/ind_nifty200list.csv",
         "https://archives.nseindia.com/content/indices/ind_nifty200list.csv"]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}

SETUPS = {
    "M12_TOP20":        dict(look="12-1", n=20, every=1, trend=False),
    "M12_TOP20_TREND":  dict(look="12-1", n=20, every=1, trend=True),
    "M6_TOP20":         dict(look="6", n=20, every=1, trend=False),
    "M6_TOP20_TREND":   dict(look="6", n=20, every=1, trend=True),
    "NSE_TOP30_6M":     dict(look="nse", n=30, every=6, trend=False),
    "NSE_TOP30_6M_TREND": dict(look="nse", n=30, every=6, trend=True),
    "M12_TOP10_TREND":  dict(look="12-1", n=10, every=1, trend=True),
}


# ------------------------------------------------------------------ data
def universe():
    fn = os.path.join(DATA, "nifty200_list.csv")
    if not os.path.exists(fn):
        last = None
        for u in LISTS:
            try:
                r = requests.get(u, headers=UA, timeout=30)
                r.raise_for_status()
                pd.read_csv(io.StringIO(r.text))
                with open(fn, "w") as f:
                    f.write(r.text)
                break
            except Exception as e:
                last = e
        else:
            sys.exit(f"NIFTY 200 list download na thayu: {last}")
    return pd.read_csv(fn)["Symbol"].astype(str).str.strip().tolist()


def scrip_ids(symbols):
    fresh = os.path.exists(SCRIP_CSV) and time.time() - os.path.getmtime(SCRIP_CSV) < 20 * 3600
    if not fresh:
        r = requests.get("https://images.dhan.co/api-data/api-scrip-master.csv", timeout=120)
        r.raise_for_status()
        with open(SCRIP_CSV, "wb") as f:
            f.write(r.content)
    df = pd.read_csv(SCRIP_CSV, low_memory=False)
    c = {k.upper(): k for k in df.columns}
    m = df[(df[c["SEM_EXM_EXCH_ID"]].astype(str) == "NSE") & (df[c["SEM_INSTRUMENT_NAME"]].astype(str) == "EQUITY")]
    if "SEM_SERIES" in c:
        m = m[m[c["SEM_SERIES"]].astype(str) == "EQ"]
    ids = dict(zip(m[c["SEM_TRADING_SYMBOL"]].astype(str), m[c["SEM_SMST_SECURITY_ID"]].astype(int).astype(str)))
    return {s: ids[s] for s in symbols if s in ids}, [s for s in symbols if s not in ids]


def daily(sid, seg, inst):
    import nifty_analyzer as v1
    parts, s = [], START
    today = dt.date.today()
    while s < today:
        e = min(s + dt.timedelta(days=365 * 4), today)
        body = {"securityId": sid, "exchangeSegment": seg, "instrument": inst, "expiryCode": 0,
                "fromDate": s.isoformat(), "toDate": e.isoformat()}
        for attempt in range(5):
            r = requests.post(f"{v1.DHAN_BASE}/charts/historical", headers=v1._headers(), json=body, timeout=60)
            if r.status_code == 429:
                time.sleep(2 + attempt * 2)
                continue
            break
        if r.status_code == 200:
            js = r.json()
            if js.get("close"):
                parts.append(v1._to_df(js))
        else:
            print(f"    {sid} {s}->{e}: API {r.status_code} {r.text[:120]}", flush=True)
        time.sleep(0.25)
        s = e + dt.timedelta(days=1)
    if not parts:
        return None
    df = pd.concat(parts).drop_duplicates("time").sort_values("time")
    df["date"] = (df["time"] + pd.Timedelta(hours=5, minutes=30)).dt.normalize()
    return df.set_index("date")["close"]


def load_prices():
    os.makedirs(DATA, exist_ok=True)
    from notify import load_env
    load_env()
    import dhan_token
    dhan_token.generate_token(notify_on_fail=False)
    syms = universe()
    ids, missing = scrip_ids(syms)
    if missing:
        print(f"Scrip master ma na malya ({len(missing)}): {', '.join(missing[:15])}")
    closes = {}
    for n, (s, sid) in enumerate(ids.items(), 1):
        fn = os.path.join(DATA, f"{s}.pkl")
        if os.path.exists(fn) and time.time() - os.path.getmtime(fn) < 3 * 86400:
            ser = pd.read_pickle(fn)
        else:
            ser = daily(sid, "NSE_EQ", "EQUITY")
            if ser is None:
                print(f"  {s}: data nathi")
                continue
            ser.to_pickle(fn)
            print(f"  [{n}/{len(ids)}] {s}: {len(ser)} divas", flush=True)
        closes[s] = ser
    fn = os.path.join(DATA, "_NIFTY50.pkl")
    if os.path.exists(fn) and time.time() - os.path.getmtime(fn) < 3 * 86400:
        nifty = pd.read_pickle(fn)
    else:
        nifty = daily("13", "IDX_I", "INDEX")
        nifty.to_pickle(fn)
    px = pd.DataFrame(closes).sort_index()
    px = px[px.index >= pd.Timestamp(START)]
    return px, nifty.reindex(px.index).ffill()


# ------------------------------------------------------------------ backtest
def scores(px, i, look):
    """i = rebalance divas no index. Return score Series (vadhu = mazboot)."""
    hist = px.iloc[: i + 1]
    ok = hist.iloc[-260:].notna().all()            # 1 varsh no puro data hoy e j
    p0 = hist.iloc[-1]
    if look == "12-1":
        s = hist.iloc[-22] / hist.iloc[-253] - 1
    elif look == "6":
        s = p0 / hist.iloc[-127] - 1
    else:   # NSE jevu: (6M/vol + 12M/vol) z-score
        vol = np.log(hist.iloc[-253:]).diff().std() * np.sqrt(252)
        r6, r12 = (p0 / hist.iloc[-127] - 1) / vol, (p0 / hist.iloc[-253] - 1) / vol
        z = lambda x: (x - x[ok].mean()) / x[ok].std()
        s = (z(r6) + z(r12)) / 2
    return s[ok].dropna()


def run(px, nifty, cfg):
    dates = px.index
    month_end = [i for i in range(253, len(dates) - 1) if dates[i].month != dates[i + 1].month]
    if cfg["every"] == 6:
        month_end = [i for i in month_end if dates[i].month in (6, 12)]
    ma200 = nifty.rolling(200).mean()
    val, w = 1.0, {}
    curve = pd.Series(index=dates, dtype=float)
    reb = set(month_end)
    first = month_end[0]
    trades = 0
    for i in range(first, len(dates)):
        if i > first and w:
            r = px.iloc[i] / px.iloc[i - 1] - 1
            gross = sum(w[s] * (1 + (r[s] if r[s] == r[s] else 0)) for s in w)
            tot = sum(w.values())
            w = {s: w[s] * (1 + (r[s] if r[s] == r[s] else 0)) / gross * tot for s in w}
            val *= gross / tot if tot else 1
        curve.iloc[i] = val
        if i in reb:
            cash = cfg["trend"] and nifty.iloc[i] < ma200.iloc[i]
            target = {}
            if not cash:
                top = scores(px, i, cfg["look"]).nlargest(cfg["n"]).index
                target = {s: 1 / len(top) for s in top}
            turnover = sum(abs(target.get(s, 0) - w.get(s, 0)) for s in set(target) | set(w))
            trades += sum(1 for s in target if s not in w)
            val *= 1 - turnover * COST
            curve.iloc[i] = val
            w = target
    return curve.dropna(), trades


def stats(name, curve, extra=""):
    yrs = (curve.index[-1] - curve.index[0]).days / 365.25
    cagr = curve.iloc[-1] ** (1 / yrs) - 1
    dd = (curve / curve.cummax() - 1).min()
    yr = curve.resample("YE").last().pct_change().dropna()
    m = curve.resample("ME").last().pct_change().dropna()
    half = curve.index[0] + (curve.index[-1] - curve.index[0]) / 2
    c1, c2 = curve[curve.index <= half], curve[curve.index > half]
    cg = lambda c: (c.iloc[-1] / c.iloc[0]) ** (365.25 / max((c.index[-1] - c.index[0]).days, 1)) - 1
    return {"setup": name, "CAGR%": round(100 * cagr, 1), "CAGR_pehla_ardha%": round(100 * cg(c1), 1),
            "CAGR_bijju_ardha%": round(100 * cg(c2), 1), "max_ghatado%": round(100 * dd, 1),
            "kharab_varsh%": round(100 * yr.min(), 1), "saaru_varsh%": round(100 * yr.max(), 1),
            "+mahina%": round(100 * (m > 0).mean(), 1), "1L_nu_aaje": int(100000 * curve.iloc[-1] / curve.iloc[0]),
            "navi_kharidi": extra}


def main():
    px, nifty = load_prices()
    print(f"\n{px.shape[1]} stocks, {px.index[0].date()} -> {px.index[-1].date()}", flush=True)
    res, curves = [], {}
    for name, cfg in SETUPS.items():
        c, n = run(px, nifty, cfg)
        curves[name] = c
        res.append(stats(name, c, n))
    start = min(c.index[0] for c in curves.values())
    bench = nifty[nifty.index >= start] / nifty[nifty.index >= start].iloc[0]
    res.append(stats("NIFTY 50 (sarkhamani)", bench, "-"))
    pd.set_option("display.width", 250)
    print("\n" + "=" * 150)
    print(f"MOMENTUM - NIFTY 200 stocks, kharcho {COST * 100:.1f}% dar baaju. (Dividend vagar - NIFTY pan dividend vagar)")
    print("CHETAVANI: aajni NIFTY 200 list vaapri chhe -> juna varsh nu result thodu vadhu saaru dekhaay (survivorship bias)")
    print("=" * 150)
    out = pd.DataFrame(res)
    print(out.to_string(index=False))
    best = out.iloc[:-1].sort_values("CAGR%", ascending=False).iloc[0]["setup"]
    yr = pd.DataFrame({best: curves[best].resample("YE").last().pct_change(),
                       "NIFTY 50": bench.resample("YE").last().pct_change()}).dropna()
    yr.index = yr.index.year
    print(f"\nVarsh mujab return (%): {best} vs NIFTY 50")
    print((100 * yr).round(1).to_string())
    c = curves[best]
    top = scores(px, len(px) - 1, SETUPS[best]["look"]).nlargest(SETUPS[best]["n"])
    trend_ok = nifty.iloc[-1] >= nifty.rolling(200).mean().iloc[-1]
    print(f"\nAAJ NI LIST ({best}) - NIFTY 200-DMA upar? {'HAA' if trend_ok else 'NA (trend filter = cash)'}:")
    print(", ".join(top.index))
    c.to_csv("momentum_curve_best.csv")


if __name__ == "__main__":
    main()
