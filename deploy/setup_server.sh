#!/usr/bin/env bash
# DigitalOcean Ubuntu server par EK VAAR chalavo (root tarike):
#   bash setup_server.sh https://github.com/USERNAME/nifty_analyzer.git
set -euo pipefail
REPO="${1:?GitHub repo URL aapo: bash setup_server.sh https://github.com/USERNAME/nifty_analyzer.git}"
APP=/opt/nifty_analyzer

echo "== 1. Packages"
apt-get update -y
apt-get install -y git python3 python3-venv tzdata

echo "== 2. 'nifty' user"
id nifty >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin nifty

echo "== 3. Code (private repo hoy to GitHub username + token puchhshe)"
if [ -d "$APP/.git" ]; then
  git -C "$APP" pull
else
  git clone "$REPO" "$APP"
fi

echo "== 4. Python venv"
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install --upgrade pip -q
"$APP/venv/bin/pip" install -r "$APP/requirements.txt" -q

echo "== 5. .env"
if [ ! -f "$APP/.env" ]; then
  cp "$APP/.env.example" "$APP/.env"
  echo "   $APP/.env banavi - have ema Dhan + Telegram values bharo: nano $APP/.env"
fi
chown -R nifty:nifty "$APP"
chmod 600 "$APP/.env"

echo "== 6. systemd (Mon-Fri 9:10 IST auto start)"
cp "$APP/deploy/nifty-paper.service" /etc/systemd/system/
cp "$APP/deploy/nifty-paper.timer" /etc/systemd/system/
cp "$APP/deploy/update_token.sh" /usr/local/bin/nifty-token
chmod +x /usr/local/bin/nifty-token
systemctl daemon-reload
systemctl enable --now nifty-paper.timer

echo
echo "TAIYAR. Have:"
echo "  1) nano $APP/.env      (values bharo)"
echo "  2) sudo -u nifty $APP/venv/bin/python $APP/notify.py   (Telegram test)"
echo "  3) systemctl list-timers nifty-paper.timer             (aagal kyare chalshe)"
