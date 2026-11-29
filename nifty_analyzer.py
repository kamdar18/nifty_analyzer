"""
NIFTY 50 - No-chart technical analyser (indicator based) using Dhan API data.

Pipeline:
  1. Dhan API thi NIFTY 50 (IDX_I, securityId 13) na daily / intraday candles lave.
  2. Indicators compute kare: EMA 9/21/50, RSI 14, MACD 12-26-9, Supertrend 10-3, ATR 14.
  3. Score (-5 to +5) banave. Score >= +3 => BUY bias, <= -3 => SELL bias, else NO TRADE.
  4. ATR based Stop Loss ane 1:2 / 1:3 Target suggest kare.
  5. Optional: same rules par historical backtest chalave (win-rate, expectancy).

Environment variables (Dhan ma login karine generate karo):
  DHAN_CLIENT_ID
  DHAN_ACCESS_TOKEN

Usage:
  python nifty_analyzer.py daily
  python nifty_analyzer.py intraday 5          # 5-minute candles
  python nifty_analyzer.py backtest

DISCLAIMER: Aa tool education / research mate chhe. Financial advice nathi.
Live trading pehla paper trading ma test karvu.
"""

import os
import sys
import datetime as dt

import numpy as np
import pandas as pd
import requests

DHAN_BASE = "https://api.dhan.co/v2"
NIFTY_SECURITY_ID = "13"      # NIFTY 50 index (Dhan scrip master mujab)
NIFTY_SEGMENT = "IDX_I"

RR_TARGET = 2.0               # Target = Risk x 2
ATR_SL_MULT = 1.5             # Stop loss = 1.5 x ATR
SCORE_THRESHOLD = 3


# ---------------------------------------------------------------- Dhan data
def _headers():
    try:  # .env file (aa j folder ma) hoy to e vaancho
        from notify import load_env
        load_env()
    except Exception:
        pass
    cid = os.environ.get("DHAN_CLIENT_ID")
    tok = os.environ.get("DHAN_ACCESS_TOKEN")
    if not cid or not tok:
        sys.exit("ERROR: DHAN_CLIENT_ID ane DHAN_ACCESS_TOKEN environment variable set karo.")
    return {
        "access-token": tok,
        "client-id": cid,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _to_df(data: dict) -> pd.DataFrame:
    df = pd.DataFrame({
        "time": pd.to_datetime(data["timestamp"], unit="s"),
        "open": data["open"],
        "high": data["high"],
        "low": data["low"],
        "close": data["close"],
        "volume": data.get("volume", [0] * len(data["close"])),
    })
    return df.sort_values("time").reset_index(drop=True)


def fetch_daily(days: int = 400) -> pd.DataFrame:
    """Daily candles (historical endpoint)."""
    to_d = dt.date.today()
    from_d = to_d - dt.timedelta(days=days)
    body = {
        "securityId": NIFTY_SECURITY_ID,
        "exchangeSegment": NIFTY_SEGMENT,
        "instrument": "INDEX",
        "expiryCode": 0,
        "fromDate": from_d.isoformat(),
        "toDate": to_d.isoformat(),
    }
    r = requests.post(f"{DHAN_BASE}/charts/historical", headers=_headers(), json=body, timeout=30)
    r.raise_for_status()
    return _to_df(r.json())


def fetch_intraday(interval: str = "5", days: int = 5) -> pd.DataFrame:
    """Intraday candles. interval: '1','5','15','25','60' minutes."""
    to_d = dt.date.today()
    from_d = to_d - dt.timedelta(days=days)
    body = {
        "securityId": NIFTY_SECURITY_ID,
        "exchangeSegment": NIFTY_SEGMENT,
        "instrument": "INDEX",
        "interval": interval,
        "fromDate": f"{from_d.isoformat()} 09:15:00",
        "toDate": f"{to_d.isoformat()} 15:30:00",
    }
    r = requests.post(f"{DHAN_BASE}/charts/intraday", headers=_headers(), json=body, timeout=30)
    r.raise_for_status()
    return _to_df(r.json())


# ---------------------------------------------------------------- Indicators
def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - pc).abs(),
        (df["low"] - pc).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    delta = s.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def macd(s: pd.Series, fast=12, slow=26, sig=9):
    line = ema(s, fast) - ema(s, slow)
    signal = ema(line, sig)
    return line, signal, line - signal


def supertrend(df: pd.DataFrame, period: int = 10, mult: float = 3.0) -> pd.Series:
    """Returns +1 (uptrend) / -1 (downtrend) series."""
    a = atr(df, period).values
    hl2 = ((df["high"] + df["low"]) / 2).values
    close = df["close"].values
    upper_b = hl2 + mult * a
    lower_b = hl2 - mult * a
    n = len(df)
    fu = upper_b.copy()
    fl = lower_b.copy()
    direction = np.ones(n)
    for i in range(1, n):
        fu[i] = upper_b[i] if (upper_b[i] < fu[i - 1] or close[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lower_b[i] if (lower_b[i] > fl[i - 1] or close[i - 1] < fl[i - 1]) else fl[i - 1]
        if direction[i - 1] == 1 and close[i] < fl[i]:
            direction[i] = -1
        elif direction[i - 1] == -1 and close[i] > fu[i]:
            direction[i] = 1
        else:
            direction[i] = direction[i - 1]
    return pd.Series(direction, index=df.index)


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    c = df["close"]
    df["ema9"] = ema(c, 9)
    df["ema21"] = ema(c, 21)
    df["ema50"] = ema(c, 50)
    df["rsi14"] = rsi(c, 14)
    df["macd"], df["macd_sig"], df["macd_hist"] = macd(c)
    df["atr14"] = atr(df, 14)
    df["supertrend"] = supertrend(df, 10, 3)
    return df


# ---------------------------------------------------------------- Scoring
def score_row(df: pd.DataFrame, i: int) -> int:
    """Score -5..+5 for bar i (uses only data up to bar i, no look-ahead)."""
    r = df.iloc[i]
    p = df.iloc[i - 1] if i > 0 else r
    s = 0
    s += 1 if r.close > r.ema21 else -1            # price vs EMA21
    s += 1 if r.ema9 > r.ema21 else -1             # short vs medium trend
    s += 1 if r.close > r.ema50 else -1            # long trend
    s += 1 if (50 <= r.rsi14 <= 70) else (-1 if r.rsi14 < 40 or r.rsi14 > 75 else 0)
    s += 1 if (r.macd_hist > 0 and r.macd_hist > p.macd_hist) else (-1 if (r.macd_hist < 0 and r.macd_hist < p.macd_hist) else 0)
    s += int(r.supertrend)                          # +1 / -1
    return int(np.clip(s, -5, 5))


def latest_signal(df: pd.DataFrame) -> dict:
    i = len(df) - 1
    r = df.iloc[i]
    score = score_row(df, i)
    if score >= SCORE_THRESHOLD:
        bias = "BUY (Long)"
        entry = r.close
        sl = entry - ATR_SL_MULT * r.atr14
        risk = entry - sl
        t1 = entry + 2 * risk
        t2 = entry + 3 * risk
    elif score <= -SCORE_THRESHOLD:
        bias = "SELL (Short)"
        entry = r.close
        sl = entry + ATR_SL_MULT * r.atr14
        risk = sl - entry
        t1 = entry - 2 * risk
        t2 = entry - 3 * risk
    else:
        bias, entry, sl, t1, t2 = "NO TRADE", r.close, None, None, None

    # Simple pivot levels from previous bar (classic)
    prev = df.iloc[-2] if len(df) > 1 else r
    pivot = (prev.high + prev.low + prev.close) / 3
    return {
        "time": str(r.time),
        "close": round(r.close, 2),
        "score": score,
        "bias": bias,
        "entry": None if entry is None else round(entry, 2),
        "stop_loss": None if sl is None else round(sl, 2),
        "target_1_RR2": None if t1 is None else round(t1, 2),
        "target_2_RR3": None if t2 is None else round(t2, 2),
        "atr14": round(r.atr14, 2),
        "rsi14": round(r.rsi14, 2),
        "supertrend": "UP" if r.supertrend > 0 else "DOWN",
        "pivot": round(pivot, 2),
        "R1": round(2 * pivot - prev.low, 2),
        "S1": round(2 * pivot - prev.high, 2),
    }


# ---------------------------------------------------------------- Backtest
def backtest(df: pd.DataFrame, max_hold: int = 10) -> dict:
    """Simple rule backtest: enter next bar open on signal, SL/T2 on high/low, time exit."""
    trades = []
    i = 60
    while i < len(df) - 2:
        s = score_row(df, i)
        if abs(s) >= SCORE_THRESHOLD:
            side = 1 if s > 0 else -1
            entry_i = i + 1
            entry = df.open.iloc[entry_i]
            a = df.atr14.iloc[i]
            sl = entry - side * ATR_SL_MULT * a
            tp = entry + side * 2 * ATR_SL_MULT * a
            pnl = None
            for j in range(entry_i, min(entry_i + max_hold, len(df))):
                hi, lo = df.high.iloc[j], df.low.iloc[j]
                if side == 1:
                    if lo <= sl:
                        pnl = sl - entry; break
                    if hi >= tp:
                        pnl = tp - entry; break
                else:
                    if hi >= sl:
                        pnl = entry - sl; break
                    if lo <= tp:
                        pnl = entry - tp; break
            if pnl is None:
                last = min(entry_i + max_hold, len(df)) - 1
                pnl = side * (df.close.iloc[last] - entry)
                j = last
            trades.append(pnl)
            i = j + 1
        else:
            i += 1
    t = pd.Series(trades)
    if t.empty:
        return {"trades": 0}
    wins = t[t > 0]
    losses = t[t <= 0]
    return {
        "trades": int(len(t)),
        "win_rate_%": round(100 * len(wins) / len(t), 2),
        "avg_pnl_pts": round(t.mean(), 2),
        "total_pnl_pts": round(t.sum(), 2),
        "profit_factor": round(wins.sum() / abs(losses.sum()), 2) if losses.sum() != 0 else None,
    }


# ---------------------------------------------------------------- CLI
def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if mode == "daily":
        df = add_indicators(fetch_daily())
    elif mode == "intraday":
        iv = sys.argv[2] if len(sys.argv) > 2 else "5"
        df = add_indicators(fetch_intraday(iv))
    elif mode == "backtest":
        df = add_indicators(fetch_daily(days=1500))
        print(backtest(df))
        return
    else:
        sys.exit("Usage: daily | intraday <minutes> | backtest")

    if len(df) < 60:
        sys.exit("Data ochho chhe (60+ candles joie).")

    sig = latest_signal(df)
    print("=" * 50)
    print("NIFTY 50 SIGNAL")
    print("=" * 50)
    for k, v in sig.items():
        print(f"{k:>16}: {v}")
    print("=" * 50)
    print("Backtest (daily history, same rules):")
    print(backtest(add_indicators(fetch_daily(days=1500))))


if __name__ == "__main__":
    main()
