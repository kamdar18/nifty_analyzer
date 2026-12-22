"""1-MIN NIFTY data -> Excel, Telegram par. (export_nifty_data.py jevu j, pan 1 minute)
File 1: nifty_1min_DATE.xlsx  = NIFTY 1-min candles + aaj ni puri option chain + saar
File 2..: nifty_opt_1min_YYYY-MM.xlsx = dar MAHINA ni alag file (ATM-3..ATM+3 CE/PE, 1-min) - Excel/Telegram size limit mate
Chalavo: venv/bin/python export_1min.py      (6 mahina)   |   venv/bin/python export_1min.py 3
Adhvachhe atke to:  venv/bin/python export_1min.py 6 2026-08   (fakt 2026-08 thi aagal na option mahina, candle file fari nahi)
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
    """Mahina mujab ek-ek DataFrame aape (aakho data ek saathe memory ma nahi - server 1GB RAM)."""
    cur, parts = None, []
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
        m = f"{d:%Y-%m}"
        if cur is not None and m != cur and parts:
            yield cur, pd.concat(parts, ignore_index=True)
            parts = []
        cur = m
        parts.append(o)
    if parts:
        yield cur, pd.concat(parts, ignore_index=True)


def write(fn, sheets):
    try:   # xlsxwriter: ghanu jaldi ane ochhi RAM
        import xlsxwriter  # noqa: F401
        xw = pd.ExcelWriter(fn, engine="xlsxwriter", engine_kwargs={"options": {"constant_memory": True}})
    except ImportError:
        xw = pd.ExcelWriter(fn, engine="openpyxl")
    with xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name, index=False)
    print(f"File: {fn} ({os.path.getsize(fn) / 1e6:.1f} MB)", flush=True)


def main():
    months = float(sys.argv[1]) if len(sys.argv) > 1 else 6
    from_month = sys.argv[2] if len(sys.argv) > 2 else None
    dhan_token.generate_token(notify_on_fail=False)
    today = dt.date.today()
    start = today - dt.timedelta(days=int(30.5 * months))
    if from_month:
        return send_options(start, from_month)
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
    send_options(start, None)


def send_options(start, from_month):
    print("Option 1-min data (mahina mujab) ...", flush=True)
    for m, o in options1(max(start, dt.date.fromisoformat(from_month + "-01")) if from_month else start):
        fn = os.path.join(HERE, f"nifty_opt_1min_{m}.xlsx")
        write(fn, {f"options_{m}": o})
        send_telegram(fn, f"NIFTY options 1-min {m} (ATM-3..ATM+3 CE/PE) - {len(o)} rows, {o.date.min()} -> {o.date.max()}")
    print("PURU.", flush=True)


if __name__ == "__main__":
    main()
