#!/bin/bash
# One-time setup on the Mac mini: install, start the app, start GitHub sync, add the tunnel route.
# Run: cd ~ && git clone https://github.com/dannystrange-coder/sermon-app && bash ~/sermon-app/scripts/setup.sh
set -e
APP="$HOME/sermon-app"
echo; echo "=== 1. Checking cloudflared and port ==="; bash "$APP/scripts/check.sh"
echo; echo "=== 2. Installing ==="; bash "$APP/scripts/install.sh"
echo; echo "=== 3. Syntax check ==="; cd "$APP" && .venv/bin/python -m py_compile app.py data.py plan.py preaching.py google_api.py access.py && echo OK
load() {  # bootout, wait until gone, bootstrap
  launchctl bootout gui/$(id -u)/$1 2>/dev/null || true
  for i in 1 2 3 4 5 6 7 8 9 10; do launchctl print gui/$(id -u)/$1 >/dev/null 2>&1 || break; sleep 1; done
  for i in 1 2 3 4 5; do launchctl bootstrap gui/$(id -u) "$2" 2>/dev/null && return 0; sleep 2; done
  launchctl bootstrap gui/$(id -u) "$2"
}
echo; echo "=== 4. Starting the app ==="
load com.danny.sermon-app "$HOME/Library/LaunchAgents/com.danny.sermon-app.plist"
PL="$HOME/Library/LaunchAgents/com.danny.sermon-app-sync.plist"
cat > "$PL" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.danny.sermon-app-sync</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$APP/scripts/sync.sh</string></array>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$APP/sync.log</string>
  <key>StandardErrorPath</key><string>$APP/sync.log</string>
</dict>
</plist>
PLIST
load com.danny.sermon-app-sync "$PL"
PORT=$(grep '^PORT=' "$APP/.env" | cut -d= -f2)
sleep 4
echo; echo "=== 5. Local test ==="
curl -sf "http://127.0.0.1:$PORT/healthz" && echo " app is running on port $PORT (GitHub sync every minute)" || { echo "App did not start. Last log lines:"; tail -20 "$APP/launchd.stderr.log"; exit 1; }
echo; echo "=== 6. Tunnel ==="; bash "$APP/scripts/tunnel.sh"
echo; echo "=== 7. Public check ==="
curl -sI https://sermon.dannystrange.com | grep -i -E "^HTTP|^location" || echo "Not reachable yet; DNS can take a few minutes."
echo; echo "All steps finished."
