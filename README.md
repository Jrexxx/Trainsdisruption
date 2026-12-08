# Train issues feed

`trains.ics` is a subscribed calendar of RE1/RB35 disruptions that affect specific commute trips.
It is generated from `events.json` by `build_ics.py` and updated twice a day (05:13 and 17:13 Berlin time) by a cron job on the home server
(`server/run.sh`), which runs `scan.py` against the VBB API and pushes with a repo deploy key.
Shifts are read from the published Outlook calendar whose ICS link is stored only on the server in
`~/.config/trainsdisruption/calendar_url` (events titled with a shift code count, all else is ignored).
Fallback: `~/.config/trainsdisruption/shifts.txt` (one line per shift: `YYYY-MM-DD HH:MM HH:MM`).

Live alerts: `live.py` runs every 15 min (`server/run.sh live`). Within 6 h of a trip it checks the
real-time connection and pushes to the phone via ntfy (topic in `~/.config/trainsdisruption/ntfy_topic`)
on cancellations, replacements, missed connections or delays of 5+ min, and again when it's back to normal.

Server setup (once, safe to re-run): `bash <(curl -fsSL https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/server/install.sh)`.
The GitHub Actions workflow is kept for manual runs only (needs the `CALENDAR_URL` or `SHIFTS` secret).
All-day planning entries (announced works) in `events.json` are maintained by hand; `scan.py` keeps them.

Subscribe in Outlook.com: Add calendar → Subscribe from web →
`https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/trains.ics`

Don't edit `trains.ics` by hand. Edit `events.json` and run `python3 build_ics.py`.

## Files on the home server (never in this repo)
| Path | What |
|---|---|
| `~/trainsdisruption/` | clone of this repo (reset to `origin/main` at every full scan, so code updates arrive automatically) |
| `~/.config/trainsdisruption/calendar_url` | published Outlook ICS link of the "Helios" shift calendar |
| `~/.config/trainsdisruption/ntfy_topic` | secret ntfy topic for phone pushes |
| `~/.config/trainsdisruption/shifts.txt` | optional fallback shift list |
| `~/.ssh/trainsdisruption_deploy` + `Host github-trains` in `~/.ssh/config` | deploy key with write access |
| `~/.local/state/trainsdisruption/scan.log`, `live.log` | logs |
| `~/.local/state/trainsdisruption/live.json` | what was already pushed, baselines, when each issue was first seen |

Cron (`crontab -l`): `13 5,17 * * * …/run.sh` (full scan) and `3,18,33,48 * * * * …/run.sh live`.

## Troubleshooting
| Symptom | Check / fix |
|---|---|
| Calendar not updating | `tail ~/.local/state/trainsdisruption/scan.log`; run `~/trainsdisruption/server/run.sh` by hand. Outlook itself refreshes subscriptions only every 3–24 h. |
| `calendar: 0 shifts` or "falling back to shifts file" | ICS link broken or calendar unpublished: Outlook.com → Settings → Calendar → Shared calendars → Publish a calendar (Helios, "Can view all details"), put the ICS link in `calendar_url`. Shift titles must be the plain code (T, N2, ZNA …). |
| A shift is missing | its title isn't in `SHIFT_CODES` in `scan.py`, or it's an all-day event. |
| `fetch failed … timed out` | API or VPN. Test: `for h in v6.bvg.transport.rest v6.vbb.transport.rest; do curl -m 20 -s -o /dev/null -w "$h %{http_code}\n" "https://$h/stops/900120003"; done`. If both fail only with Proton VPN on, exclude them from the VPN. |
| No pushes | `~/trainsdisruption/server/run.sh test`; phone subscribed to the exact topic in `ntfy_topic`? `tail ~/.local/state/trainsdisruption/live.log`. |
| Too many / repeated pushes | delete `~/.local/state/trainsdisruption/live.json` (resets: all current calendar issues count as known again). |
| `git push` fails | deploy key removed or lacks write access: `ssh -T github-trains`; re-run `install.sh`. |
| Cron not running | `crontab -l`; re-run `install.sh` (safe, keeps key, link and topic). Times assume the server clock is Europe/Berlin (`timedatectl`). |

## History (why it's built this way)
- 29 Nov 2026: feed started; a Claude scheduled task scanned every 3 h. Unattended Claude runs can't fetch web pages, so it did nothing and burned tokens. Disabled 2 Dec (don't re-enable).
- GitHub Actions schedule ran too rarely (2× in 1.5 days); kept for manual runs only.
- 2 Dec 2026: moved to the home server; shifts come from the Outlook calendar (shifts get swapped); full scan twice a day; live ntfy pushes for unforeseen problems only (known calendar issues and planning periods are judged against the planned replacement); RB35 bus replacements flagged too.

## Planned-change push (8 Dec 2026)
When the full scan (05:13/17:13) adds a new ⚠ trip entry, it sends **one** ntfy push listing all new trips at once.
Each trip is pushed only once (state: `~/.local/state/trainsdisruption/notified.json`, delete to reset).
Trips less than 12 h away are skipped here and left to live.py, so you never get both. The first run after the update only records the existing entries and sends nothing.
