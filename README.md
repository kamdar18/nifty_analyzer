# NIFTY Option Analyser + Paper Trading Bot (Dhan API)

> Education / research mate. Financial advice nathi. Bot koi REAL order nathi mukto.

## Files

| File | Kaam |
|---|---|
| `nifty_analyzer.py` | Indicators (EMA, RSI, MACD, Supertrend, ATR) + score |
| `nifty_analyzer_v2.py` | EMA200 trend filter |
| `nifty_options.py` | Haal nu option suggestion (strike, buy, SL, target) |
| `backtest_options.py` | 2 varsh no option backtest, ghana setups |
| `check_options_week.py` | Paachhla divaso na trades check |
| `paper_trade.py` | **Live paper trading (Setup E)** - automatic |
| `notify.py` | Telegram alert + `.env` loader |
| `deploy/` | DigitalOcean server setup |

Setup E (2 varsh backtest, 1-min check): 722 trades, PF 1.16, +Rs.1.33 lakh / 1 lot, max DD Rs.46k.

---

## 1. GitHub par muko (Windows, ek vaar)

1. github.com par **New repository** -> naam `nifty_analyzer` -> **Private** -> README vagar -> Create.
2. `C:\nifty_analyzer` ma cmd:

```
git init
git add .
git commit -m "NIFTY option analyser + paper trading bot"
git branch -M main
git remote add origin https://github.com/USERNAME/nifty_analyzer.git
git push -u origin main
```

`.gitignore` ne kaarane `.env` (token), cache ane CSV files GitHub par **nathi** jati.
Push karti vakhte password puchhe to GitHub **Personal Access Token** aapo
(GitHub -> Settings -> Developer settings -> Personal access tokens).

Pachhi code badlo tyare:
```
git add .
git commit -m "su badlyu te"
git push
```

## 2. Telegram bot (5 minute)

1. Telegram ma **@BotFather** -> `/newbot` -> naam aapo -> **bot token** male.
2. Tamara navo bot kholi ne `/start` mokalo.
3. Browser ma kholo: `https://api.telegram.org/bot<BOT_TOKEN>/getUpdates`
   -> `"chat":{"id":123456789` -> aa **chat id** chhe.

## 3. DigitalOcean server

1. DigitalOcean -> **Create -> Droplets** -> Region **Bangalore (BLR1)** -> **Ubuntu 24.04** ->
   Basic, sauthi nano plan ($4-6/mahina puratu) -> SSH key ke password -> Create.
2. Windows cmd thi login: `ssh root@SERVER_IP`
3. Server par:

```
curl -fsSL https://raw.githubusercontent.com/USERNAME/nifty_analyzer/main/deploy/setup_server.sh -o setup.sh
bash setup.sh https://github.com/USERNAME/nifty_analyzer.git
```
(Private repo hoy to `curl` kaam nahi kare - tyare pehla `apt install -y git && git clone https://github.com/USERNAME/nifty_analyzer.git /opt/nifty_analyzer` ane pachhi `bash /opt/nifty_analyzer/deploy/setup_server.sh https://github.com/USERNAME/nifty_analyzer.git`. Username + GitHub token puchhshe.)

4. Values bharo:
```
nano /opt/nifty_analyzer/.env
```
(Ctrl+O, Enter = save, Ctrl+X = bahar)

5. Telegram test:
```
sudo -u nifty /opt/nifty_analyzer/venv/bin/python /opt/nifty_analyzer/notify.py
```

Have bot **Mon-Fri 9:10 IST** e jaate chalu thashe, 3:31 e band. Laptop chalu rakhvani jarur nathi.

## 4. Roj nu kaam

**Dhan token - Nivesh mathi (aa server par):** Nivesh (trade-pilot) token ne RenewToken thi
jaate taazu rakhe chhe. Bot e j token Nivesh na DB mathi vaanche chhe - potanu token nathi banavto.
`.env` ma:
```
NIVESH_ENV=/root/trade-pilot/backend/.env
NIVESH_DB=/root/trade-pilot/backend/data/dev.sqlite3
```
Test: `/opt/nifty_analyzer/venv/bin/python /opt/nifty_analyzer/nivesh_token.py`
(Nivesh na hoy tyare bijo rasto: `DHAN_PIN` + `DHAN_TOTP_SECRET` - pan Nivesh sathe banne ek sathe NA vaparo.)

**Dhan token - AUTOMATIC (bhalaman):** `.env` ma `DHAN_PIN` ane `DHAN_TOTP_SECRET` bharo.
Pachhi bot roj 9:10 e ane token expire thay tyare jaate navu token banave chhe.
TOTP setup: web.dhan.co -> My Profile -> Access DhanHQ APIs -> Setup TOTP -> Add TOTP.
QR code sathe je **secret key** dekhay e `DHAN_TOTP_SECRET` chhe (QR Google Authenticator ma pan scan karo).
Test: `sudo -u nifty /opt/nifty_analyzer/venv/bin/python /opt/nifty_analyzer/dhan_token.py`

**Haath thi token** (auto kaam na kare to, Telegram par message aavshe):
```
ssh root@SERVER_IP
nifty-token NAVU_TOKEN
```

**Server par upyogi command:**
```
systemctl list-timers nifty-paper.timer          # aagal kyare chalshe
systemctl status nifty-paper.service             # haal chalu chhe?
tail -f /opt/nifty_analyzer/paper_log.txt        # live log (Ctrl+C bahar)
cat /opt/nifty_analyzer/paper_trades.csv         # badha trades
systemctl start nifty-paper.service              # haath thi chalu
systemctl stop nifty-paper.service               # band
```

**GitHub par navo code push karya pachhi:**
```
bash /opt/nifty_analyzer/deploy/update_code.sh
```

## Windows par chalavvu hoy to

`.env.example` ni copy `.env` banavo (ke `setx DHAN_CLIENT_ID ...`), pachhi `run_paper.bat`.
Server ane laptop banne par ek sathe na chalavo - Telegram ma double message aavshe.
