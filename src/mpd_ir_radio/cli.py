"""The mpd-ir-radio command: manage the station list and control playback."""
import argparse
import math
import os
import sys
import tomllib
from datetime import datetime, timedelta

from . import daemon, events, health, schedule, stations
from .core import MpcError, Player
from .lock import exclusive
from .search import search

DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".config", "mpd-ir-radio")


def _parser():
    parser = argparse.ArgumentParser(prog="mpd-ir-radio", description=__doc__)
    parser.add_argument("--stations", default=os.path.join(DEFAULT_DIR, "stations.toml"),
                        help="station list file (default: %(default)s)")
    parser.add_argument("--remote", default=os.path.join(DEFAULT_DIR, "remote.toml"),
                        help="optional IR remote file (default: %(default)s)")
    parser.add_argument("--schedule", default=os.path.join(DEFAULT_DIR, "schedule.toml"),
                        help="schedule file; the sleep timer is kept next to it (default: %(default)s)")
    parser.add_argument("--mpc", default="mpc", help="path to the mpc command")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list stations")

    p = sub.add_parser("add", help="add a station")
    p.add_argument("name")
    p.add_argument("url")
    p.add_argument("color", nargs="?", help="#RRGGBB logo colour (default #FFFFFF)")
    p.add_argument("--at", type=int, help="1-based position to insert at")

    p = sub.add_parser("remove", help="remove a station by number or name")
    p.add_argument("target")

    p = sub.add_parser("move", help="move a station to a new position")
    p.add_argument("from_pos", type=int)
    p.add_argument("to_pos", type=int)

    p = sub.add_parser("search", help="search Radio Browser for stream URLs")
    p.add_argument("text")

    p = sub.add_parser("play", help="play a station by number or name, or resume")
    p.add_argument("target", nargs="?")

    for name, text in [("next", "next station (resumes when paused)"),
                       ("prev", "previous station"),
                       ("toggle", "pause or resume"),
                       ("pause", "pause"),
                       ("stop", "stop playback (the station stays queued)"),
                       ("status", "show what is playing")]:
        sub.add_parser(name, help=text)

    p = sub.add_parser("schedule", help="timed play and stop in cron syntax (run by the daemon)")
    ss = p.add_subparsers(dest="schedule_command", required=True)
    ss.add_parser("list", help="list schedules and when they next run")
    a = ss.add_parser("add", help="add a schedule, or replace the one with the same id",
                      epilog='examples: add 1 07:00 play   add 2 "30 6 * * mon-fri" play "Sky Radio"   '
                             'add 3 "0 23 * * *" stop')
    a.add_argument("id", type=int)
    a.add_argument("when", help='HH:MM (daily) or cron "MIN HOUR DAY MONTH WEEKDAY", local time')
    a.add_argument("action", choices=schedule.ACTIONS)
    a.add_argument("station", nargs="?", help="station number or name (play only)")
    r = ss.add_parser("remove", help="remove a schedule by id")
    r.add_argument("id", type=int)

    p = sub.add_parser("sleep", help="stop playback after a while (run by the daemon)")
    p.add_argument("duration", nargs="?", help="30, 90m, 2h or 1h30; 'off' cancels; none shows the timer")

    sub.add_parser("check", help="test that every station URL still streams")
    sub.add_parser("watch", help="print playback events as JSON lines")
    sub.add_parser("daemon", help="idle-stop timer and optional IR remote")
    return parser


def _change(args, mutate):
    with exclusive():
        station_list, timing = stations.load(args.stations)
        message = mutate(station_list)
        stations.save(args.stations, station_list, timing)
    print(message)


def cmd_add(args, _player):
    def mutate(station_list):
        entry = {"name": args.name.strip(), "url": args.url, "color": args.color or "#FFFFFF"}
        position = len(station_list) if args.at is None else args.at - 1
        if not 0 <= position <= len(station_list):
            raise stations.StationError(f"--at must be between 1 and {len(station_list) + 1}")
        station_list.insert(position, entry)
        return f"added {entry['name']} at position {position + 1}"
    _change(args, mutate)


def cmd_remove(args, _player):
    def mutate(station_list):
        removed = station_list.pop(stations.find(station_list, args.target))
        return f"removed {removed['name']}"
    _change(args, mutate)


def cmd_move(args, _player):
    def mutate(station_list):
        if not (1 <= args.from_pos <= len(station_list) and 1 <= args.to_pos <= len(station_list)):
            raise stations.StationError(f"positions must be between 1 and {len(station_list)}")
        item = station_list.pop(args.from_pos - 1)
        station_list.insert(args.to_pos - 1, item)
        return f"moved {item['name']} from {args.from_pos} to {args.to_pos}"
    _change(args, mutate)


def cmd_list(args, _player):
    station_list, _ = stations.load(args.stations)
    for i, s in enumerate(station_list, 1):
        print(f"{i:>2}  {s['name']:<20} {s['color']}  {s['url']}")


def cmd_search(args, _player):
    try:
        results = search(args.text)
    except (OSError, ValueError) as exc:
        raise stations.StationError(f"search failed: {exc}") from exc
    if not results:
        print("no results")
    for r in results:
        print(f"{r['name']} | {r['url']} | {r['codec']} {r['bitrate']}k")


def cmd_play(args, player):
    if args.target is None:
        player.play()
    else:
        player.play_station(stations.find(player.stations, args.target))


def cmd_status(args, player):
    state = player.status()
    index = player.station_index(state.url)
    label = player.stations[index]["name"] if index is not None else (state.url or "-")
    print(f"{state.state}: {label}" + (f" | {state.title}" if state.title else ""))


def cmd_schedule(args, player):
    if args.schedule_command == "list":
        entries = schedule.load(args.schedule)
        if not entries:
            print("no schedules")
        now = datetime.now()
        for e in entries:
            nxt = schedule.Cron(e["cron"]).next_after(now)
            when = nxt.strftime("%a %d %b %H:%M") if nxt else "never"
            print(f"{e['id']:>2}  {e['cron']:<18} {e['action']:<5} {e.get('station', ''):<16} next: {when}")
        return
    with exclusive():
        entries = schedule.load(args.schedule)
        if args.schedule_command == "remove":
            if not any(e["id"] == args.id for e in entries):
                raise schedule.ScheduleError(f"no schedule {args.id}")
            entries = [e for e in entries if e["id"] != args.id]
            message = f"removed schedule {args.id}"
        else:
            entry = {"id": args.id, "cron": args.when.strip(), "action": args.action}
            if args.station:
                if args.action != "play":
                    raise schedule.ScheduleError("a station only goes with play")
                entry["station"] = player.stations[stations.find(player.stations, args.station)]["name"]
            replaced = any(e["id"] == args.id for e in entries)
            entries = [e for e in entries if e["id"] != args.id] + [entry]
            message = f"{'replaced' if replaced else 'added'} schedule {args.id}"
        schedule.save(args.schedule, entries)
    print(message)


def cmd_sleep(args, _player):
    path = schedule.sleep_path(args.schedule)
    now = datetime.now()
    if args.duration is None:
        until = schedule.read_sleep(path)
        if until is None or until <= now:
            print("no sleep timer")
        else:
            left = math.ceil((until - now).total_seconds() / 60)
            print(f"sleep timer: stops at {until:%H:%M} (in {left} min)")
    elif args.duration.strip().lower() == "off":
        schedule.clear_sleep(path)
        print("sleep timer off")
    else:
        until = now + timedelta(minutes=schedule.parse_duration(args.duration))
        schedule.set_sleep(path, until)
        print(f"sleep timer: stops at {until:%H:%M}")


def cmd_check(args, player):
    if not player.stations:
        print("no stations")
    failed = 0
    for s in player.stations:
        status, detail = health.probe(s["url"])
        failed += status == "fail"
        print(f"{status:<4}  {s['name']:<20} {detail}", flush=True)
    return 1 if failed else 0


def cmd_watch(args, player):
    events.watch(player)


def cmd_daemon(args, player):
    daemon.run(player, args.stations, args.remote, args.schedule)


def _simple(method):
    def run(args, player):
        getattr(player, method)()
    return run


COMMANDS = {
    "add": cmd_add,
    "remove": cmd_remove,
    "move": cmd_move,
    "list": cmd_list,
    "search": cmd_search,
    "play": cmd_play,
    "status": cmd_status,
    "schedule": cmd_schedule,
    "sleep": cmd_sleep,
    "check": cmd_check,
    "watch": cmd_watch,
    "daemon": cmd_daemon,
    "next": _simple("next"),
    "prev": _simple("prev"),
    "toggle": _simple("toggle"),
    "pause": _simple("pause"),
    "stop": _simple("stop"),
}


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        station_list, _ = stations.load(args.stations)
        code = COMMANDS[args.command](args, Player(station_list, mpc=args.mpc))
    except PermissionError as exc:
        print(f"error: permission denied on {exc.filename}; run with sudo",
              file=sys.stderr)
        return 1
    except (stations.StationError, MpcError, OSError, tomllib.TOMLDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return code or 0
