"""Event stream for other programs: one JSON object per line.

Every line has "v" (schema version, currently 1) and "event". Events:

  station  {"index", "name", "url"}  a station from the list is playing
  cast     {"url", "title"}         something else is playing (e.g. upmpdcli)
  playing  {}                       play state changed to playing
  paused   {}                       play state changed to paused
  stopped  {}                       play state changed to stopped
  title    {"url", "title"}         track title changed on the same URL

A snapshot of the current state is printed first, then changes as they happen.
"""
import json
import queue
import subprocess
import sys
import threading
import time

from .core import MpcError

SCHEMA_VERSION = 1


def diff_events(prev, cur, stations):
    """Events that take playback from state `prev` to state `cur` (prev may be None)."""
    events = []
    url_changed = prev is None or prev.url != cur.url
    if url_changed and cur.url is not None:
        index = next((i for i, s in enumerate(stations) if s["url"] == cur.url), None)
        if index is None:
            events.append({"event": "cast", "url": cur.url, "title": cur.title})
        else:
            events.append({"event": "station", "index": index,
                           "name": stations[index]["name"], "url": cur.url})
    if prev is None or prev.state != cur.state:
        events.append({"event": cur.state})
    if (prev is not None and not url_changed and cur.url is not None
            and cur.state != "stopped" and cur.title != prev.title):
        events.append({"event": "title", "url": cur.url, "title": cur.title})
    return events


def _idle_reader(mpc, ticks):
    while True:
        try:
            proc = subprocess.Popen([mpc, "idleloop", "player"],
                                    stdout=subprocess.PIPE, text=True)
            for _ in proc.stdout:
                ticks.put(1)
            proc.wait()
        except OSError as exc:
            print(f"mpc idleloop failed: {exc}", file=sys.stderr, flush=True)
        time.sleep(2)


def _emit(event):
    print(json.dumps({"v": SCHEMA_VERSION, **event}), flush=True)


def watch(player, poll=5):
    """Print events forever. Reacts to MPD player changes and polls titles every `poll` seconds."""
    ticks = queue.Queue()
    threading.Thread(target=_idle_reader, args=(player.mpc, ticks), daemon=True).start()
    prev = None
    while True:
        try:
            cur = player.status()
        except MpcError as exc:
            print(f"status failed: {exc}", file=sys.stderr, flush=True)
        else:
            for event in diff_events(prev, cur, player.stations):
                _emit(event)
            prev = cur
        try:
            ticks.get(timeout=poll)
        except queue.Empty:
            pass
        while not ticks.empty():
            ticks.get_nowait()
