#!/bin/bash
# Put a setting in ~/sermon-app/.env and restart the app.
# Run: bash ~/sermon-app/scripts/set_env.sh NAME VALUE
set -e
APP="$HOME/sermon-app"; cd "$APP"
[ -n "$2" ] || { echo "Usage: set_env.sh NAME VALUE"; exit 1; }
sed -i '' "/^$1=/d" .env
printf '%s=%s\n' "$1" "$2" >> .env
chmod 600 .env
launchctl kickstart -k gui/$(id -u)/com.danny.sermon-app
echo "Saved $1. The app restarted."
