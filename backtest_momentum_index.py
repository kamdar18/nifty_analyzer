"""
SACHO NSE "Nifty200 Momentum 30" INDEX sathe sarkhamani (survivorship bias maapva) +
ETF + TREND FILTER test (bias vagar nu - kaaran ke sacho index chhe).

  1) Sacho index (Dhan IDX_I data) vs aapdu NSE_TOP30_6M backtest -> bias ketlo?
  2) Sacho index + trend filter: NIFTY 50 potani 200-divas average NICHE (mahina na ante) -> cash, upar -> index
     (aa e j chhe je tame Momentum ETF + aapdo filter thi kari shako)

Pehla backtest_momentum.py chalaavyu hovu joie (data cache). Chalavo: venv/bin/python backtest_momentum_index.py
"""
import pandas as pd
import requests

import backtest_momentum as bm

COST_SWITCH = 0.002     # ETF kharid/vechan (brokerage + spread + STT) dar baaju


def find_index():
    df = pd.read_csv(bm.SCRIP_CSV, low_memory=False)
    c = {k.upper(): k for k in df.columns}
    inst = df[c["SEM_INSTRUMENT_NAME"]].astype(str)
    sym = df[c["SEM_TRADING_SYMBOL"]].astype(str).str.upper()
    idx = df[(inst == "INDEX") & sym.str.contains("MOMENT") & sym.str.contains("200")]
    if idx.empty:
        cand = df[(inst == "INDEX") & sym.str.contains("MOM")][c["SEM_TRADING_SYMBOL"]].tolist()
        raise SystemExit(f"Nifty200 Momentum 30 index scrip master ma na malyo. Momentum index: {cand[:20]}")
    row = idx.iloc[0]
    return str(int(row[c["SEM_SMST_SECURITY_ID"]])), str(row[c["SEM_TRADING_SYMBOL"]])


def fund_nav():
    """Dhan paase index no juno data nathi -> sacha Nifty200 Momentum 30 INDEX FUND ni NAV (mfapi.in, AMFI data).
    Sauthi juno 'Direct Growth' fund levo. NAV ma dividend andar chhe ane expense (~0.3-0.5%) baad chhe."""
    best = None
    for q in ("nifty200 momentum 30", "nifty 200 momentum 30"):
        r = requests.get("https://api.mfapi.in/mf/search", params={"q": q}, timeout=30)
        r.raise_for_status()
        for f in r.json():
            n = f["schemeName"].lower()
            if "direct" in n and "growth" in n and "momentum 30" in n and "200" in n and "etf" not in n:
                js = requests.get(f"https://api.mfapi.in/mf/{f['schemeCode']}", timeout=60).json()
                nav = pd.Series({pd.to_datetime(x["date"], format="%d-%m-%Y"): float(x["nav"]) for x in js["data"]})
                nav = nav.sort_index()
                if best is None or nav.index[0] < best[1].index[0]:
                    best = (f["schemeName"], nav)
    if best is None:
        raise SystemExit("mfapi.in par Nifty200 Momentum 30 fund na malyo")
    return best


def trend_switch(series, nifty):
    """Mahina na ante NIFTY 50 >= 200DMA -> aagla mahine index ma, nahi to cash (0%)."""
    ma = nifty.rolling(200).mean()
    dates = series.index
    val, inside, out = 1.0, False, []
    for i in range(len(dates)):
        if i > 0 and inside:
            val *= series.iloc[i] / series.iloc[i - 1]
        if i < len(dates) - 1 and dates[i].month != dates[i + 1].month and ma.iloc[i] == ma.iloc[i]:
            want = nifty.iloc[i] >= ma.iloc[i]
            if want != inside:
                val *= 1 - COST_SWITCH
                inside = want
        out.append(val)
    return pd.Series(out, index=dates)


def main():
    px, nifty = bm.load_prices()
    name, real = fund_nav()
    print(f"Sacho fund: {name} - NAV {real.index[0].date()} thi", flush=True)
    real = real.reindex(px.index).ffill().dropna()
    sim, _ = bm.run(px, nifty, bm.SETUPS["NSE_TOP30_6M"])
    sim_t, _ = bm.run(px, nifty, bm.SETUPS["M12_TOP20_TREND"])
    start = max(sim.index[0], real.index[0])
    real, sim, sim_t = real[real.index >= start], sim[sim.index >= start], sim_t[sim_t.index >= start]
    n50 = nifty[nifty.index >= start]
    real_tf = trend_switch(real, nifty.reindex(real.index))
    rows = [bm.stats("SACHO Momentum30 FUND (NAV)", real / real.iloc[0], "-"),
            bm.stats("SACHO fund + TREND filter", real_tf / real_tf.iloc[0], "-"),
            bm.stats("Aapdu NSE_TOP30_6M (backtest)", sim / sim.iloc[0], "-"),
            bm.stats("Aapdu M12_TOP20_TREND (backtest)", sim_t / sim_t.iloc[0], "-"),
            bm.stats("NIFTY 50", n50 / n50.iloc[0], "-")]
    pd.set_option("display.width", 250)
    print("\n" + "=" * 150)
    print(f"SACHO INDEX vs AAPDU BACKTEST  {start.date()} -> {real.index[-1].date()}  (dividend vagar, tax vagar)")
    print("=" * 150)
    print(pd.DataFrame(rows).drop(columns=["navi_kharidi"]).to_string(index=False))
    yr = pd.DataFrame({"Sacho fund": real, "Fund+TREND": real_tf, "Aapdu NSE_TOP30": sim, "NIFTY 50": n50})
    yr = (100 * yr.resample("YE").last().pct_change().dropna()).round(1)
    yr.index = yr.index.year
    print("\nVarsh mujab return (%):")
    print(yr.to_string())
    gap = bm.stats("a", sim / sim.iloc[0])["CAGR%"] - bm.stats("b", real / real.iloc[0])["CAGR%"]
    print(f"\nSURVIVORSHIP BIAS andaaj: aapdu backtest sacha fund karta {gap:+.1f}% varshik vadhu batave chhe "
          f"(fund ma dividend chhe, aapda backtest ma nathi - etle sacho bias aathi pan thodo vadhu).")


if __name__ == "__main__":
    main()
