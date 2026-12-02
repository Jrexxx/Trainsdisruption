#!/usr/bin/env bash
# One-time setup on the home server (Ubuntu). Run as your normal user, not root:
#   bash <(curl -fsSL https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/server/install.sh)
# It creates an SSH deploy key, clones the repo, stores your Outlook calendar link and adds the cron job.
# Safe to run again (to change the calendar link, delete ~/.config/trainsdisruption/calendar_url first).
set -euo pipefail
KEY="$HOME/.ssh/trainsdisruption_deploy"
REPO="$HOME/trainsdisruption"
CONF="$HOME/.config/trainsdisruption"
STATE="$HOME/.local/state/trainsdisruption"

command -v git >/dev/null && command -v python3 >/dev/null || sudo apt-get install -y git python3 tzdata

mkdir -p "$HOME/.ssh" "$CONF" "$STATE"
chmod 700 "$HOME/.ssh"
if [ ! -f "$KEY" ]; then
  ssh-keygen -t ed25519 -N "" -C "trainsdisruption home server" -f "$KEY" >/dev/null
fi
grep -q "Host github-trains" "$HOME/.ssh/config" 2>/dev/null || cat >> "$HOME/.ssh/config" <<EOF

Host github-trains
  HostName github.com
  User git
  IdentityFile $KEY
  IdentitiesOnly yes
EOF
chmod 600 "$HOME/.ssh/config"

echo
echo "=== Step 1: add this deploy key on GitHub ==="
echo "Repo Jrexxx/Trainsdisruption → Settings → Deploy keys → Add deploy key"
echo "Title: home server · tick 'Allow write access' · paste:"
echo
cat "$KEY.pub"
echo
read -rp "Press Enter once the key is added... "

# GitHub always ends "ssh -T" with exit code 1, so check its message instead of the exit code.
ssh_test() { ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -T github-trains 2>&1 || true; }
OUT="$(ssh_test)"
if ! grep -qi "successfully authenticated" <<<"$OUT"; then
  # Port 22 is often blocked behind VPNs: switch the alias to GitHub's SSH-over-443 endpoint and retry.
  sed -i '/^Host github-trains$/,/^Host /{s/^  HostName github.com$/  HostName ssh.github.com\n  Port 443/}' "$HOME/.ssh/config"
  OUT="$(ssh_test)"
fi
if ! grep -qi "successfully authenticated" <<<"$OUT"; then
  echo "GitHub did not accept the key. SSH said:"
  echo "$OUT"
  echo "Check the deploy key (Allow write access ticked) and run this again."
  exit 1
fi
echo "GitHub accepted the key."

if [ ! -d "$REPO/.git" ]; then
  git clone -q git@github-trains:Jrexxx/Trainsdisruption.git "$REPO"
fi
git -C "$REPO" remote set-url origin git@github-trains:Jrexxx/Trainsdisruption.git
chmod +x "$REPO/server/run.sh"

if [ ! -s "$CONF/calendar_url" ]; then
  echo
  echo "=== Step 2: your Outlook calendar link (ICS) ==="
  echo "outlook.live.com → Settings → Calendar → Shared calendars → Publish a calendar:"
  echo "pick the calendar that holds your shifts, 'Can view all details', Publish, copy the ICS link."
  read -rp "Paste the ICS link: " URL
  ( umask 077; printf '%s\n' "$URL" > "$CONF/calendar_url" )
fi
chmod 600 "$CONF/calendar_url"
[ -f "$CONF/shifts.txt" ] || ( umask 077; echo "# Optional fallback if the calendar link fails: YYYY-MM-DD HH:MM HH:MM per line" > "$CONF/shifts.txt" )

# Phone notifications: a secret ntfy topic (anyone who knows the name can read it, so it is random).
if [ ! -s "$CONF/ntfy_topic" ]; then
  ( umask 077; echo "trains-georges-$(tr -dc a-z0-9 </dev/urandom | head -c 16)" > "$CONF/ntfy_topic" )
fi
TOPIC="$(cat "$CONF/ntfy_topic")"

# Full scan twice a day (calendar feed); live check every 15 min (only acts within 6 h of a trip).
LINE="13 5,17 * * * $REPO/server/run.sh >> $STATE/scan.log 2>&1"
LIVE="3,18,33,48 * * * * $REPO/server/run.sh live >> $STATE/live.log 2>&1"
# (grep -v finds nothing on an empty crontab and exits 1, so guard it with || true)
OTHER="$( (crontab -l 2>/dev/null || true) | grep -v -e "trainsdisruption/server/run.sh" -e "^CRON_TZ=Europe/Berlin$" || true)"
printf '%s\nCRON_TZ=Europe/Berlin\n%s\n%s\n' "$OTHER" "$LINE" "$LIVE" | sed '/./,$!d' | crontab -
echo "Cron jobs installed:"; crontab -l | grep trainsdisruption

echo
echo "=== Done ==="
echo "Calendar link: $CONF/calendar_url  (full scan 05:13 and 17:13, live check every 15 min)"
echo
echo "Phone alerts: install the ntfy app (Play Store / App Store), tap +, and subscribe to topic:"
echo "    $TOPIC"
echo "Then send a test push:  $REPO/server/run.sh test"
echo "Test now:    $REPO/server/run.sh"
echo "Logs:        $STATE/scan.log  $STATE/live.log"
