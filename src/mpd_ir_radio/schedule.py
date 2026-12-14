"""Timed play/stop in cron syntax, and the sleep timer. The daemon carries both out.

A schedule entry is {"id", "cron", "action", "station"?}. "cron" is the usual
five fields "MIN HOUR DAY MONTH WEEKDAY" in local time, or "HH:MM" for daily.
Fields take *, numbers, ranges (1-5), lists (1,3), steps (*/15) and names
(mon-fri, jan). As in cron, when both DAY and WEEKDAY are restricted, either
one matching is enough.
"""
import json
import os
import re
import tomllib
from datetime import datetime, time, timedelta

from . import stations
from .core import MpcError

ACTIONS = ("play", "stop")
DAY_NAMES = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
MONTH_NAMES = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
FIELDS = [("minute", 0, 59, {}), ("hour", 0, 23, {}), ("day", 1, 31, {}),
          ("month", 1, 12, MONTH_NAMES), ("weekday", 0, 7, DAY_NAMES)]
MAX_SLEEP_MIN = 24 * 60


class ScheduleError(stations.StationError):
    pass


def _value(text, low, high, names, field):
    value = int(text) if text.isdigit() else names.get(text.lower())
    if value is None or not low <= value <= high:
        raise ScheduleError(f"bad {field}: {text}")
    return value


def _field(text, low, high, names, field):
    values = set()
    for part in text.split(","):
        span, slash, step = part.partition("/")
        if slash and not (step.isdigit() and int(step) > 0):
            raise ScheduleError(f"bad step in {field}: {part}")
        step = int(step) if slash else 1
        if span == "*":
            first, last = low, high
        elif "-" in span:
            a, _, b = span.partition("-")
            first, last = _value(a, low, high, names, field), _value(b, low, high, names, field)
            if field == "weekday" and last == 0 and first > 0:
                last = 7  # fri-sun
        else:
            first = _value(span, low, high, names, field)
            last = high if slash else first  # "5/15": from 5, every 15
        if first > last:
            raise ScheduleError(f"bad range in {field}: {span}")
        values.update(range(first, last + 1, step))
    return values


class Cron:
    def __init__(self, expr):
        if not isinstance(expr, str):
            raise ScheduleError(f"cron must be text: {expr!r}")
        text = expr.strip()
        daily = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
        if daily:
            text = f"{int(daily[2])} {int(daily[1])} * * *"
        parts = text.split()
        if len(parts) != 5:
            raise ScheduleError(f'need HH:MM or 5 cron fields "MIN HOUR DAY MONTH WEEKDAY": {expr}')
        (self.minutes, self.hours, self.days, self.months, weekdays) = (
            _field(p, *spec[1:], spec[0]) for p, spec in zip(parts, FIELDS))
        self.weekdays = {0 if d == 7 else d for d in weekdays}
        self.either_day = not parts[2].startswith("*") and not parts[4].startswith("*")

    def day_matches(self, day):
        if day.month not in self.months:
            return False
        by_date = day.day in self.days
        by_weekday = (day.weekday() + 1) % 7 in self.weekdays
        return (by_date or by_weekday) if self.either_day else (by_date and by_weekday)

    def matches(self, moment):
        return (moment.minute in self.minutes and moment.hour in self.hours
                and self.day_matches(moment))

    def next_after(self, now):
        """First matching minute after `now`, or None if it never matches (e.g. 31 Feb)."""
        for offset in range(4 * 366 + 1):
            day = now.date() + timedelta(days=offset)
            if not self.day_matches(day):
                continue
            for hour in sorted(self.hours):
                for minute in sorted(self.minutes):
                    moment = datetime.combine(day, time(hour, minute))
                    if moment > now:
                        return moment
        return None


def validate(entries, station_list=None):
    """Check every entry. With station_list, named stations must exist in it."""
    seen = set()
    for e in entries:
        ident = e.get("id")
        if not isinstance(ident, int) or isinstance(ident, bool) or ident < 1:
            raise ScheduleError(f"schedule id must be a positive number: {ident!r}")
        if ident in seen:
            raise ScheduleError(f"duplicate schedule id: {ident}")
        seen.add(ident)
        Cron(e.get("cron"))
        if e.get("action") not in ACTIONS:
            raise ScheduleError(f"schedule {ident}: action must be one of {', '.join(ACTIONS)}")
        station = e.get("station")
        if station is not None:
            if e["action"] != "play" or not isinstance(station, str) or not station.strip():
                raise ScheduleError(f"schedule {ident}: a station only goes with play")
            if station_list is not None:
                stations.find(station_list, station)


def load(path):
    """Schedule entries sorted by id. A missing file is an empty list."""
    try:
        with open(path, "rb") as f:
            cfg = tomllib.load(f)
    except FileNotFoundError:
        return []
    entries = cfg.get("schedules", [])
    validate(entries)
    return sorted(entries, key=lambda e: e["id"])


def render(entries):
    q = json.dumps
    lines = ["# Schedules for mpd-ir-radio. Written by the tool; comments are not kept."]
    for e in sorted(entries, key=lambda e: e["id"]):
        lines += ["", "[[schedules]]", f"id = {e['id']}", f"cron = {q(e['cron'])}",
                  f"action = {q(e['action'])}"]
        if e.get("station"):
            lines.append(f"station = {json.dumps(e['station'], ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def save(path, entries):
    validate(entries)
    text = render(entries)
    tomllib.loads(text)
    stations.write_atomic(path, text)


def run_entry(player, entry, log):
    """Carry out one entry. A station that's already playing is left alone."""
    if entry["action"] == "stop":
        player.stop()
        return
    name = entry.get("station")
    if name:
        try:
            index = stations.find(player.stations, name)
        except stations.StationError:
            log(f"schedule {entry['id']}: station {name} is not in the list, resuming instead")
        else:
            current = player.status()
            if current.state == "playing" and current.url == player.stations[index]["url"]:
                return
            player.play_station(index)
            return
    player.play()


def schedule_step(player, entries, now, last_minute, log):
    """Fire the entries due this minute, once. Returns the minute to pass in next time."""
    minute = now.replace(second=0, microsecond=0)
    if minute == last_minute:
        return last_minute
    for entry in entries:
        if not Cron(entry["cron"]).matches(minute):
            continue
        log(f"schedule {entry['id']}: {entry['action']} {entry.get('station', '')}".rstrip())
        try:
            run_entry(player, entry, log)
        except (MpcError, stations.StationError) as exc:
            log(f"schedule {entry['id']} failed: {exc}")
    return minute


class ScheduleFile:
    """The daemon's view of the schedule file. Reloads when the file changes."""

    def __init__(self, path, log):
        self.path = path
        self.log = log
        self.mtime = None
        self.entries = []

    def refresh(self):
        try:
            mtime = os.stat(self.path).st_mtime_ns
        except FileNotFoundError:
            mtime = None
        if mtime == self.mtime:
            return
        self.mtime = mtime
        try:
            self.entries = load(self.path)
        except (OSError, tomllib.TOMLDecodeError, stations.StationError) as exc:
            self.log(f"schedule not reloaded, keeping previous entries: {exc}")
            return
        self.log(f"loaded {len(self.entries)} schedules from {self.path}")


# Sleep timer: one file next to the schedule file holding the stop time.

def sleep_path(schedule_path):
    return os.path.join(os.path.dirname(schedule_path) or ".", "sleep-until")


def parse_duration(text):
    """Minutes from "30", "90m", "2h" or "1h30". Raises ScheduleError."""
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)(?:m|min)?)?", text.strip().lower())
    if not m or not (m[1] or m[2]):
        raise ScheduleError(f"bad duration: {text} (use 30, 90m, 2h or 1h30)")
    minutes = int(m[1] or 0) * 60 + int(m[2] or 0)
    if not 0 < minutes <= MAX_SLEEP_MIN:
        raise ScheduleError(f"duration must be between 1 minute and {MAX_SLEEP_MIN // 60} hours")
    return minutes


def read_sleep(path):
    try:
        with open(path) as f:
            return datetime.fromisoformat(f.read().strip())
    except FileNotFoundError:
        return None
    except ValueError:
        return None


def set_sleep(path, until):
    stations.write_atomic(path, until.isoformat(timespec="seconds") + "\n", keep_backup=False)


def clear_sleep(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def sleep_step(player, path, now, log):
    """Stop playback once the sleep time has passed, then remove the timer."""
    until = read_sleep(path)
    if until is None or now < until:
        return
    log("sleep timer: stopping")
    try:
        player.stop()
    except MpcError as exc:
        log(f"sleep timer stop failed: {exc}")
    clear_sleep(path)
