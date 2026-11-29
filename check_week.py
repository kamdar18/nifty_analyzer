import sys
import pandas as pd
import nifty_analyzer_v2 as v2
import nifty_analyzer as v1

# Usage: python check_week.py 2026-11-20
SIG_DATE = pd.to_datetime(sys.argv[1]).date()

df = v2.add_trend(v1.fetch_daily(days=400))
# Dhan candle time UTC ma aave chhe; IST (+5:30) ma convert karyu
df["date"] = (df["time"] + pd.Timedelta(hours=5, minutes=30)).dt.date

idx = df.index[df["date"] == SIG_DATE]
if len(idx) == 0:
    sys.exit(f"{SIG_DATE} ni candle nathi malti")
i = idx[0]

sig = v1.latest_signal(df.iloc[: i + 1])
print(f"Signal date: {SIG_DATE}  close={sig['close']}  score={sig['score']}  bias={sig['bias']}")

if sig["bias"] == "NO TRADE":
    sys.exit("Aa divas par trade signal nathi.")

# EMA200 trend filter (v2 pramane)
c, e = df.close.iloc[i], df.ema200.iloc[i]
side = 1 if sig["bias"].startswith("BUY") else -1
if (side == 1 and c <= e) or (side == -1 and c >= e):
    sys.exit("EMA200 filter pramane aa trade allowed nathi.")

entry, sl = sig["entry"], sig["stop_loss"]
t1, t2 = sig["target_1_RR2"], sig["target_2_RR3"]
print(f"Entry {entry} | SL {sl} | T1 {t1} | T2 {t2}\n")

result = "OPEN (data ma havu hit nathi thayu)"
for j in range(i + 1, len(df)):
    r = df.iloc[j]
    hi, lo, d = r["high"], r["low"], r["date"]
    print(f"{d}  H={hi:.2f}  L={lo:.2f}  C={r['close']:.2f}")
    if side == 1:
        hit_sl, hit_t1 = lo <= sl, hi >= t1
    else:
        hit_sl, hit_t1 = hi >= sl, lo <= t1
    # Ek j candle ma banne hit thay to conservative: SL pehla gano
    if hit_sl:
        result = f"STOP LOSS hit on {d}"
        break
    if hit_t1:
        result = f"TARGET 1 hit on {d}"
        break

print("\nRESULT:", result)