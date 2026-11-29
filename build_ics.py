"""Regenerate trains.ics from events.json.

events.json: list of {"date": "YYYY-MM-DD", "dir": "out"|"ret", "start": "HH:MM",
"end": "HH:MM", "title": str, "body": str, "source": url}. Times are Europe/Berlin local.
UID = train-<date>-<dir>@georges, so an event keeps its identity across runs.
Planning entries (announced works, independent of shifts): {"allday": true, "id": str,
"date": "YYYY-MM-DD", "date_end": "YYYY-MM-DD" (inclusive), "title", "body", "source"}.
UID = works-<id>@georges.
Usage: python3 build_ics.py   (run from the repo root)
"""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")


def utc(date, hm):
    dt = datetime.strptime(f"{date} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def esc(t):
    return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line):
    b = line.encode("utf-8")
    out = []
    while len(b) > 74:
        cut = 74
        while (b[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(b[:cut].decode())
        b = b[cut:]
    out.append(b.decode())
    return "\r\n ".join(out)


def main():
    with open("events.json", encoding="utf-8") as f:
        events = sorted(json.load(f), key=lambda e: (e["date"], e.get("start", "00:00")))
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Georges//Train issues//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:Train issues",
             "X-PUBLISHED-TTL:PT3H", "REFRESH-INTERVAL;VALUE=DURATION:PT3H"]
    for e in events:
        if e.get("allday"):
            end = (datetime.strptime(e["date_end"], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")
            uid = f"works-{e['id']}@georges"
            when = [f"DTSTART;VALUE=DATE:{e['date'].replace('-', '')}", f"DTEND;VALUE=DATE:{end}"]
        else:
            uid = f"train-{e['date'].replace('-', '')}-{e['dir']}@georges"
            when = [f"DTSTART:{utc(e['date'], e['start'])}", f"DTEND:{utc(e['date'], e['end'])}"]
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{now}", *when,
                  f"SUMMARY:{esc(e['title'])}",
                  f"DESCRIPTION:{esc(e['body'] + chr(10) + 'Source: ' + e['source'])}",
                  "TRANSP:TRANSPARENT",
                  "END:VEVENT"]
    lines.append("END:VCALENDAR")
    with open("trains.ics", "w", encoding="utf-8", newline="") as f:
        f.write("\r\n".join(fold(l) for l in lines) + "\r\n")
    print(len(events), "events written")


if __name__ == "__main__":
    main()
