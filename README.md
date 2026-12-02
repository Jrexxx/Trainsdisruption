# Train issues feed

`trains.ics` is a subscribed calendar of RE1/RB35 disruptions that affect specific commute trips.
It is generated from `events.json` by `build_ics.py` and updated twice a day (05:13 and 17:13 Berlin time) by a cron job on the home server
(`server/run.sh`), which runs `scan.py` against the VBB API and pushes with a repo deploy key.
Shifts are read from the published Outlook calendar whose ICS link is stored only on the server in
`~/.config/trainsdisruption/calendar_url` (events titled with a shift code count, all else is ignored).
Fallback: `~/.config/trainsdisruption/shifts.txt` (one line per shift: `YYYY-MM-DD HH:MM HH:MM`).

Server setup (once): `bash <(curl -fsSL https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/server/install.sh)`.
The GitHub Actions workflow is kept for manual runs only (needs the `CALENDAR_URL` or `SHIFTS` secret).
All-day planning entries (announced works) in `events.json` are maintained by hand; `scan.py` keeps them.

Subscribe in Outlook.com: Add calendar → Subscribe from web →
`https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/trains.ics`

Don't edit `trains.ics` by hand. Edit `events.json` and run `python3 build_ics.py`.
