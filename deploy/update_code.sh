#!/usr/bin/env bash
# GitHub par navo code push karya pachhi server par:  bash /opt/nifty_analyzer/deploy/update_code.sh
set -euo pipefail
APP=/opt/nifty_analyzer
sudo -u nifty git -C "$APP" pull
"$APP/venv/bin/pip" install -r "$APP/requirements.txt" -q
cp "$APP/deploy/nifty-paper.service" "$APP/deploy/nifty-paper.timer" "$APP/deploy/nifty-sell.service" "$APP/deploy/nifty-sell.timer" /etc/systemd/system/
systemctl daemon-reload
echo "Code update thayo. Aagli vaar timer chalshe tyare navo code vaparashe."
