#!/bin/bash
# Creates the venv, installs packages, writes .env and the launchd plist. Does not start the service.
set -e
APP="$HOME/sermon-app"; cd "$APP"
PY=$(ls /opt/homebrew/bin/python3.* 2>/dev/null | grep -E 'python3\.[0-9]+$' | sort -t. -k2 -n -r | head -1)
[ -z "$PY" ] && PY=/usr/bin/python3
echo "Python: $PY ($($PY --version))"
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "Packages installed"
[ -f .env ] || cp .env.example .env
if launchctl list | grep -q com.danny.sermon-app; then
  PORT=$(grep '^PORT=' .env | cut -d= -f2)
else
  PORT=8790
  while lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; do PORT=$((PORT+1)); done
fi
sed -i '' "s/^PORT=.*/PORT=$PORT/" .env
chmod 600 .env
mkdir -p data secrets; chmod 700 secrets
[ -f secrets/service-account.json ] && chmod 600 secrets/service-account.json
echo "Port: $PORT"
PL="$HOME/Library/LaunchAgents/com.danny.sermon-app.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PL" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.danny.sermon-app</string>
  <key>ProgramArguments</key>
  <array>
    <string>$APP/.venv/bin/python</string>
    <string>-m</string><string>uvicorn</string><string>app:app</string><string>--reload</string>
    <string>--host</string><string>127.0.0.1</string>
    <string>--port</string><string>$PORT</string>
  </array>
  <key>WorkingDirectory</key><string>$APP</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$APP/launchd.stdout.log</string>
  <key>StandardErrorPath</key><string>$APP/launchd.stderr.log</string>
</dict>
</plist>
PLIST
plutil -lint "$PL"
echo "Done."
