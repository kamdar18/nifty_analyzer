"""1-MIN NIFTY data -> Excel, Telegram par. (export_nifty_data.py jevu j, pan 1 minute)
File 1: nifty_1min_DATE.xlsx  = NIFTY 1-min candles + aaj ni puri option chain + saar
File 2..: nifty_opt_1min_YYYY-MM.xlsx = dar MAHINA ni alag file (ATM-3..ATM+3 CE/PE, 1-min) - Excel/Telegram size limit mate
Chalavo: venv/bin/python export_1min.py      (6 mahina)   |   venv/bin/python export_1min.py 3
"""
import datetime as dt
import glob
import os
import sys

import pandas as pd

from export_nifty_data import HERE, OPT_DIR, bo, chain_today, dhan_token, send_telegram, summary

ORDER = {f"ATM{k:+d}" if k else "ATM": k for k in range(-3, 4)}


def candles1(start, end):
    df = bo._ist(bo.fetch_intraday_range(start, end, "1"))
    df = df[(df.ts.dt.time >= dt.time(9, 15)) & (df.ts.dt.time < dt.time(15, 30))]
    return pd.DataFrame({"date": df.ts.dt.date, "time": df.ts.dt.strftime("%H:%M"), "open": df.open.round(2),
                         "high": df.high.round(2), "low": df.low.round(2), "close": df.close.round(2)}).reset_index(drop=True)


def options1(start):
    months = {}
    for fn in sorted(glob.glob(os.path.join(OPT_DIR, "*.pkl"))):
        d = dt.date.fromisoformat(os.path.basename(fn)[:10])
        if d < start:
            continue
        df = pd.read_pickle(fn)
        if df.empty:
            continue
        cols = [c for c in ("strike", "open", "high", "low", "close", "volume", "oi", "iv", "spot") if c in df]
        o = df[["ts", "opt", "rel"] + cols].copy()
        o.insert(0, "time", o.ts.dt.strftime("%H:%M"))
        o.insert(0, "date", o.ts.dt.date)
        o["opt"] = o.opt.str.upper()
        o["_r"] = o.rel.map(ORDER)
        o = o.sort_values(["ts", "opt", "_r"]).drop(columns=["ts", "_r"])
        for c in ("open", "high", "low", "close", "iv", "spot"):
            if c in o:
                o[c] = o[c].round(2)
        months.setdefault(f"{d:%Y-%m}", []).append(o)
    return {m: pd.concat(v, ignore_index=True) for m, v in months.items()}


def write(fn, sheets):
    with pd.ExcelWriter(fn, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name, index=False)
            xw.sheets[name].freeze_panes = "A2"
    print(f"File: {fn} ({os.path.getsize(fn) / 1e6:.1f} MB)", flush=True)


def main():
    months = float(sys.argv[1]) if len(sys.argv) > 1 else 6
    dhan_token.generate_token(notify_on_fail=False)
    today = dt.date.today()
    start = today - dt.timedelta(days=int(30.5 * months))
    print(f"NIFTY 1-min candles {start} -> {today} ...", flush=True)
    cd = candles1(start, today)
    print(f"  {len(cd)} candles", flush=True)
    sheets = {"nifty_1min": cd}
    try:
        ch, exp, spot = chain_today()
        sheets["chain_aaj"], sheets["saar"] = ch, summary(ch, exp, spot)
    except Exception as e:
        print(f"  Aaj ni option chain na mali: {e}", flush=True)
    fn = os.path.join(HERE, f"nifty_1min_{today}.xlsx")
    write(fn, sheets)
    send_telegram(fn, f"NIFTY 1-min candles {start} -> {today} ({len(cd)}) + aaj ni option chain")
    print("Option 1-min data (mahina mujab) ...", flush=True)
    for m, o in options1(start).items():
        fn = os.path.join(HERE, f"nifty_opt_1min_{m}.xlsx")
        write(fn, {f"options_{m}": o})
        send_telegram(fn, f"NIFTY options 1-min {m} (ATM-3..ATM+3 CE/PE) - {len(o)} rows, {o.date.min()} -> {o.date.max()}")
    print("PURU.", flush=True)


if __name__ == "__main__":
    main()
