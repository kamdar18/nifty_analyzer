"""
Dhan login ek vaar save: pachhi token pote set / renew thay.
-------------------------------------------------------------
Rakho aa file bija files (nifty_dhan_system.py vagere) ni baju ma.

Ek vaar setup (tamara terminal ma, chat ma kai paste na karo):
    python dhan_auth.py setup

Pachhi token check/renew:
    python dhan_auth.py check

Credentials dhan_config.json ma save thay chhe (same folder). Pachhi koi
`set DHAN_CLIENT_ID=...` ni jarur nathi. Env variables hoy to e pehla vaparay.

Token 'auto' kem thay chhe (order of try):
  1. Save thayelo token chalu hoy to e j vapre.
  2. Expire thayo hoy to Dhan RenewToken API thi navo le (pachhi config ma save).
  3. Te pan na chale ane setup ma PIN + TOTP secret aapya hoy to PIN+TOTP thi navo token banave.
  4. Nahito tamne kahe ke Dhan portal par thi navo token lo.

SURAKSHA:
  * dhan_config.json ma token (ane optional PIN/TOTP secret) plain text ma hoy chhe.
    Aa file koi ne na moklo, OneDrive/GitHub ma na mukho.
  * PIN + TOTP secret save karvu ek soviday chhe, pan e save karo to e file jene male
    e tamara Dhan account ma login kari shake. Na rakhvu hoy to setup ma khali (Enter) chhodo.
  * Mara code ma order place karvano code nathi.
"""
import json
import os
import stat
import sys
from getpass import getpass

CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dhan_config.json")


# ---------------- config ----------------
def load_config():
    if not os.path.exists(CONFIG):
        return {}
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    try:
        os.chmod(CONFIG, stat.S_IRUSR | stat.S_IWUSR)       # Windows par ghani vaar asar nathi
    except Exception:
        pass


# ---------------- token helpers ----------------
def _extract_token(resp):
    """Dhan response ma thi token kadho (key nu naam alag hoy shake)."""
    if isinstance(resp, str):
        return resp
    if not isinstance(resp, dict):
        return None
    for k in ("accessToken", "access_token", "token"):
        if resp.get(k):
            return resp[k]
    data = resp.get("data")
    return _extract_token(data) if data else None


def _valid(login, token):
    try:
        r = login.user_profile(token)
    except Exception:
        return False
    if not isinstance(r, dict):
        return False
    bad = ("errorCode", "errorType", "errorMessage")
    return not any(k in r for k in bad) and r.get("status") != "failure"


def totp_now(secret):
    try:
        import pyotp
    except ImportError:
        raise RuntimeError("TOTP mate: pip install pyotp")
    return pyotp.TOTP(secret.replace(" ", "")).now()


def ensure_token(verbose=True):
    """(client_id, access_token) pacho ape. Jarur hoy to renew / navo banave."""
    from dhanhq import DhanLogin

    cfg = load_config()
    cid = os.environ.get("DHAN_CLIENT_ID") or cfg.get("client_id")
    tok = os.environ.get("DHAN_ACCESS_TOKEN") or cfg.get("access_token")
    if not cid:
        raise RuntimeError("Client ID nathi. Pehla chalavo:  python dhan_auth.py setup")
    login = DhanLogin(cid)

    if tok and _valid(login, tok):
        return cid, tok

    # 2) renew
    if tok:
        try:
            new = _extract_token(login.renew_token(tok))
            if new and _valid(login, new):
                cfg.update(client_id=cid, access_token=new)
                save_config(cfg)
                if verbose:
                    print("[auth] Token renew thayo.")
                return cid, new
        except Exception as e:
            if verbose:
                print("[auth] Renew na thayu:", str(e)[:120])

    # 3) PIN + TOTP
    if cfg.get("pin") and cfg.get("totp_secret"):
        try:
            new = _extract_token(login.generate_token(cfg["pin"], totp_now(cfg["totp_secret"])))
            if new and _valid(login, new):
                cfg.update(client_id=cid, access_token=new)
                save_config(cfg)
                if verbose:
                    print("[auth] PIN+TOTP thi navo token banyo.")
                return cid, new
        except Exception as e:
            if verbose:
                print("[auth] PIN+TOTP na chalyu:", str(e)[:120])

    raise RuntimeError(
        "Token expire thayo chhe ane auto-renew na thayu. Dhan portal (web.dhan.co -> API) par thi navo "
        "token lo ane chalavo:  python dhan_auth.py setup")


# ---------------- CLI ----------------
def setup():
    cfg = load_config()
    print("Aa badhu tamara computer ma j save thase (dhan_config.json). Chat ma kai paste na karo.\n")
    cid = input(f"Dhan Client ID [{cfg.get('client_id', '')}]: ").strip() or cfg.get("client_id", "")
    tok = getpass("Access Token (type karta dekhase nahi; Enter = juno rakho): ").strip() or cfg.get("access_token", "")
    print("\nOptional: full auto (roj navo token) mate Dhan PIN + TOTP secret. Na joiye to Enter dabavo.")
    pin = getpass("Dhan PIN (optional): ").strip() or cfg.get("pin", "")
    sec = getpass("TOTP secret (optional): ").strip() or cfg.get("totp_secret", "")
    cfg = {"client_id": cid, "access_token": tok}
    if pin and sec:
        cfg.update(pin=pin, totp_secret=sec)
    save_config(cfg)
    print("\nSave thayu:", CONFIG)
    check()


def check():
    try:
        cid, tok = ensure_token()
        print(f"Token chalu chhe (Client ID {cid[:3]}***).")
    except Exception as e:
        print("Samasya:", e)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    setup() if cmd == "setup" else check()
