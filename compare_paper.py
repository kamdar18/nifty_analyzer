"""
Paper trades (sacha bhav) vs backtest (model) - e j divaso par sarkhamani.
Server par:  venv/bin/python compare_paper.py
"""
import datetime as dt
import sys

import pandas as pd

from notify import load_env
load_env()
import dhan_token
dhan_token.generate_token(notify_on_fail=False)
import backtest_options as bo
import nifty_analyzer as v1

FROM = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date(2026, 11, 30)
today = dt.date.today()
start = FROM - dt.timedelta(days=3)

print("Data lavu chhu...")
vdf = bo._ist(bo._hist(bo.VIX_SECURITY_ID, start - dt.timedelta(days=30), today))
vix = dict(zip(vdf["date"], vdf["close"]))
intra = bo.prepare(bo.fetch_intraday_range(start - dt.timedelta(days=40), today, "15"))
fine = bo.Bars(bo._ist(bo.fetch_intraday_range(start - dt.timedelta(days=2), today, "1")), 1)

cfg = bo.SETUPS["R_lock_rev"]
bt = bo.run(intra, vix, cfg, start, fine=fine)
bt["date"] = pd.to_datetime(bt["entry"]).dt.date
bt = bt[bt["date"] >= FROM]

pt = pd.read_csv("paper_trades.csv")
pt["date"] = pd.to_datetime(pt["entry_time"]).dt.date
pt = pt[pt["date"] >= FROM]

pd.set_option("display.width", 200)
print("\n===== BACKTEST (model) =====")
print(bt[["entry", "exit", "option", "kind", "buy", "exit_prem", "why", "net_rs_1lot"]].to_string(index=False))
print("\n===== PAPER (sacha bhav) =====")
cols = [c for c in ["entry_time", "exit_time", "option", "kind", "buy", "sl", "exit", "why", "net_rs_1lot"] if c in pt]
print(pt[cols].to_string(index=False))

print("\n===== DIVAS MUJAB =====")
d = pd.DataFrame({"backtest_Rs": bt.groupby("date").net_rs_1lot.sum(),
                  "backtest_trades": bt.groupby("date").size(),
                  "paper_Rs": pt.groupby("date").net_rs_1lot.sum(),
                  "paper_trades": pt.groupby("date").size()}).fillna(0).astype(int)
print(d.to_string())
print("\nTOTAL  backtest Rs", int(bt.net_rs_1lot.sum()), "| paper Rs", int(pt.net_rs_1lot.sum()))
if "sl" in pt:
    s = pt[pt.why == "SL"]
    print("SL slippage (sarerash, option point):", round((s.sl - s.exit).mean(), 2))
