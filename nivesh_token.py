"""
Nivesh (trade-pilot) na database mathi Dhan token vaanche.

Nivesh token ne RenewToken thi jaate taazu rakhe chhe ane encrypt karine SQLite ma
save kare chhe. Aapdo bot potanu token NATHI banavto - Nivesh nu j vaapre chhe,
jethi banne vachche jhagdo na thay.

.env ma (server par):
  NIVESH_ENV=/root/trade-pilot/backend/.env
  NIVESH_DB=/root/trade-pilot/backend/data/dev.sqlite3
"""
import os
import sqlite3

from notify import load_env


def configured():
    return bool(os.environ.get("NIVESH_DB") and os.environ.get("NIVESH_ENV"))


def _encryption_key():
    key = None
    with open(os.environ["NIVESH_ENV"], encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("TOKEN_ENCRYPTION_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:  # Nivesh no default (env.ts)
        key = "0123456789abcdef" * 4
    return bytes.fromhex(key)


def _decrypt(payload, key):
    """Nivesh format: gcm:<iv hex>:<tag hex>:<data hex>  (AES-256-GCM)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    prefix, iv, tag, data = payload.split(":")
    if prefix != "gcm":
        raise ValueError("Nivesh token format olkhayu nahi")
    return AESGCM(key).decrypt(bytes.fromhex(iv), bytes.fromhex(data) + bytes.fromhex(tag), None).decode()


def read_token():
    """Return (client_id, access_token, expires_at) - Nivesh nu chalu Dhan account."""
    db = os.environ["NIVESH_DB"]
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        row = con.execute(
            "SELECT client_id, encrypted_access_token, token_expires_at FROM broker_accounts "
            "WHERE broker='DHAN' AND is_active=1 AND encrypted_access_token != '' "
            "ORDER BY updated_at DESC LIMIT 1").fetchone()
    finally:
        con.close()
    if not row:
        raise RuntimeError("Nivesh ma koi chalu Dhan account nathi (app ma Dhan connect karo).")
    client_id, enc, exp = row
    return str(client_id), _decrypt(enc, _encryption_key()), exp


if __name__ == "__main__":
    load_env()
    if not configured():
        raise SystemExit(".env ma NIVESH_ENV ane NIVESH_DB bharo.")
    cid, tok, exp = read_token()
    print(f"Nivesh token malyu: client {cid[:3]}***, {len(tok)} akshar, expiry {exp}")
    os.environ["DHAN_CLIENT_ID"], os.environ["DHAN_ACCESS_TOKEN"] = cid, tok
    import nifty_analyzer as v1
    df = v1.fetch_daily(10)
    print("Dhan data check OK, chhello close:", round(float(df.close.iloc[-1]), 2))
