"""Scan Georges' commute trips on the VBB API and refresh the shift entries in events.json.

Runs on the home server via cron (see server/). Shifts come from, in this order:
  1. Georges' published Outlook calendar (ICS link) in the file named by CALENDAR_URL_FILE
     (server default ~/.config/trainsdisruption/calendar_url) or the CALENDAR_URL variable.
     Only timed events whose title is a shift code (F, T, N, NK, ZDL, ZNA, NFA, OF, ... with
     optional "2" suffix) count; everything else in the calendar is ignored.
  2. Fallback: SHIFTS_FILE (~/.config/trainsdisruption/shifts.txt) or the SHIFTS variable,
     one shift per line: YYYY-MM-DD HH:MM HH:MM (end earlier than start = next day).
None of this is ever written to the repo.

For each shift whose commute is today or later:
  outbound = journeys Ostkreuz -> Bad Saarow Klinikum arriving by start-10min (2 results)
  return   = journeys Klinikum -> Ostkreuz departing from end+5min (2 results)
A trip is an issue if the suggested journey has no normal, non-cancelled RE1 train between
Ostkreuz and Fuerstenwalde, or takes much longer than the normal ~57-70 min, or if the shift
falls inside a planning entry (all-day closure period in events.json).

Planning entries (allday) are never touched here; they are maintained by hand.
If an API call fails, the existing entry for that trip (if any) is kept.
Usage: SHIFTS_FILE=~/.config/trainsdisruption/shifts.txt python3 scan.py
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
# Same HAFAS data and stop IDs. BVG first: the VBB endpoint times out from the home server (2 Dec 2026).
APIS = ["https://v6.bvg.transport.rest/journeys", "https://v6.vbb.transport.rest/journeys"]
TIMEOUT = 20
MAX_FAILS_IN_ROW = 3     # give up early (keeping old entries) instead of hanging for an hour
OSTKREUZ, KLINIKUM = "900120003", "900310042"
ARRIVE_BUFFER_MIN = 0       # arriving at Bad Saarow Klinikum right up to shift start is fine (Georges, 13 Dec)
MAX_NORMAL_MIN = 85          # normal trip ~57-70 min; above this counts as re-timed
SOURCE = "https://www.odeg.de/linien-fahrplaene/fahrplanabweichungen"


def parse_shifts(text):
    shifts = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        d, s, e = line.split()[:3]
        start = datetime.strptime(f"{d} {s}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
        end = datetime.strptime(f"{d} {e}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
        if end <= start:
            end += timedelta(days=1)
        shifts.append((start, end))
    return shifts


SHIFT_CODES = {"F", "T", "N", "NK", "N/NK", "ZD", "ZDL", "A", "AW", "I/A", "ZNA", "ZNA 11",
               "ZNA 9", "NFA", "NFA 9", "NFA 11", "OF", "NEF", "AP", "APS"}


def is_shift_code(summary):
    code = re.sub(r"\s+", " ", summary.strip().upper())
    if code in SHIFT_CODES:
        return True
    return code.endswith("2") and code[:-1].rstrip() in SHIFT_CODES   # IMC suffix, e.g. T2, ZDL2


def unfold(text):
    out = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def ics_time(prop, value):
    """DTSTART/DTEND -> aware datetime, or None for all-day dates."""
    if "VALUE=DATE" in prop.upper() and "DATE-TIME" not in prop.upper():
        return None
    value = value.strip()
    if len(value) == 8:
        return None
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=ZoneInfo("UTC")).astimezone(TZ)
    tz = TZ
    m = re.search(r"TZID=([^;:]+)", prop)
    if m:
        try:
            tz = ZoneInfo(m.group(1).strip('"'))
        except Exception:
            tz = TZ          # Outlook uses Windows names ("W. Europe Standard Time"): he lives in Berlin
    return datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=tz).astimezone(TZ)


def parse_ics(text):
    shifts, ev = [], None
    for line in unfold(text):
        if line == "BEGIN:VEVENT":
            ev = {}
        elif line == "END:VEVENT" and ev is not None:
            s, e = ev.get("start"), ev.get("end")
            if (s and e and e > s and ev.get("status") != "CANCELLED"
                    and not ev.get("recurrence") and is_shift_code(ev.get("summary", ""))):
                shifts.append((s, e))
            ev = None
        elif ev is not None and ":" in line:
            prop, value = line.split(":", 1)
            name = prop.split(";")[0].upper()
            if name == "SUMMARY":
                ev["summary"] = value.replace("\\,", ",")
            elif name == "DTSTART":
                ev["start"] = ics_time(prop, value)
            elif name == "DTEND":
                ev["end"] = ics_time(prop, value)
            elif name == "STATUS":
                ev["status"] = value.strip().upper()
            elif name == "RECURRENCE-ID":
                ev["recurrence"] = True
    return sorted(set(shifts))


def read_calendar():
    url = os.environ.get("CALENDAR_URL", "").strip()
    f = os.environ.get("CALENDAR_URL_FILE")
    if f and os.path.exists(f):
        with open(f, encoding="utf-8") as fh:
            url = next((l.strip() for l in fh if l.strip() and not l.startswith("#")), url)
    if not url:
        return None
    url = re.sub(r"^webcals?://", "https://", url)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "trainsdisruption-feed (home server)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError) as ex:
        print(f"calendar fetch failed ({ex}); falling back to shifts file", file=sys.stderr)
        return None
    if "BEGIN:VCALENDAR" not in text:
        print("calendar link did not return an ICS file; falling back to shifts file", file=sys.stderr)
        return None
    shifts = parse_ics(text)
    print(f"calendar: {len(shifts)} shifts found")
    return shifts


_dead = set()


def fetch(params, tries=2):
    for api in APIS:
        if api in _dead:
            continue
        url = api + "?" + urllib.parse.urlencode(params)
        for i in range(tries):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "trainsdisruption-feed (home server)"})
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    return json.load(r)
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as ex:
                print(f"  {api.split('/')[2]} failed ({ex}), try {i + 1}/{tries}", file=sys.stderr)
                time.sleep(3 * (i + 1))
        _dead.add(api)       # don't keep retrying an endpoint that is down for this run
        print(f"  giving up on {api.split('/')[2]} for this run", file=sys.stderr)
    return None


def t(iso):
    return datetime.fromisoformat(iso).astimezone(TZ) if iso else None


def leg_name(leg):
    if leg.get("walking"):
        return None
    line = leg.get("line") or {}
    return line.get("name") or line.get("product") or "?"


def describe(j):
    parts = []
    for leg in j["legs"]:
        name = leg_name(leg)
        if not name:
            continue
        dep = t(leg.get("departure") or leg.get("plannedDeparture"))
        arr = t(leg.get("arrival") or leg.get("plannedArrival"))
        mode = (leg.get("line") or {}).get("mode", "")
        tag = " (bus)" if mode == "bus" and not name.startswith(("Bus", "430")) else ""
        canc = " CANCELLED" if leg.get("cancelled") else ""
        parts.append(f"{name}{tag} {leg['origin']['name']} {dep:%H:%M} -> "
                     f"{leg['destination']['name']} {arr:%H:%M}{canc}")
    return "; ".join(parts)


def span(j):
    legs = [l for l in j["legs"] if not l.get("walking")] or j["legs"]
    dep = t(legs[0].get("departure") or legs[0].get("plannedDeparture"))
    arr = t(legs[-1].get("arrival") or legs[-1].get("plannedArrival"))
    return dep, arr


def has_normal_re1(j):
    for leg in j["legs"]:
        line = leg.get("line") or {}
        if line.get("name") == "RE1" and line.get("mode") == "train" and not leg.get("cancelled"):
            names = (leg["origin"]["name"] + " " + leg["destination"]["name"]).lower()
            if "ostkreuz" in names and "fürstenwalde" in names:
                return True
    return False


def problems(j):
    out = []
    if any(l.get("cancelled") for l in j["legs"]):
        out.append("cancelled leg")
    if any((l.get("line") or {}).get("name") == "RB35" and (l.get("line") or {}).get("mode") == "bus" for l in j["legs"]):
        out.append("RB35 replaced by bus")
    if not has_normal_re1(j):
        out.append("no regular RE1 train Ostkreuz–Fürstenwalde")
    dep, arr = span(j)
    mins = (arr - dep).total_seconds() / 60
    if mins > MAX_NORMAL_MIN:
        out.append(f"trip takes {mins:.0f} min")
    # HAFAS remark text is ignored: generic notices ("Information..", timetable-change notes)
    # fired false alarms on 14 Dec. Only structural problems above count.
    return list(dict.fromkeys(out))


def planned_span(j):
    legs = [l for l in j["legs"] if not l.get("walking")] or j["legs"]
    dep = t(legs[0].get("plannedDeparture") or legs[0].get("departure"))
    arr = t(legs[-1].get("plannedArrival") or legs[-1].get("arrival"))
    return dep, arr


def conn(j):
    # PLANNED times: real-time delays must never look like a timetable change (daily false pushes, Dec 2026)
    dep, arr = planned_span(j)
    return {"dep": f"{dep:%H:%M}", "arr": f"{arr:%H:%M}", "desc": describe(j)}


def in_planning(planning, day):
    ds = day.isoformat()
    return [p for p in planning if p["date"] <= ds <= p["date_end"]]


def check(shift_start, shift_end, direction, planning):
    if direction == "out":
        when = shift_start - timedelta(minutes=ARRIVE_BUFFER_MIN)
        params = {"from": OSTKREUZ, "to": KLINIKUM, "arrival": when.isoformat(), "results": 2}
        trip_day = when.date()
    else:
        when = shift_end + timedelta(minutes=5)
        params = {"from": KLINIKUM, "to": OSTKREUZ, "departure": when.isoformat(), "results": 2}
        trip_day = when.date()
    data = fetch(params)
    time.sleep(1.0)   # stay well under the API rate limit
    if data is None:
        return "error", None, None
    journeys = [j for j in data.get("journeys", []) if j.get("legs")]
    if direction == "out":
        journeys = [j for j in journeys if span(j)[1] <= when + timedelta(minutes=1)] or journeys
        journeys.sort(key=lambda j: span(j)[1], reverse=True)   # latest arrival first
    else:
        journeys.sort(key=lambda j: span(j)[0])                  # earliest departure first
    plan = in_planning(planning, trip_day)
    if not journeys:
        if not plan:
            return "ok", None, None
        best, issues = None, []
    else:
        ok = [j for j in journeys if not problems(j)]
        if ok and not plan:
            return "ok", None, conn(ok[0])
        best = ok[0] if ok else next((j for j in journeys if not any(l.get("cancelled") for l in j["legs"])), journeys[0])
        issues = problems(journeys[0])
    if "cancelled leg" in issues:
        what = "cancellation"
    elif any("no regular RE1" in i for i in issues):
        what = "replacement (bus/S3)"
    elif any(i.startswith("trip takes") for i in issues):
        what = "re-timed"
    elif "RB35 replaced by bus" in issues:
        what = "RB35 bus replacement"
    elif plan:
        what = "planned closure"
    else:
        what = "disruption"
    label = "outbound" if direction == "out" else "return"
    lines = []
    if issues:
        lines.append("Usual connection affected: " + ", ".join(issues) + ".")
    for p in plan:
        lines.append(f"Inside announced works period {p['date']}–{p['date_end']}: {p['title']}.")
    if best:
        dep, arr = span(best)
        lines.append(f"Suggested ({label}, shift {'starts' if direction == 'out' else 'ends'} "
                     f"{(shift_start if direction == 'out' else shift_end):%H:%M}): {describe(best)}. Arrive {arr:%H:%M}.")
        start, end = dep, arr
    else:
        lines.append("No connection data yet in the VBB timetable; check the app closer to the date.")
        base = shift_start - timedelta(minutes=120) if direction == "out" else shift_end
        start, end = base, base + timedelta(minutes=120)
    lines.append("Check the VBB/ODEG app before leaving.")
    return "issue", {
        "date": trip_day.isoformat(), "dir": direction,
        "start": f"{start:%H:%M}", "end": f"{end:%H:%M}" if end.date() == start.date() else "23:59",
        "title": f"⚠ Train issue – {what if what.startswith('RB35') else 'RE1 ' + what} ({label})",
        "body": "\n".join(lines), "source": SOURCE, "auto": True,
    }, None


def load_shifts():
    shifts = read_calendar()
    if not shifts:
        text = os.environ.get("SHIFTS", "")
        shifts_file = os.environ.get("SHIFTS_FILE")
        if shifts_file and os.path.exists(shifts_file):
            with open(shifts_file, encoding="utf-8") as f:
                text = f.read()
        shifts = parse_shifts(text)
    return shifts


NOTIFIED_FILE = os.environ.get("NOTIFIED_STATE", os.path.expanduser("~/.local/state/trainsdisruption/notified.json"))
NOTIFY_AHEAD = timedelta(hours=12)   # closer trips are left to live.py, so you never get both


def notify_new(new, old):
    """One phone push per scan listing newly found planned changes; each trip is pushed only once ever."""
    try:
        with open(NOTIFIED_FILE, encoding="utf-8") as f:
            done = set(json.load(f))
    except (OSError, ValueError):
        done = None                       # first run: just record, don't flood
    now = datetime.now(TZ)
    fresh = []
    for key, e in sorted(new.items()):
        k = f"{key[0]}-{key[1]}-{e['start']}"
        start = datetime.strptime(f"{e['date']} {e['start']}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
        moved = key in old and old[key].get("start") != e["start"]   # shift time changed -> new journey
        if done is not None and k not in done and (key not in old or moved) and start - now >= NOTIFY_AHEAD:
            fresh.append(e)
    keep = (now - timedelta(days=2)).date().isoformat()
    done = {k for k in (done or set()) if k[:10] >= keep} | {f"{k[0]}-{k[1]}-{v['start']}" for k, v in new.items()}
    os.makedirs(os.path.dirname(NOTIFIED_FILE), exist_ok=True)
    with open(NOTIFIED_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(done), f)
    if not fresh:
        return
    import live                           # local import: live.py imports scan
    lines = []
    for e in fresh:
        d = datetime.strptime(e["date"], "%Y-%m-%d")
        lines.append(f"{d:%a %d.%m.} {e['start']}–{e['end']}: {e['title'].split('– ', 1)[-1]}")
        sug = next((l for l in e["body"].splitlines() if l.startswith("Suggested")), "")
        if sug:
            lines.append("  " + sug)
    n = len(fresh)
    live.notify(f"New planned train change{'s' if n > 1 else ''} ({n})", "\n".join(lines) + "\nAdded to your calendar.",
                priority=3, tags=("construction",))


TIMETABLE_FILE = os.environ.get("TIMETABLE_STATE", os.path.expanduser("~/.local/state/trainsdisruption/timetable.json"))


def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mo = (h + l - 7 * m + 114) // 31
    return date(y, mo, (h + l - 7 * m + 114) % 31 + 1)


def special_day(d):
    """Holidays (Brandenburg/Berlin) and 24./31.12. run special timetables: never a baseline."""
    if (d.month, d.day) in {(1, 1), (5, 1), (10, 3), (10, 31), (12, 24), (12, 25), (12, 26), (12, 31)}:
        return True
    e = easter(d.year)
    return (d - e).days in (-2, 0, 1, 39, 49, 50)


def slot(direction, s, e):
    """Same shift time + same day type = same usual connection."""
    d = (s if direction == "out" else e).date()
    kind = "sun" if d.weekday() == 6 else "sat" if d.weekday() == 5 else "wd"
    ref = s if direction == "out" else e
    return f"{direction}-{kind}-{ref:%H:%M}"


def timetable_changes(seen):
    """seen: list of (trip_day, slot, conn) for normal trips. Returns info lines for changed usual connections.
    A change is reported once, as 'as of <first date>'. First run only records."""
    try:
        with open(TIMETABLE_FILE, encoding="utf-8") as f:
            base = json.load(f)
        first = False
    except (OSError, ValueError):
        base, first = {}, True
    if base.get("_v") != 2:      # old baselines held real-time times: start over silently
        base, first = {}, True
    base["_v"] = 2
    out = []
    pending = base.pop("_pending", {})
    by_slot = {}
    for day, sl, c in sorted(seen, key=lambda x: x[0]):
        if not special_day(day):
            by_slot.setdefault(sl, []).append((day, c))
    new_pending = {}
    for sl, items in by_slot.items():
        conns = {(c["dep"], c["arr"]) for _, c in items}
        if len(conns) != 1:
            continue          # dates in this slot disagree (single re-timed trains, works): not a timetable change
        day, c = items[0]
        old = base.get(sl)
        if not old or first:
            base[sl] = c
            continue
        if (old["dep"], old["arr"]) == (c["dep"], c["arr"]):
            continue
        # report only when two consecutive scans agree on the new connection
        if pending.get(sl) == [c["dep"], c["arr"]]:
            direction, kind, hhmm = sl.split("-")
            what = f"outbound (shift starts {hhmm})" if direction == "out" else f"return (shift ends {hhmm})"
            days = {"wd": "weekdays", "sat": "Saturdays", "sun": "Sundays"}[kind]
            out.append(f"As of {day:%a %d.%m.}, timetable change for your {what}, {days}: "
                       f"now {c['dep']} → {c['arr']} (was {old['dep']} → {old['arr']}). {c['desc']}.")
            base[sl] = c
        else:
            new_pending[sl] = [c["dep"], c["arr"]]
    base["_pending"] = new_pending
    os.makedirs(os.path.dirname(TIMETABLE_FILE), exist_ok=True)
    with open(TIMETABLE_FILE, "w", encoding="utf-8") as f:
        json.dump(base, f, ensure_ascii=False, indent=1)
    return out


def main():
    shifts = load_shifts()
    if not shifts:
        sys.exit("No shifts: put the Outlook ICS link in CALENDAR_URL_FILE, or fill SHIFTS_FILE")
    with open("events.json", encoding="utf-8") as f:
        events = json.load(f)
    today = datetime.now(TZ).date()
    planning = [e for e in events if e.get("allday")]
    old = {(e["date"], e["dir"]): e for e in events if not e.get("allday")}
    new = {}
    seen = []
    errors = attempts = in_row = 0
    for s, e in shifts:
        for direction in ("out", "ret"):
            trip_day = (s - timedelta(minutes=ARRIVE_BUFFER_MIN)).date() if direction == "out" else (e + timedelta(minutes=5)).date()
            if trip_day < today:
                continue
            attempts += 1
            key = (trip_day.isoformat(), direction)
            if in_row >= MAX_FAILS_IN_ROW:
                status, entry, c = "error", None, None   # API unreachable: keep the old entry
            else:
                status, entry, c = check(s, e, direction, planning)
                if c:
                    seen.append((date.fromisoformat(key[0]), slot(direction, s, e), c))
                in_row = in_row + 1 if status == "error" else 0
            print(key, status)
            if status == "issue":
                new[key] = entry
            elif status == "error":
                errors += 1
                if key in old:
                    new[key] = old[key]
    kept_planning = [p for p in planning if p["date_end"] >= today.isoformat()]
    result = kept_planning + [new[k] for k in sorted(new)]
    with open("events.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"{len(new)} trip entries, {len(kept_planning)} planning entries, {errors} API errors")
    notify_new(new, old)
    info = timetable_changes(seen)
    if info:
        import live
        live.notify("Timetable change", "\n".join(info) + "\nNo disruption, just the new regular connection.",
                    priority=2, tags=("information_source",))
    if attempts and errors == attempts:
        sys.exit("all API calls failed")


if __name__ == "__main__":
    main()
