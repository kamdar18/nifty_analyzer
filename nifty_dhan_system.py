"""
Nifty 50 chart analysis + signal + backtest using Dhan API
-----------------------------------------------------------
Setup:
    pip install dhanhq pandas numpy
    export DHAN_CLIENT_ID="xxxx"
    export DHAN_ACCESS_TOKEN="xxxx"

Run:
    python nifty_dhan_system.py analyze      # chhello trading day no analysis + signal
    python nifty_dhan_system.py analyze 2026-11-26   # koi pan juni date no analysis
    python nifty_dhan_system.py backtest     # last ~1 year 15m backtest
    python nifty_dhan_system.py compare      # filters sathe/vagar compare (cache vapre)
    python nifty_dhan_system.py demo         # fake data par logic test (API vagar)

NOTE: Aa script FAKT signal ape chhe. Order place nathi karti (safety mate).
Educational tool chhe, financial advice nahi. Paper trade pehla.
"""
import os
import sys
import time
from datetime import date, timedelta

import numpy as np
import pandas as pd

# ---------------- CONFIG ----------------
NIFTY_SECURITY_ID = "13"       # Nifty 50 index (Dhan scrip master thi verify karjo)
EXCHANGE_SEGMENT = "IDX_I"
INSTRUMENT = "INDEX"
ATR_STOP_MULT = 1.5            # stop = 1.5 x ATR
RR = 2.0                       # target = 2R
COST_POINTS = 4.0              # per trade andaazit cost+slippage (index points)
RISK_PER_TRADE_PCT = 1.0       # capital no max 1% risk per trade


# ---------------- DATA ----------------
def get_client():
    from dhanhq import DhanContext, dhanhq
    try:
        from dhan_auth import ensure_token       # dhan_config.json + auto renew
        cid, tok = ensure_token()
    except ImportError:                          # dhan_auth.py na hoy to juni rit
        cid, tok = os.environ["DHAN_CLIENT_ID"], os.environ["DHAN_ACCESS_TOKEN"]
    ctx = DhanContext(cid, tok)
    return dhanhq(ctx)


def _to_df(resp):
    if not resp or resp.get("status") != "success":
        raise RuntimeError(f"Dhan API error: {resp}")
    d = resp["data"]
    df = pd.DataFrame({k: d[k] for k in ["open", "high", "low", "close", "volume"]})
    ts = pd.to_datetime(d["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata")
    df.index = ts
    return df


def fetch_daily(dhan, days=500):
    r = dhan.historical_daily_data(
        NIFTY_SECURITY_ID, EXCHANGE_SEGMENT, INSTRUMENT,
        (date.today() - timedelta(days=days)).isoformat(), date.today().isoformat())
    return _to_df(r)


def fetch_intraday(dhan, days=365, interval=15):
    """Dhan intraday ek request ma limited range aape chhe, etle chunks ma.
    Rate limit (DH-904) aave to thodu ruki ne pharithi try kare chhe."""
    frames, end = [], date.today()
    start = end - timedelta(days=days)
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=28), end)
        ok = False
        for attempt in range(6):
            try:
                r = dhan.intraday_minute_data(
                    NIFTY_SECURITY_ID, EXCHANGE_SEGMENT, INSTRUMENT,
                    cur.isoformat(), nxt.isoformat(), interval)
                frames.append(_to_df(r))
                ok = True
                break
            except RuntimeError as e:
                if "DH-904" in str(e) or "Rate" in str(e):
                    time.sleep(3 * (attempt + 1))      # ruko ane pharithi
                    continue
                print("chunk skip", cur, e)
                break
            except Exception as e:
                print("chunk skip", cur, e)
                break
        if not ok:
            print("chunk NA malyo:", cur, "-", nxt)
        time.sleep(1.5)                                # chunks vache gap
        cur = nxt + timedelta(days=1)
    df = pd.concat(frames).sort_index()
    return df[~df.index.duplicated()]


def load_intraday_cached(dhan, days=365, refresh=False, path="nifty_15m_cache.csv"):
    """Backtest mate data ek vaar kheechi ne CSV ma save, pachhi fast chale."""
    if os.path.exists(path) and not refresh:
        df = pd.read_csv(path, index_col=0)
        df.index = pd.to_datetime(df.index, utc=True).tz_convert("Asia/Kolkata")
        print(f"Cache vaparyu: {path} ({len(df)} candles). Navo data mate: backtest refresh")
        return df
    df = fetch_intraday(dhan, days=days)
    df.to_csv(path)
    return df


# ---------------- INDICATORS ----------------
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def atr(df, n=14):
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def add_indicators(df):
    df = df.copy()
    df["ema20"], df["ema50"] = ema(df.close, 20), ema(df.close, 50)
    df["rsi"], df["atr"] = rsi(df.close), atr(df)
    return df


def daily_bias(daily):
    """+1 = bullish, -1 = bearish, 0 = sideways (trade na karo)."""
    d = add_indicators(daily)
    d["bias"] = 0
    d.loc[(d.close > d.ema50) & (d.ema20 > d.ema50), "bias"] = 1
    d.loc[(d.close < d.ema50) & (d.ema20 < d.ema50), "bias"] = -1
    return d


# ---------------- SIGNALS ----------------
def build_signals(intra, daily):
    """
    Daily trend filter + 15m pullback entry.
    Long : daily bullish, price pachhla 3 candle ema20 ni niche hati, have close>ema20 ane RSI>50
    Short: ulto
    Previous day na daily bias vapre chhe (look-ahead bias tadva).
    """
    d = daily_bias(daily)
    bias = d["bias"].shift(1)                       # kal sudhi no bias
    bias.index = bias.index.tz_convert("Asia/Kolkata").normalize()
    df = add_indicators(intra)
    df["bias"] = bias.reindex(df.index.normalize()).values
    df["bias"] = df["bias"].fillna(0)

    below = (df.close < df.ema20).rolling(3).max().shift(1) == 1
    above = (df.close > df.ema20).rolling(3).max().shift(1) == 1
    long_sig = (df.bias == 1) & below & (df.close > df.ema20) & (df.rsi > 50)
    short_sig = (df.bias == -1) & above & (df.close < df.ema20) & (df.rsi < 50)
    df["signal"] = 0
    df.loc[long_sig, "signal"] = 1
    df.loc[short_sig, "signal"] = -1
    # entry time filter: pehla 15 min ane chhella 45 min avoid
    t = df.index.hour * 60 + df.index.minute
    df.loc[(t < 9 * 60 + 30) | (t > 14 * 60 + 45), "signal"] = 0
    return df


# ---------------- BACKTEST ----------------
def backtest(df):
    trades, i, n = [], 0, len(df)
    while i < n - 1:
        sig = df.signal.iloc[i]
        if sig == 0 or np.isnan(df.atr.iloc[i]):
            i += 1
            continue
        entry = df.open.iloc[i + 1]                  # next candle open par entry
        risk = ATR_STOP_MULT * df.atr.iloc[i]
        stop, tgt = entry - sig * risk, entry + sig * risk * RR
        day = df.index[i + 1].date()
        exit_p, j = None, i + 1
        while j < n:
            h, l = df.high.iloc[j], df.low.iloc[j]
            hit_stop = (l <= stop) if sig == 1 else (h >= stop)
            hit_tgt = (h >= tgt) if sig == 1 else (l <= tgt)
            if hit_stop:                              # conservative: pehla stop gano
                exit_p = stop
                break
            if hit_tgt:
                exit_p = tgt
                break
            if df.index[j].date() != day or j == n - 1:   # intraday: day end exit
                exit_p = df.close.iloc[j - 1] if df.index[j].date() != day else df.close.iloc[j]
                break
            j += 1
        pnl = sig * (exit_p - entry) - COST_POINTS
        trades.append({"time": df.index[i + 1], "side": "LONG" if sig == 1 else "SHORT",
                       "entry": entry, "exit": exit_p, "risk_pts": risk, "pnl_pts": pnl,
                       "R": pnl / risk})
        i = j + 1
    return pd.DataFrame(trades)


def report(t):
    if t.empty:
        print("Koi trade nathi malyo.")
        return
    wins = t[t.pnl_pts > 0]
    eq = t.R.cumsum()
    dd = (eq - eq.cummax()).min()
    print(f"Trades        : {len(t)}")
    print(f"Win rate      : {len(wins) / len(t) * 100:.1f}%")
    print(f"Avg R / trade : {t.R.mean():.3f}   (expectancy; >0 hovu joiye)")
    print(f"Total R       : {t.R.sum():.1f}")
    print(f"Max drawdown  : {dd:.1f} R")
    gp, gl = t.pnl_pts[t.pnl_pts > 0].sum(), -t.pnl_pts[t.pnl_pts < 0].sum()
    print(f"Profit factor : {gp / gl if gl else float('inf'):.2f}")
    # walk-forward: pehla 60% vs chhella 40%
    k = int(len(t) * 0.6)
    print(f"In-sample R   : {t.R[:k].mean():.3f}   Out-of-sample R: {t.R[k:].mean():.3f}")
    print("Jo out-of-sample ghano nabalo hoy to strategy overfit chhe.")


# ---------------- FILTER COMPARISON ----------------
def apply_filter(df, name):
    """Signal ni upar vadharana filters. Baseline ma kai badlatu nathi."""
    df = df.copy()
    t = df.index.hour * 60 + df.index.minute
    keep = pd.Series(True, index=df.index)
    if name in ("time", "time+trend", "time+trend+dayopen"):
        keep &= (t >= 10 * 60) & (t <= 14 * 60 + 30)            # 10:00 - 14:30 j entry
    if name in ("trend", "time+trend", "time+trend+dayopen"):
        up, dn = df.ema20 > df.ema50, df.ema20 < df.ema50        # 15m trend sathe
        keep &= ((df.signal == 1) & up) | ((df.signal == -1) & dn)
    if name in ("dayopen", "time+trend+dayopen"):
        day_open = df.groupby(df.index.date).open.transform("first")
        keep &= ((df.signal == 1) & (df.close > day_open)) | ((df.signal == -1) & (df.close < day_open))
    df.loc[~keep, "signal"] = 0
    return df


def summary_line(name, t):
    if t.empty:
        return f"{name:22}| koi trade nathi"
    gp, gl = t.pnl_pts[t.pnl_pts > 0].sum(), -t.pnl_pts[t.pnl_pts < 0].sum()
    eq = t.R.cumsum()
    k = int(len(t) * 0.6)
    return (f"{name:22}| {len(t):4d} | {(t.pnl_pts > 0).mean() * 100:5.1f}% | {t.R.mean():+.3f} | "
            f"{t.R.sum():+6.1f} | {gp / gl if gl else float('inf'):4.2f} | {(eq - eq.cummax()).min():6.1f} | "
            f"{t.R[:k].mean():+.3f} | {t.R[k:].mean():+.3f}")


def compare(df):
    print("Variant               |Trades| Win%  | AvgR   | TotR   | PF   | MaxDD  | IS R   | OOS R")
    print("-" * 95)
    for name in ["baseline", "time", "trend", "dayopen", "time+trend", "time+trend+dayopen"]:
        print(summary_line(name, backtest(apply_filter(df, name))))
    print("\nSavdhani: 6 variants test karya, etle ek 'saru' dekhay e sanyog pan hoy shake.")
    print("Tyare j bharoso karo jyare IS ane OOS banne positive hoy ane trades 60+ hoy.")


# ---------------- LIVE ANALYSIS ----------------
def cut_to_date(df, d):
    """Fakt e date sudhi no data rakho (date: 'YYYY-MM-DD')."""
    lim = pd.Timestamp(d, tz="Asia/Kolkata")
    return df[df.index.normalize() <= lim]


def day_summary(df, daily):
    last_day = df.index[-1].normalize()
    day = df[df.index.normalize() == last_day]
    prev = daily[daily.index.normalize() < last_day]
    pc = prev.close.iloc[-1] if len(prev) else float("nan")
    print(f"Day OHLC  : O {day.open.iloc[0]:.1f} | H {day.high.max():.1f} | "
          f"L {day.low.min():.1f} | C {day.close.iloc[-1]:.1f}")
    print(f"Prev close: {pc:.1f} | Change {day.close.iloc[-1] - pc:+.1f} pts "
          f"({(day.close.iloc[-1] / pc - 1) * 100:+.2f}%)")
    sigs = day[day.signal != 0]
    if sigs.empty:
        print("Aa divse koi signal nahi aavyo.")
    else:
        for t, r in sigs.iterrows():
            risk = ATR_STOP_MULT * r.atr
            side = "LONG" if r.signal == 1 else "SHORT"
            print(f"Signal {t:%H:%M} {side} @ {r.close:.1f} | SL {r.close - r.signal * risk:.1f} "
                  f"| TGT {r.close + r.signal * risk * RR:.1f}")


def analyze(df, daily, target=None):
    if target:
        df, daily = cut_to_date(df, target), cut_to_date(daily, target)
        if df.empty or daily.empty:
            print("Aa date no data nathi (holiday/weekend hoy shake ke data range ni bahar).")
            return
    d = daily_bias(daily).iloc[-1]
    x = df.iloc[-1]
    bias_txt = {1: "BULLISH", -1: "BEARISH", 0: "SIDEWAYS"}[int(d.bias)]
    hi20, lo20 = daily.high.tail(20).max(), daily.low.tail(20).min()
    print(f"\n=== NIFTY 50 analysis ({df.index[-1]:%d-%b-%Y %H:%M}) ===")
    print(f"Daily close {d.close:.1f} | EMA20 {d.ema20:.1f} | EMA50 {d.ema50:.1f} | RSI {d.rsi:.1f} | Bias: {bias_txt}")
    print(f"20-day resistance {hi20:.1f} | support {lo20:.1f} | Daily ATR {d.atr:.1f}")
    print(f"15m close {x.close:.1f} | EMA20 {x.ema20:.1f} | RSI {x.rsi:.1f} | ATR {x.atr:.1f}")
    day_summary(df, daily)
    sig = int(x.signal)
    if sig == 0:
        print("Chhelli candle par signal: KOI NAHI (wait karo).")
        return
    risk = ATR_STOP_MULT * x.atr
    side = "LONG" if sig == 1 else "SHORT"
    print(f"Signal: {side} | entry ~{x.close:.1f} | SL {x.close - sig * risk:.1f} | "
          f"Target {x.close + sig * risk * RR:.1f} | Risk {risk:.1f} pts")
    print(f"Position size: capital na {RISK_PER_TRADE_PCT}% risk mujab lot ginjo "
          f"(Nifty lot size NSE par check karo).")


# ---------------- DEMO (fake data) ----------------
def fake_data():
    rng = np.random.default_rng(1)
    days = pd.bdate_range(end=date.today(), periods=400, tz="Asia/Kolkata")
    c = 20000 + np.cumsum(rng.normal(8, 120, len(days)))
    daily = pd.DataFrame({"open": c, "high": c + 80, "low": c - 80, "close": c,
                          "volume": 1}, index=days)
    idx = []
    for dday in days[-120:]:
        idx += list(pd.date_range(dday.replace(hour=9, minute=15), periods=25, freq="15min"))
    p = daily.close.iloc[-120:].repeat(25).values + np.cumsum(rng.normal(0, 12, len(idx)))
    intra = pd.DataFrame({"open": p, "high": p + 10, "low": p - 10, "close": p + rng.normal(0, 4, len(idx)),
                          "volume": 1}, index=pd.DatetimeIndex(idx))
    return intra, daily


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "analyze"
    target = sys.argv[2] if len(sys.argv) > 2 else None   # jemke 2026-11-26
    if mode == "demo":
        intra, daily = fake_data()
        print("DEMO: fake data, result no koi arth nathi - fakt logic check.")
        df = build_signals(intra, daily)
        report(backtest(df))
        compare(df)
        analyze(df, daily, target)
    else:
        dhan = get_client()
        daily = fetch_daily(dhan)
        if mode == "compare":
            intra = load_intraday_cached(dhan, days=365)
            compare(build_signals(intra, daily))
        elif mode == "backtest":
            intra = load_intraday_cached(dhan, days=365, refresh=(target == 'refresh'))
            df = build_signals(intra, daily)
            t = backtest(df)
            report(t)
            t.to_csv("backtest_trades.csv", index=False)
            print("Trades saved: backtest_trades.csv")
        else:
            back = 20
            if target:
                back = (date.today() - date.fromisoformat(target)).days + 20
            intra = fetch_intraday(dhan, days=back)
            df = build_signals(intra, daily)
            analyze(df, daily, target)
