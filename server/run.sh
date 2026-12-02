#!/usr/bin/env bash
# Cron job on the home server. No argument (05:13, 17:13): pull, scan all shifts, rebuild trains.ics, push if changed.
# Installed by server/install.sh. Log: ~/.local/state/trainsdisruption/scan.log
set -euo pipefail
REPO="${REPO:-$HOME/trainsdisruption}"
export CALENDAR_URL_FILE="${CALENDAR_URL_FILE:-$HOME/.config/trainsdisruption/calendar_url}"
export SHIFTS_FILE="${SHIFTS_FILE:-$HOME/.config/trainsdisruption/shifts.txt}"
cd "$REPO"

# "run.sh live": every 15 min, real-time check of the next trips + phone push (no git, no calendar change).
# "run.sh test": send a test push.
if [ "${1:-}" = "live" ]; then exec python3 live.py; fi
if [ "${1:-}" = "test" ]; then exec python3 live.py --test; fi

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
