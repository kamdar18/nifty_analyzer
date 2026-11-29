"""
Telegram alert + .env loader.

.env file (aa j folder ma) ma:
  DHAN_CLIENT_ID=...
  DHAN_ACCESS_TOKEN=...
  TELEGRAM_BOT_TOKEN=...     (optional)
  TELEGRAM_CHAT_ID=...       (optional)
Telegram set na hoy to alert chupchap skip thay chhe.
"""
import os
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))


def load_env(path=os.path.join(HERE, ".env")):
    """.env file vanchi ne environment ma muke (pehlethi set hoy e na badle)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_last_sent = {}


def telegram(msg, key=None, every_sec=0):
    """Telegram par message. key+every_sec thi ek j prakar no message vaaramvaar na jaay."""
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        return
    if key and every_sec and time.time() - _last_sent.get(key, 0) < every_sec:
        return
    try:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": chat, "text": msg}, timeout=10)
        if key:
            _last_sent[key] = time.time()
    except Exception:
        pass   # alert na jaay to trading na atke


if __name__ == "__main__":
    load_env()
    telegram("NIFTY paper bot: Telegram test message - setup barabar chhe.")
    print("Test message mokalyo (Telegram set hoy to phone par aavshe).")
