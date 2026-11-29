"""
NIFTY 50 analyser v2 - v1 ni upar:
  * Backtest ma round-trip cost points ma minus thay chhe
  * Filter: long fakt jo close > EMA200, short fakt jo close < EMA200
"""
import sys
import numpy as np
import pandas as pd
import nifty_analyzer as v1

ROUND_TRIP_COST_PTS = 8.0
EMA_TREND = 200
SCORE_THRESHOLD = v1.SCORE_THRESHOLD


def add_trend(df):
    df = v1.add_indicators(df)
    df["ema200"] = v1.ema(df["close"], EMA_TREND)
    return df


def allowed(df, i, side):
    c, e = df.close.iloc[i], df.ema200.iloc[i]
    if np.isnan(e):
        return False
    return (side == 1 and c > e) or (side == -1 and c < e)


def backtest_v2(df, max_hold=10):
    gross, net = [], []
    i = EMA_TREND + 5
    while i < len(df) - 2:
        s = v1.score_row(df, i)
        side = 1 if s >= SCORE_THRESHOLD else (-1 if s <= -SCORE_THRESHOLD else 0)
        if side == 0 or not allowed(df, i, side):
            i += 1
            continue
        entry_i = i + 1
        entry = df.open.iloc[entry_i]
        a = df.atr14.iloc[i]
        sl = entry - side * v1.ATR_SL_MULT * a
        tp = entry + side * 2 * v1.ATR_SL_MULT * a
        pnl, j = None, entry_i
        for j in range(entry_i, min(entry_i + max_hold, len(df))):
            hi, lo = df.high.iloc[j], df.low.iloc[j]
            if side == 1:
                if lo <= sl: pnl = sl - entry; break
                if hi >= tp: pnl = tp - entry; break
            else:
                if hi >= sl: pnl = entry - sl; break
                if lo <= tp: pnl = entry - tp; break
        if pnl is None:
            pnl = side * (df.close.iloc[j] - entry)
        gross.append(pnl)
        net.append(pnl - ROUND_TRIP_COST_PTS)
        i = j + 1

    if not gross:
        return {"trades": 0}

    def stats(arr):
        t = pd.Series(arr, dtype=float)
        w, l = t[t > 0], t[t <= 0]
        return {
            "win_rate_%": round(100 * len(w) / len(t), 2),
            "avg_pts": round(t.mean(), 2),
            "total_pts": round(t.sum(), 2),
            "profit_factor": round(w.sum() / abs(l.sum()), 2) if l.sum() != 0 else None,
        }

    return {"trades": len(gross), "gross": stats(gross),
            "net_after_cost": stats(net), "cost_per_trade_pts": ROUND_TRIP_COST_PTS}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if mode == "backtest":
        print(backtest_v2(add_trend(v1.fetch_daily(days=1500))))
        return
    df = add_trend(v1.fetch_daily())
    i = len(df) - 1
    s = v1.score_row(df, i)
    side = 1 if s >= SCORE_THRESHOLD else (-1 if s <= -SCORE_THRESHOLD else 0)
    sig = v1.latest_signal(df)
    if side != 0 and not allowed(df, i, side):
        sig["bias"] = "NO TRADE (EMA200 trend filter)"
        sig["stop_loss"] = sig["target_1_RR2"] = sig["target_2_RR3"] = None
    for k, v in sig.items():
        print(f"{k:>16}: {v}")
    print("Backtest:", backtest_v2(add_trend(v1.fetch_daily(days=1500))))


if __name__ == "__main__":
    main()