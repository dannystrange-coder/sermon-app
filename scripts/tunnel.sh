#!/bin/bash
# Adds the ingress rule (with backup), routes DNS, validates, restarts cloudflared.
set -e
APP="$HOME/sermon-app"
PORT=$(grep '^PORT=' "$APP/.env" | cut -d= -f2)
ARGCONF=$(ps -axo command | grep -v grep | grep cloudflared | grep -oE -- '--config[= ][^ ]+' | head -1 | sed -E 's/--config[= ]//')
CONF=""
for c in "$ARGCONF" "$HOME/.cloudflared/config.yml" "$HOME/.cloudflared/config.yaml" /etc/cloudflared/config.yml /etc/cloudflared/config.yaml /usr/local/etc/cloudflared/config.yml /opt/homebrew/etc/cloudflared/config.yml; do
  if [ -n "$c" ] && [ -f "$c" ]; then CONF="$c"; break; fi
done
[ -z "$CONF" ] && { echo "No cloudflared config found. Send me the output of step 1."; exit 1; }
TUNNEL=$(awk '/^tunnel:/{print $2}' "$CONF")
echo "Config: $CONF  Tunnel: $TUNNEL  Port: $PORT"
SUDO=""; [ -w "$CONF" ] || SUDO="sudo"
$SUDO /usr/bin/python3 "$APP/scripts/add_ingress.py" "$CONF" "$PORT"
cloudflared tunnel --config "$CONF" ingress validate
cloudflared tunnel --config "$CONF" ingress rule https://sermon.dannystrange.com
cloudflared tunnel route dns "$TUNNEL" sermon.dannystrange.com || echo "(DNS record may already exist; continuing)"
echo "Restarting cloudflared..."
if launchctl list | grep -q com.cloudflare.cloudflared; then
  launchctl kickstart -k gui/$(id -u)/com.cloudflare.cloudflared
elif [ -f /Library/LaunchDaemons/com.cloudflare.cloudflared.plist ]; then
  sudo launchctl kickstart -k system/com.cloudflare.cloudflared
elif launchctl list | grep -q homebrew.mxcl.cloudflared; then
  brew services restart cloudflared
elif [ -f /Library/LaunchDaemons/homebrew.mxcl.cloudflared.plist ]; then
  sudo brew services restart cloudflared
else
  echo "Could not tell how cloudflared runs. Send me the output of step 1."; exit 1
fi
sleep 5; echo "cloudflared restarted."
