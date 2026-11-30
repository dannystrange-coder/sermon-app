#!/bin/bash
# Run every minute by launchd. Pulls new changes from GitHub; the app reloads itself.
cd "$HOME/sermon-app" || exit 1
git fetch -q origin main || { echo "$(date) fetch failed"; exit 0; }
LOCAL=$(git rev-parse HEAD); REMOTE=$(git rev-parse origin/main)
[ "$LOCAL" = "$REMOTE" ] && exit 0
CHANGED=$(git diff --name-only "$LOCAL" "$REMOTE")
git reset -q --hard origin/main
echo "$(date) updated to $(git log -1 --format='%h %s')"
if echo "$CHANGED" | grep -q '^requirements.txt$'; then
  .venv/bin/pip install -q -r requirements.txt && echo "$(date) packages updated"
fi
if echo "$CHANGED" | grep -q '^scripts/install.sh$'; then
  bash scripts/install.sh >/dev/null && launchctl kickstart -k gui/$(id -u)/com.danny.sermon-app && echo "$(date) service settings updated"
fi
