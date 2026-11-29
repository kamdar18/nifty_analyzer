#!/usr/bin/env bash
# Navu Dhan token server par muko:   nifty-token NAVU_TOKEN
set -euo pipefail
TOKEN="${1:?Usage: nifty-token NAVU_ACCESS_TOKEN}"
ENV=/opt/nifty_analyzer/.env
sed -i "s|^DHAN_ACCESS_TOKEN=.*|DHAN_ACCESS_TOKEN=${TOKEN}|" "$ENV"
echo "Token update thayu."
# market chalu hoy ane bot token na kaarane band thayo hoy to fari chalu karo
NOW=$(TZ=Asia/Kolkata date +%H%M); DOW=$(TZ=Asia/Kolkata date +%u)
if [ "$DOW" -le 5 ] && [ "$NOW" -ge 0900 ] && [ "$NOW" -lt 1530 ]; then
  systemctl restart nifty-paper.service && echo "Bot fari chalu karyo."
fi
