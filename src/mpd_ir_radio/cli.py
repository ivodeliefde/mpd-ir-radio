"""The mpd-ir-radio command: manage the station list and control playback."""
import argparse
import os
import sys
import tomllib

from . import daemon, events, stations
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


def cmd_watch(args, player):
    events.watch(player)


def cmd_daemon(args, player):
    daemon.run(player, args.stations, args.remote)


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
        COMMANDS[args.command](args, Player(station_list, mpc=args.mpc))
    except PermissionError as exc:
        print(f"error: permission denied on {exc.filename}; run with sudo to change the station list",
              file=sys.stderr)
        return 1
    except (stations.StationError, MpcError, OSError, tomllib.TOMLDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
