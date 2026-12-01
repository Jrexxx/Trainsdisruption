#!/usr/bin/env bash
# One-time setup on the home server (Ubuntu). Run as your normal user, not root:
#   bash <(curl -fsSL https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/server/install.sh)
# It creates an SSH deploy key, clones the repo, creates the shifts file and adds the cron job.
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

ssh -o StrictHostKeyChecking=accept-new -T github-trains 2>&1 | grep -qi "successfully authenticated" \
  || { echo "GitHub did not accept the key yet. Check the deploy key and run this again."; exit 1; }

if [ ! -d "$REPO/.git" ]; then
  git clone -q git@github-trains:Jrexxx/Trainsdisruption.git "$REPO"
fi
git -C "$REPO" remote set-url origin git@github-trains:Jrexxx/Trainsdisruption.git
chmod +x "$REPO/server/run.sh"

if [ ! -f "$CONF/shifts.txt" ]; then
  cat > "$CONF/shifts.txt" <<'EOF'
# One shift per line: YYYY-MM-DD HH:MM HH:MM (end earlier than start = next day).
# Replace this file each month with the text Claude gives you.
EOF
  chmod 600 "$CONF/shifts.txt"
fi

LINE="43 */3 * * * $REPO/server/run.sh >> $STATE/scan.log 2>&1"
( crontab -l 2>/dev/null | grep -v "trainsdisruption/server/run.sh" ; echo "CRON_TZ=Europe/Berlin"; echo "$LINE" ) \
  | awk '!seen[$0]++' | crontab -

echo
echo "=== Done ==="
echo "Shifts file: $CONF/shifts.txt  (paste the shift lines there)"
echo "Test now:    $REPO/server/run.sh"
echo "Log:         $STATE/scan.log"
