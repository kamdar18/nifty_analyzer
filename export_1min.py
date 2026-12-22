"""1-MIN NIFTY data -> EK J ZIP file (badha mahina), Telegram par.

ZIP ni andar (Excel ma sidha khule):
  nifty_1min.csv        : NIFTY 1-min candles, chhella N mahina
  options_CE_1min.csv   : badha mahina, ATM-3..ATM+3 CALL na 1-min bhav, OI, volume, IV, spot
  options_PE_1min.csv   : badha mahina, ATM-3..ATM+3 PUT  na 1-min bhav ...
  chain_aaj.csv, saar.csv : aaj ni puri option chain + PCR / max OI
Kem ZIP? 6 mahina no 1-min option data ~10 lakh row ane Excel(xlsx) ma ~75 MB thaay -
Telegram bot 50 MB thi moti file nathi mokli shakto, ane Excel ni ek sheet ma 10.48 lakh row ni limit chhe.
CE ane PE alag CSV etle dar ek Excel ma puri khule. ZIP ~20-25 MB.

Chalavo: venv/bin/python export_1min.py      (6 mahina)   |   venv/bin/python export_1min.py 3
"""
import datetime as dt
import glob
import io
import os
import sys
import zipfile

import pandas as pd

from export_nifty_data import HERE, OPT_DIR, bo, chain_today, dhan_token, send_telegram, summary

ORDER = {f"ATM{k:+d}" if k else "ATM": k for k in range(-3, 4)}
COLS = ["date", "time", "rel", "strike", "open", "high", "low", "close", "volume", "oi", "iv", "spot"]


def candles1(start, end):
    df = bo._ist(bo.fetch_intraday_range(start, end, "1"))
    df = df[(df.ts.dt.time >= dt.time(9, 15)) & (df.ts.dt.time < dt.time(15, 30))]
    return pd.DataFrame({"date": df.ts.dt.date, "time": df.ts.dt.strftime("%H:%M"), "open": df.open.round(2),
                         "high": df.high.round(2), "low": df.low.round(2), "close": df.close.round(2)}).reset_index(drop=True)


def day_files(start):
    out = []
    for fn in sorted(glob.glob(os.path.join(OPT_DIR, "*.pkl"))):
        d = dt.date.fromisoformat(os.path.basename(fn)[:10])
        if d >= start:
            out.append((d, fn))
    return out


def option_csv_into_zip(z, files, opt):
    """Ek divas ek vaar - aakho data memory ma nahi (server 1GB RAM). Return rows."""
    n = 0
    with z.open(f"options_{opt.upper()}_1min.csv", "w") as raw:
        f = io.TextIOWrapper(raw, encoding="utf-8", newline="")
        first = True
        for d, fn in files:
            df = pd.read_pickle(fn)
            if df.empty:
                continue
            o = df[df.opt == opt].copy()
            o = o[o.ts.dt.date == d]                 # file ma bija divas na row hoy to kaadho
            if o.empty:
                continue
            o["date"], o["time"] = o.ts.dt.date, o.ts.dt.strftime("%H:%M")
            o["_r"] = o.rel.map(ORDER)
            o = o.sort_values(["ts", "_r"])
            for c in ("open", "high", "low", "close", "iv", "spot"):
                if c in o:
                    o[c] = o[c].round(2)
            o = o[[c for c in COLS if c in o]]
            o.to_csv(f, index=False, header=first)
            first = False
            n += len(o)
        f.flush()
        f.detach()
    return n


def main():
    months = float(sys.argv[1]) if len(sys.argv) > 1 else 6
    dhan_token.generate_token(notify_on_fail=False)
    today = dt.date.today()
    start = today - dt.timedelta(days=int(30.5 * months))
    fn = os.path.join(HERE, f"nifty_1min_all_{today}.zip")
    with zipfile.ZipFile(fn, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        print(f"NIFTY 1-min candles {start} -> {today} ...", flush=True)
        cd = candles1(start, today)
        z.writestr("nifty_1min.csv", cd.to_csv(index=False))
        print(f"  {len(cd)} candles", flush=True)
        files = day_files(start)
        print(f"Option 1-min data: {len(files)} divas ({files[0][0] if files else '-'} -> {files[-1][0] if files else '-'}) ...",
              flush=True)
        n_ce = option_csv_into_zip(z, files, "ce")
        print(f"  CE: {n_ce} rows", flush=True)
        n_pe = option_csv_into_zip(z, files, "pe")
        print(f"  PE: {n_pe} rows", flush=True)
        try:
            ch, exp, spot = chain_today()
            z.writestr("chain_aaj.csv", ch.to_csv(index=False))
            z.writestr("saar.csv", summary(ch, exp, spot).to_csv(index=False))
            print(f"  Aaj ni option chain: {len(ch)} strike", flush=True)
        except Exception as e:
            print(f"  Aaj ni option chain na mali: {e}", flush=True)
    mb = os.path.getsize(fn) / 1e6
    print(f"File: {fn} ({mb:.1f} MB)", flush=True)
    if mb > 49:
        print("File 50 MB thi moti - Telegram bot nahi mokli shake. Ochha mahina aapo: export_1min.py 3")
    else:
        last = files[-1][0] if files else "-"
        send_telegram(fn, f"NIFTY 1-min BADHA mahina ({start} -> {today}): candles {len(cd)}, CE {n_ce}, PE {n_pe} rows "
                          f"(option data {last} sudhi). ZIP kholo - CSV Excel ma khule.")
    print("PURU.", flush=True)


if __name__ == "__main__":
    main()
