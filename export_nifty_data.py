"""
NIFTY DATA EXPORT (Dhan API) -> Excel file, Telegram par mokle.

Sheets:
  nifty_5min    : NIFTY 50 index na 5-min candles, chhella N mahina (Dhan intraday API)
  options_5min  : ATM-3 .. ATM+3 CE/PE na 5-min bhav, OI, volume, IV (opt_hist/ thi - Dhan expired options data)
                  NOTE: expiry na divase aagla week ni expiry na option chhe (fetch tem karyu chhe)
  chain_aaj     : AAJ ni PURI option chain (badha strike, CE + PE: LTP, OI, OI change, volume, IV, bid/ask, delta)
  saar          : aaj no PCR, sauthi vadhu OI vaala strike, spot

Dhan option chain no JUNO data nathi aapatu - aetle "chain_aaj" fakt aaj nu chhe.

Pehla (navi option divaso mate, juna skip thashe):  venv/bin/python fetch_options_hist.py 1
Chalavo:                                            venv/bin/python export_nifty_data.py        (6 mahina)
                                                    venv/bin/python export_nifty_data.py 3      (3 mahina)
Excel mate ek vaar:                                 venv/bin/pip install openpyxl
"""
import datetime as dt
import glob
import os
import sys
import zipfile

import pandas as pd
import requests

from notify import load_env
load_env()
import dhan_token
import nifty_analyzer as v1
import backtest_options as bo

HERE = os.path.dirname(os.path.abspath(__file__))
OPT_DIR = os.path.join(HERE, "opt_hist")


def candles(start, end):
    df = bo._ist(bo.fetch_intraday_range(start, end, "5"))
    df = df[(df.ts.dt.time >= dt.time(9, 15)) & (df.ts.dt.time < dt.time(15, 30))]
    out = pd.DataFrame({"date": df.ts.dt.date, "time": df.ts.dt.strftime("%H:%M"),
                        "open": df.open.round(2), "high": df.high.round(2),
                        "low": df.low.round(2), "close": df.close.round(2)})
    return out.reset_index(drop=True)


def options(start):
    parts = []
    for fn in sorted(glob.glob(os.path.join(OPT_DIR, "*.pkl"))):
        d = dt.date.fromisoformat(os.path.basename(fn)[:10])
        if d < start:
            continue
        df = pd.read_pickle(fn)
        if df.empty:
            continue
        for (opt, rel), g in df.groupby(["opt", "rel"]):
            g = g.set_index("ts").sort_index()
            agg = {"strike": "last", "open": "first", "high": "max", "low": "min", "close": "last"}
            for c, how in (("volume", "sum"), ("oi", "last"), ("iv", "last"), ("spot", "last")):
                if c in g:
                    agg[c] = how
            r = g.resample("5min", origin="start_day", offset="15min").agg(agg).dropna(subset=["close"])
            r.insert(0, "rel", rel)
            r.insert(0, "opt", opt.upper())
            parts.append(r)
    if not parts:
        return pd.DataFrame()
    o = pd.concat(parts).reset_index()
    o.insert(0, "time", o.ts.dt.strftime("%H:%M"))
    o.insert(0, "date", o.ts.dt.date)
    o = o.drop(columns="ts")
    order = {f"ATM{k:+d}" if k else "ATM": k for k in range(-3, 4)}
    o["_r"] = o.rel.map(order)
    o = o.sort_values(["date", "time", "opt", "_r"]).drop(columns="_r")
    for c in ("open", "high", "low", "close", "iv", "spot"):
        if c in o:
            o[c] = o[c].round(2)
    return o.reset_index(drop=True)


def post(path, body):
    r = requests.post(f"{v1.DHAN_BASE}{path}", headers=v1._headers(), json=body, timeout=30)
    r.raise_for_status()
    return r.json()


def chain_today():
    exps = sorted(post("/optionchain/expirylist", {"UnderlyingScrip": 13, "UnderlyingSeg": "IDX_I"})["data"])
    today = dt.date.today().isoformat()
    exp = next(e for e in exps if e >= today)
    import time
    time.sleep(3.2)
    data = post("/optionchain", {"UnderlyingScrip": 13, "UnderlyingSeg": "IDX_I", "Expiry": exp})["data"]
    rows = []
    for k, v in data.get("oc", {}).items():
        row = {"strike": float(k)}
        for side in ("ce", "pe"):
            o = v.get(side) or {}
            g = o.get("greeks") or {}
            row.update({f"{side}_ltp": o.get("last_price"), f"{side}_oi": o.get("oi"),
                        f"{side}_oi_change": (o.get("oi") or 0) - (o.get("previous_oi") or 0),
                        f"{side}_volume": o.get("volume"), f"{side}_iv": o.get("implied_volatility"),
                        f"{side}_bid": o.get("top_bid_price"), f"{side}_ask": o.get("top_ask_price"),
                        f"{side}_delta": g.get("delta")})
        rows.append(row)
    ch = pd.DataFrame(rows).sort_values("strike").reset_index(drop=True)
    return ch, exp, float(data.get("last_price") or 0)


def summary(ch, exp, spot):
    ce_oi, pe_oi = ch.ce_oi.fillna(0).sum(), ch.pe_oi.fillna(0).sum()
    atm = ch.iloc[(ch.strike - spot).abs().argsort()[:1]]
    return pd.DataFrame([
        ("Samay", dt.datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Expiry", exp),
        ("NIFTY spot", round(spot, 2)),
        ("ATM strike", float(atm.strike.iloc[0])),
        ("PCR (PE OI / CE OI)", round(pe_oi / ce_oi, 2) if ce_oi else None),
        ("Sauthi vadhu CE OI strike (resistance)", float(ch.loc[ch.ce_oi.fillna(0).idxmax(), "strike"])),
        ("Sauthi vadhu PE OI strike (support)", float(ch.loc[ch.pe_oi.fillna(0).idxmax(), "strike"])),
        ("Kul CE OI", int(ce_oi)), ("Kul PE OI", int(pe_oi)),
    ], columns=["vigat", "kimmat"])


def send_telegram(fn, caption):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("Telegram set nathi - file server par j chhe.")
        return
    with open(fn, "rb") as f:
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendDocument",
                          data={"chat_id": chat, "caption": caption}, files={"document": f}, timeout=300)
    print("Telegram:", "mokli" if r.ok else f"error {r.status_code} {r.text[:200]}")


def main():
    months = float(sys.argv[1]) if len(sys.argv) > 1 else 6
    dhan_token.generate_token(notify_on_fail=False)
    today = dt.date.today()
    start = today - dt.timedelta(days=int(30.5 * months))
    print(f"NIFTY 5-min candles {start} -> {today} ...", flush=True)
    cd = candles(start, today)
    print(f"  {len(cd)} candles", flush=True)
    print("Option data (opt_hist) ...", flush=True)
    op = options(start)
    last_opt = op.date.max() if not op.empty else None
    print(f"  {len(op)} rows, chhello divas {last_opt}", flush=True)
    sheets = {"nifty_5min": cd, "options_5min": op}
    try:
        ch, exp, spot = chain_today()
        sheets["chain_aaj"] = ch
        sheets["saar"] = summary(ch, exp, spot)
        print(f"  Aaj ni option chain: {len(ch)} strike, expiry {exp}", flush=True)
    except Exception as e:
        print(f"  Aaj ni option chain na mali: {e}", flush=True)
    base = os.path.join(HERE, f"nifty_data_{today}")
    try:
        import openpyxl  # noqa: F401
        fn = base + ".xlsx"
        with pd.ExcelWriter(fn, engine="openpyxl") as xw:
            for name, df in sheets.items():
                df.to_excel(xw, sheet_name=name, index=False)
                xw.sheets[name].freeze_panes = "A2"
    except ImportError:
        fn = base + "_csv.zip"
        with zipfile.ZipFile(fn, "w", zipfile.ZIP_DEFLATED) as z:
            for name, df in sheets.items():
                z.writestr(f"{name}.csv", df.to_csv(index=False))
        print("openpyxl nathi -> CSV zip banavyu (Excel mate: venv/bin/pip install openpyxl)")
    mb = os.path.getsize(fn) / 1e6
    print(f"File: {fn} ({mb:.1f} MB)", flush=True)
    note = f" | option data {last_opt} sudhi" if last_opt else ""
    send_telegram(fn, f"NIFTY data: 5-min candles {start} -> {today} ({len(cd)}) + options 5-min ({len(op)}){note}")


if __name__ == "__main__":
    main()
