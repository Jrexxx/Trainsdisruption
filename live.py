"""Live check of the next commute trips, with phone notifications via ntfy.

Runs every 15 min from cron on the home server (server/run.sh live). For each trip that
leaves within the next 6 h (outbound before a shift, return after it), it asks the
timetable API for the real-time connection and sends a push to the ntfy topic when there
is an UNFORESEEN problem: cancellation, bus/S3 replacement, missed connection, a delay of
5 min or more, or the usual connection no longer running. It sends again only when the
situation changes, and once more when things are back to normal.

Known issues are not pushed: a trip that already has a "⚠ Train issue" entry in events.json
(found by the full scan at least 12 h before the trip) or falls in a planning period is
judged against its planned replacement journey, so only extra problems on top of it
(delay, cancellation, missed connection) trigger a push.

Trips 2-6 h ahead are checked hourly, trips under 2 h every 15 min.
Pushes between 23:00 and 04:30 are silent (no sound), so they're waiting when you wake up.
Does not touch events.json; the calendar is updated by scan.py twice a day.

Config (server only, never in the repo):
  ~/.config/trainsdisruption/ntfy_topic   the secret ntfy topic (subscribe to it in the ntfy app)
State: ~/.local/state/trainsdisruption/live.json
Usage: python3 live.py [--test] [--force]   (--force checks all trips in the window now)
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta

import scan
from scan import TZ, OSTKREUZ, KLINIKUM, fetch, span, describe, t

HOME = os.path.expanduser("~")
TOPIC_FILE = os.environ.get("NTFY_TOPIC_FILE", f"{HOME}/.config/trainsdisruption/ntfy_topic")
STATE_FILE = os.environ.get("LIVE_STATE", f"{HOME}/.local/state/trainsdisruption/live.json")
NTFY = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
WINDOW = timedelta(hours=6)
NEAR = timedelta(hours=2)
DELAY_MIN = 5
DELAY_LEAD = timedelta(minutes=45)   # return trips: delay forecasts earlier than this are too unreliable to push
OUT_TRAVEL = timedelta(minutes=80)
KNOWN_AHEAD = timedelta(hours=12)       # an issue in the calendar this long before the trip counts as known
PLANNED = {"bus", "replaced", "earlier"}  # what a known planned closure looks like    # rough door-to-door time, to estimate the outbound departure


def topic():
    t_ = os.environ.get("NTFY_TOPIC", "").strip()
    if not t_ and os.path.exists(TOPIC_FILE):
        with open(TOPIC_FILE, encoding="utf-8") as f:
            t_ = f.read().strip()
    return t_


def notify(title, message, priority=3, tags=("train",)):
    print(f"PUSH [{priority}] {title}\n  {message}")
    tp = topic()
    if not tp:
        print("  (no ntfy topic configured, not sent)")
        return
    body = json.dumps({"topic": tp, "title": title, "message": message,
                       "priority": priority, "tags": list(tags)}).encode()
    req = urllib.request.Request(NTFY, data=body, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as ex:   # never let a failed push crash the run
        print(f"  push failed: {ex}", file=sys.stderr)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"sent": {}, "baseline": {}}


def save_state(st):
    cutoff = (datetime.now(TZ) - timedelta(days=2)).date().isoformat()
    for k in ("sent", "baseline", "first_seen"):
        st[k] = {key: v for key, v in st.get(k, {}).items() if key[:10] >= cutoff}
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)


def planned_dep(j):
    legs = [l for l in j["legs"] if not l.get("walking")] or j["legs"]
    return t(legs[0].get("plannedDeparture") or legs[0].get("departure"))


def delay_min(leg, field):
    d = leg.get(field)
    return round(d / 60) if isinstance(d, (int, float)) else 0


def live_issues(j):
    """List of (category, text) for one journey, using real-time data."""
    out = []
    rides = [l for l in j["legs"] if not l.get("walking")]
    for leg in j["legs"]:
        if leg.get("walking"):
            continue
        name = scan.leg_name(leg)
        line = leg.get("line") or {}
        pdep = t(leg.get("plannedDeparture") or leg.get("departure"))
        where = f"{name} {leg['origin']['name']} {pdep:%H:%M}" if pdep else name
        if leg.get("cancelled"):
            out.append(("cancelled", f"{where} is CANCELLED"))
            continue
        if leg.get("reachable") is False:
            out.append(("missed", f"connection to {where} will be missed"))
        # A delay only matters when you wait for it (first departure) or arrive late (last arrival).
        # Delays in the middle are fine as long as the next connection is still reachable ("missed" above).
        dd = delay_min(leg, "departureDelay") if leg is rides[0] else 0
        ad = delay_min(leg, "arrivalDelay") if leg is rides[-1] else 0
        if max(dd, ad) >= DELAY_MIN:
            what = f"departs +{dd} min late" if dd >= ad else f"arrives +{ad} min late"
            out.append(("delay", f"{where} {what}"))
        if name in ("RE1", "RB35") and line.get("mode") == "bus":
            out.append(("bus", f"{name} replaced by bus ({leg['origin']['name']} → {leg['destination']['name']})"))
    if not scan.has_normal_re1(j) and not any(c == "bus" for c, _ in out):
        out.append(("replaced", "no regular RE1 train Ostkreuz–Fürstenwalde (S3/bus route)"))
    return out


def trips(shifts, now):
    for s, e in shifts:
        arrive_by = s - timedelta(minutes=scan.ARRIVE_BUFFER_MIN)
        yield "out", arrive_by - OUT_TRAVEL, s, e, {
            "from": OSTKREUZ, "to": KLINIKUM, "arrival": arrive_by.isoformat(), "results": 3}
        dep_from = e + timedelta(minutes=5)
        yield "ret", dep_from, s, e, {
            "from": KLINIKUM, "to": OSTKREUZ, "departure": dep_from.isoformat(), "results": 3}


def main():
    args = sys.argv[1:]
    if "--test" in args:
        notify("🚆 Train alerts test", "If you see this, phone notifications work.", 3, ("white_check_mark",))
        return
    force = "--force" in args
    now = datetime.now(TZ)
    shifts = scan.load_shifts()
    if not shifts:
        sys.exit("no shifts")
    st = load_state()
    st.setdefault("first_seen", {})
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "events.json"), encoding="utf-8") as f:
            events = json.load(f)
    except (OSError, ValueError):
        events = []
    first_run = not st["first_seen"]
    entries = {f"{e['date']}-{e['dir']}": e for e in events if not e.get("allday")}
    for k in entries:     # entries already there when this was installed count as known
        st["first_seen"].setdefault(k, "2000-01-01T00:00:00+00:00" if first_run else now.isoformat())
    planning = [e for e in events if e.get("allday")]
    checked = 0
    for direction, ref, s, e, params in trips(shifts, now):
        lead = ref - now
        # return trips stay watched while you're on the way (delays on the RE1 leg appear after you board)
        floor = timedelta(minutes=-110) if direction == "ret" else timedelta(minutes=-20)
        if lead < floor or lead > WINDOW:
            continue
        if lead > NEAR and now.minute >= 15 and not force:
            continue                      # 2-6 h ahead: once an hour is enough
        key = f"{ref:%Y-%m-%d}-{direction}"
        data = fetch(params)
        checked += 1
        if data is None:
            print(key, "API error, skipped")
            continue
        js = [j for j in data.get("journeys", []) if j.get("legs")]
        if not js:
            continue
        # never suggest a connection that has already left
        if direction == "out" or lead > timedelta(0):
            js = [j for j in js if span(j)[0] >= now - timedelta(minutes=2)]
        else:
            # already travelling: keep the connection you are on, stop once it has arrived
            js = [j for j in js if span(j)[1] >= now]
        if not js:
            continue
        if direction == "out":
            limit = s - timedelta(minutes=scan.ARRIVE_BUFFER_MIN) + timedelta(minutes=1)
            fit = [j for j in js if span(j)[1] <= limit] or js
            fit.sort(key=lambda j: span(j)[1], reverse=True)
        else:
            fit = sorted(js, key=lambda j: span(j)[0])
        main_j = fit[0]
        issues = live_issues(main_j)
        # A plain delay is only worth a push when it changes something for you:
        # outbound = you'd arrive after shift start; return = within 45 min of departure.
        # (Early HAFAS forecasts flip between e.g. +4 and +7 min and caused push storms.)
        dep_rt, arr_rt = span(main_j)
        if direction == "out":
            if arr_rt <= s:
                issues = [i for i in issues if i[0] != "delay"]
        elif lead > DELAY_LEAD:
            issues = [i for i in issues if i[0] != "delay"]
        seen = st["first_seen"].get(key)
        known = (key in entries and seen and datetime.fromisoformat(seen) <= ref - KNOWN_AHEAD) or \
            any(p["date"] <= f"{ref:%Y-%m-%d}" <= p["date_end"] for p in planning)
        if known:
            issues = [i for i in issues if i[0] not in PLANNED]   # the replacement itself is expected
        if known and key in entries:
            base = st["baseline"].setdefault(key, entries[key]["start"])
        else:
            base = st["baseline"].setdefault(key, f"{planned_dep(main_j):%H:%M}")
        pd = planned_dep(main_j)
        if direction == "out" and base:
            b = datetime.strptime(f"{ref:%Y-%m-%d} {base}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
            if pd < b - timedelta(minutes=10):
                issues.append(("earlier", f"your usual {base} connection isn't running; leave earlier"))
        label = "Outbound" if direction == "out" else "Return"
        dep, arr = span(main_j)
        bucket = max([delay_min(l, "arrivalDelay") for l in main_j["legs"]] + [0]) // 10
        sig = "|".join(sorted({c for c, _ in issues})) + f"|{dep:%H:%M}|{bucket}" if issues else ""
        prev = st["sent"].get(key, "")
        print(key, "(known issue)" if known else "", "issues:" if issues else "ok", "; ".join(x for _, x in issues))
        quiet = now.hour >= 23 or (now.hour, now.minute) < (4, 30)
        prio = 2 if quiet else (4 if lead <= NEAR else 3)
        when = f"{ref:%a %d %b}"
        if issues:
            st.setdefault("clear", {}).pop(key, None)
        if issues and sig != prev:
            alt = ""
            others = [j for j in fit[1:] if not live_issues(j)]
            if others:
                a_dep, a_arr = span(others[0])
                alt = f"\nAlternative: {describe(others[0])} (arr {a_arr:%H:%M})."
            shift_txt = f"shift starts {s:%H:%M}" if direction == "out" else f"shift ends {e:%H:%M}"
            msg = (f"{'; '.join(x for _, x in issues)}.\n"
                   f"Your connection (live times): {describe(main_j)}.\nLeave {dep:%H:%M}, arrive {arr:%H:%M} ({shift_txt}).{alt}")
            head = issues[0][1]
            if {c for c, _ in issues} == {"delay"}:
                prio = min(prio, 3)
            notify(f"{label} {when}: {head[:60]}", msg, prio, ("warning", "train"))
            st["sent"][key] = sig
        elif not issues and prev and st.setdefault("clear", {}).get(key, 0) + 1 < 2:
            st["clear"][key] = st["clear"].get(key, 0) + 1   # wait for a 2nd clean check before "back to normal"
        elif not issues and prev:
            st.setdefault("clear", {}).pop(key, None)
            notify(f"{label} {when}: back to normal",
                   f"{describe(main_j)}. Leave {dep:%H:%M}, arrive {arr:%H:%M}.", 2 if quiet else 3,
                   ("white_check_mark", "train"))
            st["sent"][key] = ""
    save_state(st)
    print(f"{now:%Y-%m-%d %H:%M} live: {checked} trips checked")


if __name__ == "__main__":
    main()
