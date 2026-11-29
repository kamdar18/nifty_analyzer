"""
Dhan access token AUTOMATIC banave (PIN + TOTP thi) ane .env ma save kare.

Jaruri (.env ma):
  DHAN_CLIENT_ID=...
  DHAN_PIN=...             (6 digit Dhan PIN)
  DHAN_TOTP_SECRET=...     (Dhan ma TOTP setup karti vakhte malti secret key)

Haath thi chalavvu:   python dhan_token.py
paper_trade.py savare ane token expire thay tyare aa jaate vapare chhe.

Dhan docs: POST https://auth.dhan.co/app/generateAccessToken?dhanClientId=..&pin=..&totp=..
Token 24 kalak chale chhe.
"""
import os
import re
import sys
import time

import requests

import nivesh_token
from notify import HERE, load_env, telegram

ENV_PATH = os.path.join(HERE, ".env")
AUTH_URL = "https://auth.dhan.co/app/generateAccessToken"


def can_auto():
    if nivesh_token.configured():
        return True
    return bool(os.environ.get("DHAN_PIN") and os.environ.get("DHAN_TOTP_SECRET")
                and os.environ.get("DHAN_CLIENT_ID"))


def _totp_now():
    import pyotp
    secret = os.environ["DHAN_TOTP_SECRET"].replace(" ", "").upper()
    totp = pyotp.TOTP(secret)
    # code badlavani chhelli 5 second ma hoy to navo code aave tyare sudhi rah jovi
    if 30 - (int(time.time()) % 30) < 5:
        time.sleep(6)
    return totp.now()


def _save_to_env(token):
    lines = []
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    found = False
    for i, ln in enumerate(lines):
        if re.match(r"\s*DHAN_ACCESS_TOKEN\s*=", ln):
            lines[i] = f"DHAN_ACCESS_TOKEN={token}"
            found = True
    if not found:
        lines.append(f"DHAN_ACCESS_TOKEN={token}")
    tmp = ENV_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, ENV_PATH)


def generate_token(notify_on_fail=True):
    """Taazu token laave: Nivesh configured hoy to ena DB mathi, nahi to PIN+TOTP thi navu banave."""
    if not can_auto():
        return None
    if nivesh_token.configured():
        try:
            cid, token, _ = nivesh_token.read_token()
            os.environ["DHAN_CLIENT_ID"], os.environ["DHAN_ACCESS_TOKEN"] = cid, token
            return token
        except Exception as e:
            msg = f"Nivesh mathi Dhan token na malyu: {e}"
            print(msg)
            if notify_on_fail:
                telegram("NIFTY bot: " + msg + "\nNivesh app ma Dhan connect chhe e check karo.")
            return None
    try:
        params = {"dhanClientId": os.environ["DHAN_CLIENT_ID"],
                  "pin": os.environ["DHAN_PIN"],
                  "totp": _totp_now()}
        r = requests.post(AUTH_URL, params=params, timeout=30)
        js = r.json() if r.content else {}
        data = js.get("data", js) if isinstance(js, dict) else {}
        token = data.get("accessToken") if isinstance(data, dict) else None
        if not token:
            raise RuntimeError(f"HTTP {r.status_code}: {str(js)[:300]}")
        os.environ["DHAN_ACCESS_TOKEN"] = token
        _save_to_env(token)
        return token
    except Exception as e:
        msg = f"Dhan token auto-generate FAIL: {e}"
        print(msg)
        if notify_on_fail:
            telegram("NIFTY bot: " + msg + "\nHaath thi token muko: nifty-token NAVU_TOKEN")
        return None


if __name__ == "__main__":
    load_env()
    if not can_auto():
        sys.exit(".env ma NIVESH_ENV + NIVESH_DB (ke DHAN_PIN + DHAN_TOTP_SECRET) bharo.")
    tok = generate_token()
    if not tok:
        sys.exit(1)
    print(f"Token malyu ({len(tok)} akshar) - " + ("Nivesh DB mathi." if nivesh_token.configured() else "PIN+TOTP thi banavyu."))
    # check: token kaam kare chhe?
    import nifty_analyzer as v1
    df = v1.fetch_daily(10)
    print("Dhan data check OK, chhello close:", round(float(df.close.iloc[-1]), 2))
