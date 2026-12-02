#!/usr/bin/env bash
# Cron job on the home server: pull, scan the VBB API, rebuild trains.ics, push if events.json changed.
# Installed by server/install.sh. Log: ~/.local/state/trainsdisruption/scan.log
set -euo pipefail
REPO="${REPO:-$HOME/trainsdisruption}"
export CALENDAR_URL_FILE="${CALENDAR_URL_FILE:-$HOME/.config/trainsdisruption/calendar_url}"
export SHIFTS_FILE="${SHIFTS_FILE:-$HOME/.config/trainsdisruption/shifts.txt}"
cd "$REPO"

git fetch -q origin main
git reset -q --hard origin/main          # the server never keeps local edits

python3 scan.py
if git diff --quiet events.json; then
  echo "$(date -Is) no changes"
  exit 0
fi
python3 build_ics.py
git add events.json trains.ics
git -c user.name="trainsdisruption server" -c user.email="noreply@users.noreply.github.com" \
  commit -q -m "Update train issues feed (home server)"
git push -q origin HEAD:main
echo "$(date -Is) pushed update"
