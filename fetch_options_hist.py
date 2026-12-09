"""
Dhan "rollingoption" API thi JUNA (expired) NIFTY option na SACHA 1-min bhav download kare.
Dar trading divas: ATM-3 .. ATM+3 strike, CALL + PUT, weekly expiry (14 API call / divas).
Data opt_hist/YYYY-MM-DD.pkl ma save thay chhe. Adhvachche atke to fari chalavo - je divas
pehlethi save chhe e skip thashe.

Server par (background ma, aashre 30-45 minute 2 varsh mate):
  nohup venv/bin/python fetch_options_hist.py 2 > fetch_opt.log 2>&1 &
Bija index:  nohup venv/bin/python fetch_options_hist.py 2 SENSEX > fetch_sensex.log 2>&1 &
             nohup venv/bin/python fetch_options_hist.py 2 BANKNIFTY > fetch_bn.log 2>&1 &
  tail -f fetch_opt.log
"""
import datetime as dt
import os
import sys
import time

import pandas as pd
import requests

from notify import load_env
load_env()
import dhan_token
dhan_token.generate_token(notify_on_fail=False)
import nifty_analyzer as v1
import backtest_options as bo
from indices import INDEX, make_finder

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = (sys.argv[2] if len(sys.argv) > 2 else "NIFTY").upper()
IX = INDEX[NAME]
OUT = os.path.join(HERE, IX["dir"])
os.makedirs(OUT, exist_ok=True)
RELS = ["ATM-3", "ATM-2", "ATM-1", "ATM", "ATM+1", "ATM+2", "ATM+3"]
FIELDS = ["open", "high", "low", "close", "iv", "volume", "oi", "spot", "strike"]


def call(body):
    for attempt in range(6):
        try:
            r = requests.post(f"{v1.DHAN_BASE}/charts/rollingoption", headers=v1._headers(),
                              json=body, timeout=40)
        except requests.RequestException:
            time.sleep(3 + attempt * 3)
            continue
        if r.status_code == 429:
            time.sleep(2 + attempt * 3)
            continue
        if r.status_code in (401, 403):
            dhan_token.generate_token(notify_on_fail=False)
            time.sleep(2)
            continue
        if r.status_code >= 500:
            time.sleep(3 + attempt * 3)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"API fail: {r.status_code} {r.text[:200]}")


def fetch_day(d, expiry_code):
    rows = []
    for opt, typ in (("ce", "CALL"), ("pe", "PUT")):
        for rel in RELS:
            body = {"exchangeSegment": IX["seg"], "interval": "1", "securityId": IX["sid"],
                    "instrument": "OPTIDX", "expiryFlag": IX["flag"], "expiryCode": expiry_code,
                    "strike": rel, "drvOptionType": typ, "requiredData": FIELDS,
                    "fromDate": d.isoformat(), "toDate": (d + dt.timedelta(days=1)).isoformat()}
            js = call(body)
            data = (js.get("data") or {}).get(opt) or {}
            ts = data.get("timestamp") or []
            if ts:
                df = pd.DataFrame({k: data.get(k) for k in FIELDS if data.get(k) is not None})
                df["ts"] = pd.to_datetime(ts, unit="s") + pd.Timedelta(hours=5, minutes=30)
                df["opt"], df["rel"] = opt, rel
                rows.append(df)
            time.sleep(0.25)   # 5 request / second limit
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def main():
    years = float(sys.argv[1]) if len(sys.argv) > 1 else 2
    today = dt.date.today()
    start = today - dt.timedelta(days=int(365 * years))
    daily = bo._ist(bo._hist(str(IX["sid"]), start - dt.timedelta(days=10), today))
    days = sorted(d for d in set(daily["date"]) if d >= start and d < today)
    find_exp = make_finder(NAME, days + [today + dt.timedelta(days=k) for k in range(1, 40)])
    print(f"{NAME}: {len(days)} trading divas, {start} -> {today}  -> {IX['dir']}/", flush=True)
    t0 = time.time()
    for n, d in enumerate(days, 1):
        fn = os.path.join(OUT, f"{d}.pkl")
        if os.path.exists(fn):
            continue
        near = find_exp(d, 0)
        code = 2 if near == d else 1          # expiry na divase bot aagli expiry le chhe
        try:
            df = fetch_day(d, code)
        except Exception as e:
            print(f"{d}: ERROR {e}", flush=True)
            continue
        df["expiry_code"] = code
        df.to_pickle(fn)
        el = time.time() - t0
        print(f"[{n}/{len(days)}] {d} code={code} rows={len(df)}  ({el / 60:.1f} min)", flush=True)
    print("PURU.", flush=True)


if __name__ == "__main__":
    main()
