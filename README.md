# Train issues feed

`trains.ics` is a subscribed calendar of RE1/RB35 disruptions that affect specific commute trips.
It is generated from `events.json` by `build_ics.py` and updated automatically by the GitHub Actions workflow `.github/workflows/scan.yml`
(every 3 h), which runs `scan.py` against the VBB API. Shift times come from the repo secret `SHIFTS`
(one line per shift: `YYYY-MM-DD HH:MM HH:MM`, end earlier than start = next day).
All-day planning entries (announced works) in `events.json` are maintained by hand; `scan.py` keeps them.

Subscribe in Outlook.com: Add calendar → Subscribe from web →
`https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/trains.ics`

Don't edit `trains.ics` by hand. Edit `events.json` and run `python3 build_ics.py`.
