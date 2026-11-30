#!/bin/bash
# Prints: cloudflared config path, tunnel name, how cloudflared runs, and whether port 8790 is free.
echo "== cloudflared config =="
CONF=""
ARGCONF=$(ps -axo command | grep -v grep | grep cloudflared | grep -oE -- '--config[= ][^ ]+' | head -1 | sed -E 's/--config[= ]//')
for c in "$ARGCONF" "$HOME/.cloudflared/config.yml" "$HOME/.cloudflared/config.yaml" /etc/cloudflared/config.yml /etc/cloudflared/config.yaml /usr/local/etc/cloudflared/config.yml /opt/homebrew/etc/cloudflared/config.yml; do
  if [ -n "$c" ] && [ -f "$c" ]; then CONF="$c"; break; fi
done
if [ -n "$CONF" ]; then echo "Config: $CONF"; echo "Tunnel: $(awk '/^tunnel:/{print $2}' "$CONF")"; else echo "No config file found"; fi
echo; echo "== cloudflared tunnels =="
cloudflared tunnel list 2>&1 | head -10
echo; echo "== how cloudflared runs =="
launchctl list | grep -i cloudflare || echo "(not a user launchd job)"
ls /Library/LaunchDaemons 2>/dev/null | grep -i cloudflare
ls ~/Library/LaunchAgents 2>/dev/null | grep -i cloudflare
echo; echo "== port 8790 =="
if lsof -nP -iTCP:8790 -sTCP:LISTEN >/dev/null 2>&1; then echo "8790 is TAKEN (install.sh will use the next free port)"; lsof -nP -iTCP:8790 -sTCP:LISTEN; else echo "8790 is free"; fi
