#!/bin/bash
# Puts the Google OAuth client ID and secret into .env and restarts the app.
# Run: bash ~/sermon-app/scripts/set_google.sh CLIENT_ID CLIENT_SECRET
set -e
APP="$HOME/sermon-app"; cd "$APP"
[ -n "$2" ] || { echo "Usage: set_google.sh CLIENT_ID CLIENT_SECRET"; exit 1; }
sed -i '' '/^GOOGLE_CLIENT_ID=/d;/^GOOGLE_CLIENT_SECRET=/d' .env
printf 'GOOGLE_CLIENT_ID=%s\nGOOGLE_CLIENT_SECRET=%s\n' "$1" "$2" >> .env
chmod 600 .env
launchctl kickstart -k gui/$(id -u)/com.danny.sermon-app
echo "Saved. Open https://sermon.dannystrange.com and tap Sign in."
