# Train issues feed

`trains.ics` is a subscribed calendar of RE1/RB35 disruptions that affect specific commute trips.
It is generated from `events.json` by `build_ics.py` and updated automatically by a scheduled task.

Subscribe in Outlook.com: Add calendar → Subscribe from web →
`https://raw.githubusercontent.com/Jrexxx/Trainsdisruption/main/trains.ics`

Don't edit `trains.ics` by hand. Edit `events.json` and run `python3 build_ics.py`.
